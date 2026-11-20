"""Manual plan edits (#14): move, undo, recalculation, violations, versions, audit."""

import itertools

import pytest

from tests.apienv import Env
from tests.test_orders_api import Api
from tests.test_plans_api import create_plan, osrm_down, plans_env, plans_org

pytestmark = pytest.mark.integration


@pytest.fixture
def env(make_env) -> Env:
    return plans_env(make_env)


@pytest.fixture
def org(env):
    """A depot, three vans (capacity 8, 8, 6) and 12 orders."""
    return plans_org(env)


def optimized(api: Api, depot) -> dict:
    plan = create_plan(api, depot)
    res = api.post(f"/v1/plans/{plan['id']}/optimize", {"timeLimitS": 1})
    assert res.status_code == 202, res.text
    p = api.get(f"/v1/plans/{plan['id']}").json()
    assert p["status"] == "ready", p
    return p


def edit(api: Api, p: dict, order_id: str, route_id: str | None, index: int = 0, **kw):
    body = {"version": p["version"], "orderId": order_id, "toRouteId": route_id,
            "toIndex": index, **kw}  # fmt: skip
    return api.post(f"/v1/plans/{p['id']}/edits", body)


def ok(res) -> dict:
    assert res.status_code == 200, res.text
    return res.json()


def route(p: dict, route_id: str) -> dict:
    return next(r for r in p["routesDetail"] if r["id"] == route_id)


def order_ids(r: dict) -> list[str]:
    return [s["orderId"] for s in r["stops"]]


def snapshot(p: dict) -> dict:
    """Everything an undo must restore."""
    return {
        "routes": {
            r["id"]: [(s["orderId"], s["plannedArrivalS"], s["plannedDepartureS"]) for s in
                      r["stops"]] for r in p["routesDetail"]
        },
        "totals": (p["totalDistanceM"], p["totalDurationS"]),
        "unserved": sorted((u["orderId"], u["reason"]) for u in p["unservedOrders"]),
    }  # fmt: skip


def two_routes(p: dict) -> tuple[dict, dict]:
    routes = sorted(p["routesDetail"], key=lambda r: -len(r["stops"]))
    assert len(routes) >= 2 and len(routes[0]["stops"]) >= 2, "need two routes"
    return routes[0], routes[1]


def order_status(api: Api, order_id: str) -> str:
    return api.get(f"/v1/orders/{order_id}").json()["status"]


# ------------------------------------------------------------------ the four edits


def test_reorder_within_a_route(env, org) -> None:
    _people, depot, _vans, api = org
    p = optimized(api, depot)
    assert p["version"] == 2  # created (1), optimized (2)
    assert p["optimizedDistanceM"] == p["totalDistanceM"] and p["manualEditsDistanceM"] == 0
    r, _ = two_routes(p)
    first = r["stops"][0]["orderId"]
    p2 = ok(edit(api, p, first, r["id"], 99))  # past the end: clamped to last
    r2 = route(p2, r["id"])
    assert order_ids(r2) == [*order_ids(r)[1:], first]
    assert [s["sequence"] for s in r2["stops"]] == list(range(1, len(r2["stops"]) + 1))
    assert p2["version"] == 3 and r2["locked"] and not route(p, r["id"])["locked"]
    # Recalculated: times run forward, totals add up, and the edit's cost is shown.
    times = [(s["plannedArrivalS"], s["plannedDepartureS"]) for s in r2["stops"]]
    assert all(a <= d for a, d in times)
    assert all(d1 <= a2 for (_, d1), (a2, _) in itertools.pairwise(times))
    assert r2["plannedStartS"] <= times[0][0] and times[-1][1] <= r2["plannedEndS"]
    assert p2["totalDistanceM"] == sum(x["plannedDistanceM"] for x in p2["routesDetail"])
    assert p2["manualEditsDistanceM"] == p2["totalDistanceM"] - p2["optimizedDistanceM"]
    assert r2["pathSource"] == "osrm" and r2["path"]
    change = p2["lastChange"]
    assert change["kind"] == "edit" and change["by"]["name"].startswith("dispatcher")
    assert p2["undo"] == {"possible": True, "message": None}


def test_move_to_another_route(env, org) -> None:
    _people, depot, _vans, api = org
    p = optimized(api, depot)
    a, b = two_routes(p)
    moving = a["stops"][-1]
    p2 = ok(edit(api, p, moving["orderId"], b["id"], 1))
    a2, b2 = route(p2, a["id"]), route(p2, b["id"])
    assert moving["orderId"] not in order_ids(a2)
    assert order_ids(b2)[1] == moving["orderId"]
    assert len(b2["stops"]) == len(b["stops"]) + 1
    assert b2["load"] == b["load"] + moving["demand"] and a2["load"] == a["load"] - moving["demand"]
    assert a2["locked"] and b2["locked"]
    assert order_status(api, moving["orderId"]) == "planned"


def test_remove_a_stop_then_put_it_back_on_a_route(env, org) -> None:
    _people, depot, _vans, api = org
    p = optimized(api, depot)
    a, b = two_routes(p)
    stop = a["stops"][0]
    p2 = ok(edit(api, p, stop["orderId"], None))
    assert stop["orderId"] not in order_ids(route(p2, a["id"]))
    removed = [u for u in p2["unservedOrders"] if u["orderId"] == stop["orderId"]]
    assert removed and removed[0]["reason"] == "removed"
    assert p2["unserved"] == p["unserved"] + 1
    assert order_status(api, stop["orderId"]) == "pending"

    p3 = ok(edit(api, p2, stop["orderId"], b["id"], 0))
    assert order_ids(route(p3, b["id"]))[0] == stop["orderId"]
    assert stop["orderId"] not in [u["orderId"] for u in p3["unservedOrders"]]
    assert order_status(api, stop["orderId"]) == "planned"


def test_a_route_can_be_emptied(env, org) -> None:
    _people, depot, _vans, api = org
    p = optimized(api, depot)
    _, b = two_routes(p)
    for s in b["stops"]:
        p = ok(edit(api, p, s["orderId"], None))
    empty = route(p, b["id"])
    assert empty["stops"] == [] and empty["plannedDistanceM"] == 0 and empty["path"] is None
    assert empty["load"] == 0


def test_no_op_edits_keep_the_version(env, org) -> None:
    _people, depot, _vans, api = org
    p = optimized(api, depot)
    r, _ = two_routes(p)
    same = ok(edit(api, p, r["stops"][0]["orderId"], r["id"], 0))
    assert same["version"] == p["version"]
    gone = ok(edit(api, p, r["stops"][0]["orderId"], None))
    again = ok(edit(api, gone, r["stops"][0]["orderId"], None))  # already unserved
    assert again["version"] == gone["version"]


# ------------------------------------------------------------------ undo


def test_undo_restores_exactly(env, org) -> None:
    _people, depot, _vans, api = org
    p = optimized(api, depot)
    before = snapshot(p)
    a, b = two_routes(p)
    p = ok(edit(api, p, a["stops"][0]["orderId"], a["id"], 99))  # reorder
    p = ok(edit(api, p, a["stops"][1]["orderId"], b["id"], 0))  # move
    p = ok(edit(api, p, b["stops"][0]["orderId"], None))  # remove
    for _ in range(3):
        p = ok(api.post(f"/v1/plans/{p['id']}/undo", {"version": p["version"]}))
    # The fake OSRM's legs match its table, so even the times come back exactly.
    assert snapshot(p) == before
    assert p["undo"] == {"possible": False, "message": "Nothing to undo"}
    assert api.post(f"/v1/plans/{p['id']}/undo", {"version": p["version"]}).status_code == 409


def test_undo_survives_a_refresh_and_restores_unserved_reasons(env, org) -> None:
    _people, depot, _vans, api = org
    p = optimized(api, depot)
    a, _ = two_routes(p)
    p = ok(edit(api, p, a["stops"][0]["orderId"], None))
    p = api.get(f"/v1/plans/{p['id']}").json()  # a page refresh
    assert p["undo"]["possible"]
    p = ok(api.post(f"/v1/plans/{p['id']}/undo", {"version": p["version"]}))
    assert a["stops"][0]["orderId"] in order_ids(route(p, a["id"]))
    assert p["unservedOrders"] == []


def test_only_your_own_latest_edit_can_be_undone(env, org) -> None:
    people, depot, _vans, api = org
    admin = Api(env, people.admin)
    p = optimized(api, depot)
    a, _ = two_routes(p)
    p = ok(edit(admin, p, a["stops"][0]["orderId"], a["id"], 99))
    mine = api.get(f"/v1/plans/{p['id']}").json()
    msg = f"Latest change was by org_admin {people.admin.split('-')[1].split('@')[0]}"
    assert mine["undo"]["possible"] is False
    assert mine["undo"]["message"] == f"{msg} — you can't undo it"
    res = api.post(f"/v1/plans/{p['id']}/undo", {"version": mine["version"]})
    assert res.status_code == 409 and res.json()["error"]["code"] == "cannot_undo"
    assert res.json()["error"]["message"] == f"{msg} — you can't undo it"
    # The admin can.
    assert admin.post(f"/v1/plans/{p['id']}/undo", {"version": mine["version"]}).status_code == 200


def test_optimizing_again_ends_the_undo_history(env, org) -> None:
    _people, depot, _vans, api = org
    p = optimized(api, depot)
    a, _ = two_routes(p)
    p = ok(edit(api, p, a["stops"][0]["orderId"], a["id"], 99))
    assert api.post(f"/v1/plans/{p['id']}/optimize", {"timeLimitS": 1}).status_code == 202
    p = api.get(f"/v1/plans/{p['id']}").json()
    assert p["undo"]["possible"] is False
    assert not any(r["locked"] for r in p["routesDetail"])
    assert p["lastChange"]["kind"] == "optimize" and p["manualEditsDistanceM"] == 0


def test_undo_depth_is_limited(env, org, monkeypatch) -> None:
    from app.plans import edits as edits_mod

    monkeypatch.setattr(edits_mod, "UNDO_DEPTH", 2)
    _people, depot, _vans, api = org
    p = optimized(api, depot)
    a, _ = two_routes(p)
    for _ in range(3):
        p = ok(edit(api, p, route(p, a["id"])["stops"][0]["orderId"], a["id"], 99))
    for _ in range(2):
        p = ok(api.post(f"/v1/plans/{p['id']}/undo", {"version": p["version"]}))
    assert p["undo"] == {"possible": False, "message": "You can undo up to 2 edits"}


# ------------------------------------------------------------------ versions


def test_a_stale_version_gets_plan_changed(env, org) -> None:
    people, depot, _vans, api = org
    p = optimized(api, depot)
    a, _ = two_routes(p)
    ok(edit(Api(env, people.admin), p, a["stops"][0]["orderId"], a["id"], 99))
    res = edit(api, p, a["stops"][1]["orderId"], None)  # still at the old version
    assert res.status_code == 409
    err = res.json()["error"]
    assert err["code"] == "plan_changed"
    assert err["message"].startswith("org_admin ") and "changed this plan at" in err["message"]
    assert err["message"].endswith("Reload to see the latest version.")
    stale_undo = api.post(f"/v1/plans/{p['id']}/undo", {"version": p["version"]})
    assert stale_undo.json()["error"]["code"] == "plan_changed"


@pytest.mark.parametrize("status", ["draft", "optimizing", "published", "failed"])
def test_only_ready_plans_can_be_edited(env, org, status) -> None:
    _people, depot, _vans, api = org
    p = optimized(api, depot)
    env.db.execute("UPDATE plans SET status = %s WHERE id = %s", (status, p["id"]))
    env.db.commit()
    a, _ = two_routes(p)
    res = edit(api, p, a["stops"][0]["orderId"], None)
    assert res.status_code == 409 and res.json()["error"]["code"] == "conflict"


def test_unknown_orders_and_routes(env, org) -> None:
    _people, depot, _vans, api = org
    p = optimized(api, depot)
    other = create_plan(api, depot)  # no orders left for it: they're all on p
    a, _ = two_routes(p)
    order = a["stops"][0]["orderId"]
    assert edit(api, p, "00000000-0000-0000-0000-000000000001", None).status_code == 404
    assert edit(api, p, order, other["id"]).status_code == 404  # not one of p's routes
    assert edit(api, p, order, a["id"], -1).status_code == 422


# ------------------------------------------------------------------ violations


def test_violations_are_warnings_not_blocks(env, org) -> None:
    _people, depot, _vans, api = org
    p = optimized(api, depot)
    # Pile every stop onto one route: over its capacity (and maybe its shift), still accepted.
    target = p["routesDetail"][0]
    for r in p["routesDetail"][1:]:
        for s in r["stops"]:
            p = ok(edit(api, p, s["orderId"], target["id"], 0))
    t = route(p, target["id"])
    assert t["load"] > t["capacity"] and t["overCapacity"] == t["load"] - t["capacity"]
    assert p["violations"]["overCapacityRoutes"] == 1


def test_lateness_uses_the_orgs_grace_minutes(env, org) -> None:
    people, depot, _vans, api = org
    p = optimized(api, depot)
    a, _ = two_routes(p)
    s0, s1 = a["stops"][0], a["stops"][1]
    # Windows that closed 2 min and 20 min before the planned arrivals.
    for s, minutes in ((s0, 2), (s1, 20)):
        close = s["plannedArrivalS"] - minutes * 60
        env.db.execute(
            "UPDATE orders SET time_window_start_s = %s, time_window_end_s = %s WHERE id = %s",
            (close - 3600, close, s["orderId"]),
        )
    env.db.commit()
    p = api.get(f"/v1/plans/{p['id']}").json()
    got = {s["orderId"]: (s["lateS"], s["lateness"]) for s in route(p, a["id"])["stops"]}
    assert got[s0["orderId"]] == (120, "grace") and got[s1["orderId"]] == (1200, "late")
    assert p["lateGraceMinutes"] == 5
    assert (p["violations"]["graceStops"], p["violations"]["lateStops"]) == (1, 1)
    env.db.execute("UPDATE orgs SET late_grace_minutes = 30 WHERE id = %s", (people.org_id,))
    env.db.commit()
    p = api.get(f"/v1/plans/{p['id']}").json()
    assert (p["violations"]["graceStops"], p["violations"]["lateStops"]) == (2, 0)


def test_edits_fall_back_to_straight_lines(env, org) -> None:
    _people, depot, _vans, api = org
    p = optimized(api, depot)
    a, _ = two_routes(p)
    env.client.app.state.osrm_fetch = osrm_down
    p = ok(edit(api, p, a["stops"][0]["orderId"], a["id"], 99))
    assert route(p, a["id"])["pathSource"] == "straight"
    assert p["warnings"][0]["code"] == "approximate_lines"
    assert route(p, a["id"])["plannedDistanceM"] > 0


# ------------------------------------------------------------------ audit


def test_events_record_who_did_what(env, org) -> None:
    people, depot, _vans, api = org
    p = optimized(api, depot)
    a, _ = two_routes(p)
    order = a["stops"][0]["orderId"]
    p = ok(edit(api, p, order, None))
    p = ok(api.post(f"/v1/plans/{p['id']}/undo", {"version": p["version"]}))
    events = api.get(f"/v1/plans/{p['id']}/events").json()
    assert [(e["kind"], e["version"]) for e in events] == [("undo", 4), ("edit", 3),
                                                          ("optimize", 2)]  # fmt: skip
    undo, edit_ev, _optimize = events
    assert edit_ev["undone"] and not undo["undone"]
    assert edit_ev["detail"] == {
        "orderId": order,
        "from": {"routeId": a["id"], "index": 0},
        "to": {"routeId": None, "index": None, "reason": "removed"},
    }
    assert undo["detail"] == {"eventId": edit_ev["id"], "orderId": order}
    assert {e["by"]["name"] for e in events} == {f"dispatcher {people.admin[6:14]}"}
    # IDs and positions only: no names, addresses or phone numbers in the audit trail.
    assert "House" not in str(events)
