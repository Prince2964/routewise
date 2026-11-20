"""Publish, unpublish, route drivers and re-optimizing after edits (#14)."""

import uuid
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from tests.apienv import Env, random_phone
from tests.test_orders_api import Api
from tests.test_plan_edits import edit, ok, optimized, order_ids, route, two_routes
from tests.test_plans_api import plans_env, plans_org

pytestmark = pytest.mark.integration

IST = ZoneInfo("Asia/Kolkata")


@pytest.fixture
def env(make_env) -> Env:
    return plans_env(make_env)


@pytest.fixture
def org(env):
    return plans_org(env)


def add_driver(env: Env, org_id, name: str, *, active: bool = True) -> str:
    phone = random_phone()
    user = env.db.execute(
        "INSERT INTO users (org_id, name, role, phone, is_active) VALUES (%s, %s, 'driver', %s, %s) "
        "RETURNING id",
        (org_id, name, phone, active),
    ).fetchone()[0]
    driver = env.db.execute(
        "INSERT INTO drivers (org_id, user_id, name, phone, is_active) VALUES (%s, %s, %s, %s, %s) "
        "RETURNING id",
        (org_id, user, name, phone, active),
    ).fetchone()[0]
    env.db.commit()
    return str(driver)


def todays(env: Env, api: Api, depot) -> dict:
    """An optimized plan dated today (the test orders are for a fixed date, which has passed)."""
    p = optimized(api, depot)
    today = env.clock().astimezone(IST).date()
    env.db.execute("UPDATE plans SET plan_date = %s WHERE id = %s", (today, uuid.UUID(p["id"])))
    env.db.commit()
    return api.get(f"/v1/plans/{p['id']}").json()


def set_driver(api: Api, p: dict, route_id: str, driver_id: str | None):
    return api.put(f"/v1/plans/{p['id']}/routes/{route_id}/driver",
                   {"version": p["version"], "driverId": driver_id})  # fmt: skip


def staffed(env: Env, people, api: Api, p: dict) -> dict:
    """Give every route with stops a driver of its own."""
    for i, r in enumerate(p["routesDetail"]):
        if r["stops"] and r["driver"] is None:
            p = ok(set_driver(api, p, r["id"], add_driver(env, people.org_id, f"Driver {i}")))
    return p


def publish(api: Api, p: dict, **kw):
    return api.post(f"/v1/plans/{p['id']}/publish", {"version": p["version"], **kw})


def statuses(env: Env, plan_id: str) -> dict[str, str]:
    rows = env.db.execute(
        "SELECT id, status FROM orders WHERE plan_id = %s", (uuid.UUID(plan_id),)
    ).fetchall()
    return {str(i): s for i, s in rows}


# ------------------------------------------------------------------ publish


def test_publish_is_blocked_until_every_route_has_a_driver(env, org) -> None:
    people, depot, _vans, api = org
    p = todays(env, api, depot)
    res = publish(api, p)
    assert res.status_code == 409
    err = res.json()["error"]
    assert err["code"] == "cannot_publish"
    missing = [r for r in p["routesDetail"] if r["stops"] and r["driver"] is None]
    assert missing, "the fixture has one driver for three vans"
    assert [d["type"] for d in err["details"]] == ["no_driver"] * len(missing)
    assert {d["loc"][1] for d in err["details"]} == {r["id"] for r in missing}
    assert err["details"][0]["message"].endswith("has no driver")
    p = staffed(env, people, api, api.get(f"/v1/plans/{p['id']}").json())
    assert publish(api, p).status_code == 200


def test_publish_is_blocked_for_a_past_date(env, org) -> None:
    people, depot, _vans, api = org
    p = staffed(env, people, api, optimized(api, depot))  # dated 2026-11-19
    env.clock.t = datetime(2026, 11, 19, 18, 31, tzinfo=UTC)  # 00:01 IST on the 20th
    err = publish(api, p).json()["error"]
    assert err["code"] == "cannot_publish"
    assert err["details"] == [{"loc": ["plan"], "type": "past_date", "message":
                               "This plan is for Thu 19 Nov, which has passed. Plan today's "
                               "orders in a new plan."}]  # fmt: skip
    env.clock.t = datetime(2026, 11, 19, 18, 29, tzinfo=UTC)  # 23:59 IST on the 19th
    assert publish(api, p).status_code == 200


def test_publish_blocks_inactive_and_doubled_drivers(env, org) -> None:
    people, depot, _vans, api = org
    p = staffed(env, people, api, todays(env, api, depot))
    a, b = two_routes(p)
    env.db.execute("UPDATE drivers SET is_active = false WHERE id = %s",
                   (uuid.UUID(a["driver"]["id"]),))  # fmt: skip
    # Picking can't double a driver, but the data can (e.g. imported): publish checks again.
    env.db.execute("UPDATE routes SET driver_id = %s WHERE id = %s",
                   (uuid.UUID(a["driver"]["id"]), uuid.UUID(b["id"])))  # fmt: skip
    env.db.commit()
    err = publish(api, p).json()["error"]
    types = sorted(d["type"] for d in err["details"])
    assert types == ["driver_twice", "inactive_driver", "inactive_driver"]


def test_publishing(env, org) -> None:
    people, depot, _vans, api = org
    p = todays(env, api, depot)
    a, b = two_routes(p)
    gone = a["stops"][0]["orderId"]
    p = ok(edit(api, p, gone, None))  # one unserved order
    for s in b["stops"]:
        p = ok(edit(api, p, s["orderId"], a["id"], 99))  # b is now empty
    p = staffed(env, people, api, p)
    p = ok(publish(api, p, acceptViolations=True))
    assert p["status"] == "published" and p["publishedAt"]
    assert p["publishedBy"]["name"].startswith("dispatcher")
    assert b["id"] not in {r["id"] for r in p["routesDetail"]}  # the empty route is dropped
    # Routed orders are assigned; the unserved one is released for another plan.
    assert set(statuses(env, p["id"]).values()) == {"assigned"}
    assert api.get(f"/v1/orders/{gone}").json()["status"] == "pending"
    assert env.db.execute("SELECT plan_id FROM orders WHERE id = %s",
                          (uuid.UUID(gone),)).fetchone()[0] is None  # fmt: skip
    assert p["unservedOrders"] == []
    event = api.get(f"/v1/plans/{p['id']}/events").json()[0]
    assert event["kind"] == "publish" and event["detail"]["released"] == 1
    assert event["detail"]["droppedRoutes"] == 1
    assert p["lastChange"]["kind"] == "publish" and p["undo"]["possible"] is False


def test_a_published_plan_is_read_only(env, org) -> None:
    people, depot, _vans, api = org
    p = ok(publish(api, staffed(env, people, api, todays(env, api, depot))))
    a, _ = two_routes(p)
    assert edit(api, p, a["stops"][0]["orderId"], None).status_code == 409
    assert api.post(f"/v1/plans/{p['id']}/undo", {"version": p["version"]}).status_code == 409
    assert api.post(f"/v1/plans/{p['id']}/optimize", {}).status_code == 409
    assert publish(api, p).json()["error"]["message"] == "This plan is already published"


def test_violations_need_a_confirmation(env, org) -> None:
    people, depot, _vans, api = org
    p = todays(env, api, depot)
    target = p["routesDetail"][0]
    for r in p["routesDetail"][1:]:
        for s in r["stops"]:
            p = ok(edit(api, p, s["orderId"], target["id"], 0))
    p = staffed(env, people, api, p)
    res = publish(api, p)
    assert res.status_code == 409
    err = res.json()["error"]
    assert err["code"] == "has_violations"
    assert "over_capacity" in {d["type"] for d in err["details"]}
    over = next(d for d in err["details"] if d["type"] == "over_capacity")
    assert over["loc"] == ["routes", target["id"]] and " / " in over["message"]
    p = ok(publish(api, p, acceptViolations=True))
    event = api.get(f"/v1/plans/{p['id']}/events").json()[0]
    assert "over_capacity" in event["detail"]["acceptedViolations"]


def test_lateness_within_grace_needs_no_confirmation(env, org) -> None:
    people, depot, _vans, api = org
    p = staffed(env, people, api, todays(env, api, depot))
    s = two_routes(p)[0]["stops"][0]
    close = s["plannedArrivalS"] - 3 * 60  # 3 min late, grace is 5
    env.db.execute(
        "UPDATE orders SET time_window_start_s = %s, time_window_end_s = %s WHERE id = %s",
        (close - 3600, close, uuid.UUID(s["orderId"])),
    )
    env.db.commit()
    assert publish(api, p).status_code == 200


# ------------------------------------------------------------------ unpublish


def test_unpublish_only_before_any_route_starts(env, org) -> None:
    people, depot, _vans, api = org
    p = ok(publish(api, staffed(env, people, api, todays(env, api, depot))))
    p = ok(api.post(f"/v1/plans/{p['id']}/unpublish", {"version": p["version"]}))
    assert p["status"] == "ready" and p["publishedAt"] is None and p["publishedBy"] is None
    assert set(statuses(env, p["id"]).values()) == {"planned"}
    assert p["lastChange"]["kind"] == "unpublish"

    p = ok(publish(api, p))
    stop = two_routes(p)[0]["stops"][0]
    env.db.execute("UPDATE route_stops SET status = 'arrived' WHERE id = %s",
                   (uuid.UUID(stop["id"]),))  # fmt: skip
    env.db.commit()
    res = api.post(f"/v1/plans/{p['id']}/unpublish", {"version": p["version"]})
    assert res.status_code == 409 and res.json()["error"]["code"] == "route_started"
    assert "has started" in res.json()["error"]["message"]


# ------------------------------------------------------------------ drivers


def test_picking_drivers(env, org) -> None:
    people, depot, _vans, api = org
    p = todays(env, api, depot)
    a, b = two_routes(p)
    ravi = add_driver(env, people.org_id, "Ravi Kumar")
    p = ok(set_driver(api, p, a["id"], ravi))
    assert route(p, a["id"])["driver"] == {"id": ravi, "name": "Ravi Kumar"}
    twice = set_driver(api, p, b["id"], ravi)
    assert twice.status_code == 409
    detail = twice.json()["error"]["details"][0]
    assert detail["loc"] == ["body", "driverId"]
    assert detail["message"] == f"Ravi Kumar is already on {a['vehicle']['registrationNumber']}"
    off = add_driver(env, people.org_id, "Sunil Rawat", active=False)
    assert set_driver(api, p, b["id"], off).json()["error"]["details"][0]["message"] == (
        "Sunil Rawat is inactive"
    )
    assert set_driver(api, p, b["id"], str(uuid.uuid4())).status_code == 422
    p = ok(set_driver(api, p, a["id"], None))  # a draft route may have none
    assert route(p, a["id"])["driver"] is None
    kinds = [e["kind"] for e in api.get(f"/v1/plans/{p['id']}/events").json()]
    assert kinds[:2] == ["driver_change", "driver_change"]


def test_changing_a_published_routes_driver(env, org) -> None:
    """Allowed until the route starts; the route moves to the new driver's app (#15)."""
    people, depot, _vans, api = org
    p = ok(publish(api, staffed(env, people, api, todays(env, api, depot))))
    a, _ = two_routes(p)
    new = add_driver(env, people.org_id, "Pooja Verma")
    p = ok(set_driver(api, p, a["id"], new))
    assert route(p, a["id"])["driver"]["id"] == new and p["status"] == "published"
    event = api.get(f"/v1/plans/{p['id']}/events").json()[0]
    assert event["kind"] == "driver_change"
    assert event["detail"] == {"routeId": a["id"], "from": a["driver"]["id"], "to": new}
    none = set_driver(api, p, a["id"], None)
    assert none.status_code == 409 and "needs a driver" in str(none.json())

    env.db.execute("UPDATE routes SET status = 'in_progress', started_at = now() WHERE id = %s",
                   (uuid.UUID(a["id"]),))  # fmt: skip
    env.db.commit()
    other = add_driver(env, people.org_id, "Karan Mehta")
    res = set_driver(api, p, a["id"], other)
    assert res.status_code == 409 and res.json()["error"]["code"] == "route_started"


# ------------------------------------------------------------------ re-optimizing after edits


def test_keep_my_changes(env, org) -> None:
    _people, depot, _vans, api = org
    p = todays(env, api, depot)
    a, b = two_routes(p)
    p = ok(edit(api, p, a["stops"][0]["orderId"], a["id"], 99))  # a is now locked
    removed = b["stops"][0]["orderId"]
    p = ok(edit(api, p, removed, None))  # b is locked too
    kept = {r["id"]: order_ids(r) for r in p["routesDetail"] if r["locked"]}
    res = api.post(f"/v1/plans/{p['id']}/optimize",
                   {"timeLimitS": 1, "keepEdits": True, "version": p["version"]})  # fmt: skip
    assert res.status_code == 202, res.text
    p2 = api.get(f"/v1/plans/{p['id']}").json()
    assert p2["status"] == "ready"
    for rid, orders in kept.items():
        r = route(p2, rid)  # the same route rows, untouched
        assert r["locked"] and order_ids(r) == orders
    assert [(u["orderId"], u["reason"]) for u in p2["unservedOrders"]] == [(removed, "removed")]
    assert p2["totalDistanceM"] == sum(r["plannedDistanceM"] for r in p2["routesDetail"])
    event = api.get(f"/v1/plans/{p['id']}/events").json()[0]
    assert event["detail"]["keepEdits"] is True
    assert p2["manualEditsDistanceM"] == 0


def test_start_over(env, org) -> None:
    _people, depot, _vans, api = org
    p = todays(env, api, depot)
    _a, b = two_routes(p)
    removed = b["stops"][0]["orderId"]
    p = ok(edit(api, p, removed, None))
    res = api.post(f"/v1/plans/{p['id']}/optimize", {"timeLimitS": 1, "keepEdits": False})
    assert res.status_code == 202
    p2 = api.get(f"/v1/plans/{p['id']}").json()
    assert not any(r["locked"] for r in p2["routesDetail"])
    assert removed in {s["orderId"] for r in p2["routesDetail"] for s in r["stops"]}


def test_optimize_with_a_stale_version(env, org) -> None:
    _people, depot, _vans, api = org
    p = todays(env, api, depot)
    a, _ = two_routes(p)
    ok(edit(api, p, a["stops"][0]["orderId"], a["id"], 99))
    res = api.post(f"/v1/plans/{p['id']}/optimize", {"timeLimitS": 1, "version": p["version"]})
    assert res.status_code == 409 and res.json()["error"]["code"] == "plan_changed"
