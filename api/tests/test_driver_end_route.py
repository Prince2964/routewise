"""End of route (#60): POST /v1/driver/routes/{id}/complete, and what follows it: stops not
visited become not_attempted and their orders carried_over (for the dispatcher to replan, never
picked up by a plan on their own), delivery codes are deleted, and /today returns the route
without the customers' details."""

import uuid
from datetime import datetime, timedelta

import pytest

from tests.apienv import Env, error_code
from tests.test_driver_actions import (  # noqa: F401
    complete,
    deliver,
    driver,
    iso,
    one,
    photo,
    post,
    route,
    route_day,
    set_cod,
    signed_in,
    start,
    started,
)
from tests.test_driver_today import build
from tests.test_plan_publish import add_driver

# The fixtures (driver, route, started) come from test_driver_actions.
# ruff: noqa: F811

pytestmark = pytest.mark.integration


def end(env: Env, access: str, route_id: uuid.UUID, **body):
    body.setdefault("clientActionId", str(uuid.uuid4()))
    return post(env, access, f"/v1/driver/routes/{route_id}/complete", body)


def today(env: Env, access: str) -> dict:
    res = env.client.get("/v1/driver/today", headers={"Authorization": f"Bearer {access}"})
    assert res.status_code == 200, res.text
    return res.json()


def stop_rows(env: Env, route_id: uuid.UUID) -> list[tuple[str, str]]:
    rows = env.db.execute(
        "SELECT s.status, o.status FROM route_stops s JOIN orders o ON o.id = s.order_id "
        "WHERE s.route_id = %s ORDER BY s.sequence",
        (route_id,),
    ).fetchall()
    env.db.commit()
    return [tuple(r) for r in rows]


def test_ending_with_stops_left_carries_them_over(env, driver, started) -> None:
    first, second, third = started.stops
    set_cod(env, first, 49900)
    key = photo(env, driver, first)
    assert deliver(env, driver, first, photoKey=key, codCollectedPaise=45000).status_code == 200
    assert complete(env, driver, second, failureReason="refused").status_code == 200
    codes = one(env, "SELECT count(*) FROM delivery_codes WHERE route_stop_id = %s", third)[0]
    assert codes == 1  # the third customer still has a code

    res = end(env, driver, started.route, completedAt=iso(env, -60))
    assert res.status_code == 200, res.text
    body = res.json()
    assert datetime.fromisoformat(body.pop("completedAt")) == env.clock() - timedelta(seconds=60)
    assert body == {
        "routeId": str(started.route),
        "status": "completed",
        "delivered": 1,
        "failed": 1,
        "notAttempted": 1,
        "cashCollectedPaise": 45000,
        "syncedLate": False,
    }
    assert stop_rows(env, started.route) == [
        ("delivered", "delivered"),
        ("failed", "failed"),
        ("not_attempted", "carried_over"),
    ]
    (status, completed_at) = one(
        env, "SELECT status, completed_at FROM routes WHERE id = %s", started.route
    )
    assert status == "completed" and completed_at == env.clock() - timedelta(seconds=60)
    left = one(
        env,
        "SELECT count(*) FROM delivery_codes c JOIN route_stops s ON s.id = c.route_stop_id "
        "WHERE s.route_id = %s",
        started.route,
    )[0]
    assert left == 0


def test_ending_with_every_stop_left(env, driver, started) -> None:
    body = end(env, driver, started.route).json()
    assert (body["delivered"], body["failed"], body["notAttempted"]) == (0, 0, 3)
    assert body["cashCollectedPaise"] == 0
    assert {o for _, o in stop_rows(env, started.route)} == {"carried_over"}


def test_ending_twice_gives_the_same_answer_and_acts_once(env, driver, started) -> None:
    cid = str(uuid.uuid4())
    first = end(env, driver, started.route, clientActionId=cid, completedAt=iso(env, -30))
    assert first.status_code == 200, first.text
    env.clock.advance(600)
    again = end(env, driver, started.route, clientActionId=cid)
    assert again.status_code == 200 and again.json() == first.json()
    # A second End (a new action, e.g. from another phone) changes nothing.
    other = end(env, driver, started.route, completedAt=iso(env))
    assert other.status_code == 200
    assert other.json()["completedAt"] == first.json()["completedAt"]
    assert other.json()["notAttempted"] == 3
    n = one(
        env,
        "SELECT count(*) FROM driver_actions WHERE kind = 'complete_route' AND route_id = %s",
        started.route,
    )[0]
    assert n == 2


def test_a_route_must_be_started_before_it_ends(env, driver, route) -> None:
    res = end(env, driver, route.route)
    assert res.status_code == 409 and error_code(res) == "route_not_started"
    assert stop_rows(env, route.route)[0] == ("pending", "assigned")


def test_only_my_route(env, people, driver, started) -> None:
    karan = uuid.UUID(add_driver(env, people.org_id, "Karan"))
    other = build(env, people.org_id, karan, day=route_day(env))
    res = end(env, driver, other.route)
    assert res.status_code == 404 and error_code(res) == "not_found"
    assert end(env, driver, uuid.uuid4()).status_code == 404
    dispatcher = signed_in(env, lambda: env.tokens(people.dispatcher))
    assert end(env, dispatcher, started.route).status_code == 403
    assert one(env, "SELECT status FROM routes WHERE id = %s", started.route) == ("in_progress",)


def test_end_times_are_clamped_and_a_late_end_is_marked(env, driver, started) -> None:
    # Before the start: the start. Hours ago: kept, and synced late.
    body = end(env, driver, started.route, completedAt=iso(env, -3 * 3600)).json()
    started_at = one(env, "SELECT started_at FROM routes WHERE id = %s", started.route)[0]
    assert datetime.fromisoformat(body["completedAt"]) == started_at
    assert body["syncedLate"] is False  # the start was an hour ago: not over an hour

    route2 = build(
        env, started_people(env, started), driver_id_of(env, started), day=route_day(env)
    )
    assert start(env, driver, route2.route, startedAt=iso(env, -5 * 3600)).status_code == 200
    body = end(env, driver, route2.route, completedAt=iso(env, -2 * 3600)).json()
    assert body["syncedLate"] is True
    body = end(env, driver, route2.route, completedAt=iso(env, 3600)).json()  # same answer
    assert datetime.fromisoformat(body["completedAt"]) == env.clock() - timedelta(hours=2)


def started_people(env: Env, built) -> uuid.UUID:
    return one(env, "SELECT org_id FROM routes WHERE id = %s", built.route)[0]


def driver_id_of(env: Env, built) -> uuid.UUID:
    return one(env, "SELECT driver_id FROM routes WHERE id = %s", built.route)[0]


def test_today_keeps_an_ended_route_without_customer_details(env, driver, started) -> None:
    first = started.stops[0]
    set_cod(env, first, 49900)
    key = photo(env, driver, first)
    assert deliver(env, driver, first, photoKey=key, codCollectedPaise=49900).status_code == 200
    before = today(env, driver)["route"]["stops"][0]
    assert before["customerName"] and before["address"] and before["codCollectedPaise"] == 49900

    assert end(env, driver, started.route).status_code == 200
    route_ = today(env, driver)["route"]
    assert route_["status"] == "completed" and route_["completedAt"] is not None
    for st in route_["stops"]:
        for field in ("customerName", "customerPhone", "address", "landmark", "pincode",
                      "location", "notes"):  # fmt: skip
            assert st[field] is None, field
    assert [st["status"] for st in route_["stops"]] == [
        "delivered",
        "not_attempted",
        "not_attempted",
    ]
    assert [st["codAmountPaise"] for st in route_["stops"]] == [49900, 0, 0]
    assert route_["stops"][0]["codCollectedPaise"] == 49900
    assert route_["stops"][0]["externalRef"]  # the summary names stops by reference


def test_an_outcome_that_syncs_after_the_end_is_still_recorded(env, driver, started) -> None:
    stop = started.stops[2]
    captured = iso(env, -300)
    assert end(env, driver, started.route).status_code == 200
    res = complete(env, driver, stop, failureReason="customer_not_available", capturedAt=captured)
    assert res.status_code == 200, res.text
    assert stop_rows(env, started.route)[2] == ("failed", "failed")
    res = complete(env, driver, stop, failureReason="refused")
    assert res.status_code == 409 and error_code(res) == "stop_already_completed"


def test_carried_over_orders_are_not_planned_again_on_their_own(
    env, people, driver, started
) -> None:
    assert end(env, driver, started.route).status_code == 200
    # Even with no plan attached, a new plan for the same day and depot doesn't take them.
    env.db.execute(
        "UPDATE orders SET plan_id = NULL WHERE status = 'carried_over' AND plan_id = %s",
        (started.plan,),
    )
    env.db.commit()
    depot = one(env, "SELECT depot_id FROM plans WHERE id = %s", started.plan)[0]
    dispatcher = signed_in(env, lambda: env.tokens(people.dispatcher))
    res = env.client.post(
        "/v1/plans",
        json={"date": route_day(env).isoformat(), "depotId": str(depot)},
        headers={"Authorization": f"Bearer {dispatcher}"},
    )
    assert res.status_code in (200, 201), res.text
    taken = one(
        env,
        "SELECT count(*) FROM orders WHERE plan_id = %s",
        uuid.UUID(res.json()["id"]),
    )[0]
    assert taken == 0
    assert {o for _, o in stop_rows(env, started.route)} == {"carried_over"}


def test_the_dispatcher_sees_how_many_were_not_attempted(env, people, driver, started) -> None:
    assert complete(env, driver, started.stops[0], failureReason="refused").status_code == 200
    assert end(env, driver, started.route).status_code == 200
    dispatcher = signed_in(env, lambda: env.tokens(people.dispatcher))
    res = env.client.get(
        f"/v1/plans/{started.plan}", headers={"Authorization": f"Bearer {dispatcher}"}
    )
    assert res.status_code == 200, res.text
    (r,) = res.json()["routesDetail"]
    assert (r["status"], r["done"], r["notAttempted"]) == ("completed", 1, 2)
    assert [s["status"] for s in r["stops"]] == ["failed", "not_attempted", "not_attempted"]
