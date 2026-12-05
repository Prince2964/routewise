"""Orders that need replanning (#80): the Orders tab of carried-over orders (any date), where
each was left, the planner's "n not attempted" filter (fromRoute), moving carried-over and
failed orders to a date (that day's plan picks them up), cancelling them, the audit rows, and
that another org can't touch them."""

import uuid
from datetime import timedelta

import pytest

from tests.apienv import Env, error_code, seed
from tests.test_driver_actions import (  # noqa: F401
    complete,
    deliver,
    driver,
    iso,
    one,
    photo,
    route,
    route_day,
    set_cod,
    signed_in,
    start,
    started,
)
from tests.test_driver_end_route import end
from tests.test_orders_api import Api
from tests.test_plans_api import plans_env

# ruff: noqa: F811
pytestmark = pytest.mark.integration


@pytest.fixture
def env(make_env) -> Env:
    return plans_env(make_env)  # optimize runs against the fake OSRM


@pytest.fixture
def ops(env, people) -> Api:
    """The dispatcher, signed in before the clock is fixed at noon."""
    return Api(env, people.dispatcher)


@pytest.fixture
def ended(ops, env, driver, started):
    """Stop 1 delivered, stop 2 failed, then the route ended: stop 3 not attempted."""
    first, second, _ = started.stops
    set_cod(env, first, 0)
    assert deliver(env, driver, first, photoKey=photo(env, driver, first)).status_code == 200
    assert complete(env, driver, second, failureReason="refused").status_code == 200
    res = end(env, driver, started.route, completedAt=iso(env))
    assert res.status_code == 200, res.text
    return started


def order_of(env: Env, stop: uuid.UUID) -> str:
    return str(one(env, "SELECT order_id FROM route_stops WHERE id = %s", stop)[0])


def order_row(env: Env, order: str) -> tuple:
    return one(env, "SELECT status, plan_id, delivery_date FROM orders WHERE id = %s", order)


def test_the_needs_replanning_tab(env, ops, ended) -> None:
    delivered, failed, left = (order_of(env, s) for s in ended.stops)
    today = route_day(env)
    tomorrow = (today + timedelta(days=1)).isoformat()

    # Carried-over orders show whatever date is picked: they wait until someone decides.
    body = ops.get("/v1/orders", tab="needs_replanning", date=tomorrow).json()
    assert [o["id"] for o in body["items"]] == [left]
    assert body["counts"]["needsReplanning"] == 1 and body["counts"]["all"] == 0
    came = body["items"][0]["carriedOverFrom"]
    assert came["date"] == today.isoformat() and came["routeId"] == str(ended.route)
    assert came["vehicle"].startswith("DL-1LA-") and came["driver"]
    assert came["stopStatus"] == "not_attempted"

    # Failed orders say where they failed too; delivered ones have nothing.
    items = {o["id"]: o for o in ops.get("/v1/orders", date=today.isoformat()).json()["items"]}
    assert items[failed]["carriedOverFrom"]["stopStatus"] == "failed"
    assert items[delivered]["carriedOverFrom"] is None
    assert ops.get(f"/v1/orders/{left}").json()["carriedOverFrom"]["routeId"] == str(ended.route)

    # The planner's "n not attempted" link: the orders this route left undelivered.
    res = ops.get("/v1/orders", fromRoute=str(ended.route))
    assert {o["id"] for o in res.json()["items"]} == {failed, left}
    res = ops.get("/v1/orders", fromRoute=str(uuid.uuid4()))
    assert res.json()["items"] == []


def test_move_to_a_date_then_that_day_s_plan_picks_them_up(env, people, ops, ended) -> None:
    _, failed, left = (order_of(env, s) for s in ended.stops)
    tomorrow = route_day(env) + timedelta(days=1)
    res = ops.post("/v1/orders/replan", {"orderIds": [failed, left],
                                         "deliveryDate": tomorrow.isoformat()})  # fmt: skip
    assert res.status_code == 200, res.text
    assert res.json() == {"updated": 2}
    for order in (failed, left):
        assert order_row(env, order) == ("pending", None, tomorrow)
    events = env.db.execute(
        "SELECT e.order_id::text, e.kind, e.from_status, e.from_date, e.to_date, u.email "
        "FROM order_events e JOIN users u ON u.id = e.user_id WHERE e.org_id = %s "
        "ORDER BY e.from_status",
        (people.org_id,),
    ).fetchall()
    env.db.commit()
    today = route_day(env)
    assert events == [
        (left, "replanned", "carried_over", today, tomorrow, people.dispatcher),
        (failed, "replanned", "failed", today, tomorrow, people.dispatcher),
    ]
    assert ops.get("/v1/orders", tab="needs_replanning").json()["items"] == []
    unassigned = ops.get("/v1/orders", tab="unassigned", date=tomorrow.isoformat()).json()
    assert {o["id"] for o in unassigned["items"]} == {failed, left}

    # Tomorrow's plan at the same depot includes them like any new order.
    depot = one(
        env, "SELECT p.depot_id FROM plans p JOIN routes r ON r.plan_id = p.id WHERE r.id = %s",
        ended.route,
    )[0]  # fmt: skip
    res = ops.post("/v1/plans", {"date": tomorrow.isoformat(), "depotId": str(depot)})
    assert res.status_code == 201, res.text
    plan = res.json()["id"]
    res = ops.post(f"/v1/plans/{plan}/optimize", {"timeLimitS": 1})
    assert res.status_code == 202, res.text
    detail = ops.get(f"/v1/plans/{plan}").json()
    routed = {s["orderId"] for rt in detail["routesDetail"] for s in rt["stops"]}
    assert routed == {failed, left}
    assert order_row(env, left)[1] == uuid.UUID(plan)


def test_moving_checks_the_date_and_the_orders(env, ops, ended) -> None:
    delivered, failed, left = (order_of(env, s) for s in ended.stops)
    today = route_day(env)

    res = ops.post("/v1/orders/replan", {"orderIds": [left],
                                         "deliveryDate": (today - timedelta(days=1)).isoformat()})  # fmt: skip
    assert res.status_code == 422 and error_code(res) == "validation_error"
    assert res.json()["error"]["details"][0]["loc"] == ["body", "deliveryDate"]

    # All or nothing: a delivered order among them changes none of them.
    res = ops.post("/v1/orders/replan", {"orderIds": [left, delivered],
                                         "deliveryDate": today.isoformat()})  # fmt: skip
    assert res.status_code == 409 and error_code(res) == "orders_changed"
    assert order_row(env, left)[0] == "carried_over"

    res = ops.post("/v1/orders/replan", {"orderIds": [left, str(uuid.uuid4())],
                                         "deliveryDate": today.isoformat()})  # fmt: skip
    assert res.status_code == 404

    res = ops.post("/v1/orders/replan", {"orderIds": [], "deliveryDate": today.isoformat()})
    assert res.status_code == 422

    # Today is allowed.
    res = ops.post("/v1/orders/replan", {"orderIds": [left], "deliveryDate": today.isoformat()})
    assert res.status_code == 200 and order_row(env, left) == ("pending", None, today)
    assert order_row(env, failed)[0] == "failed"


def test_cancel(env, people, ops, ended) -> None:
    _, failed, left = (order_of(env, s) for s in ended.stops)
    res = ops.post("/v1/orders/cancel", {"orderIds": [left, failed]})
    assert res.status_code == 200 and res.json() == {"updated": 2}
    assert order_row(env, left)[0] == "cancelled" and order_row(env, failed)[0] == "cancelled"
    kinds = env.db.execute(
        "SELECT kind, to_date FROM order_events WHERE org_id = %s", (people.org_id,)
    ).fetchall()
    env.db.commit()
    assert kinds == [("cancelled", None), ("cancelled", None)]

    res = ops.post("/v1/orders/cancel", {"orderIds": [left]})  # already cancelled
    assert res.status_code == 409 and error_code(res) == "orders_changed"


def test_drivers_and_other_orgs_can_t(env, driver, ended) -> None:
    left = order_of(env, ended.stops[2])
    res = env.client.post("/v1/orders/cancel", json={"orderIds": [left]},
                          headers={"Authorization": f"Bearer {driver}"})  # fmt: skip
    assert res.status_code == 403

    other = seed(env.db)
    stranger = Api(env, access=signed_in(env, lambda: env.tokens(other.dispatcher)))
    assert stranger.post("/v1/orders/cancel", {"orderIds": [left]}).status_code == 404
    assert stranger.get("/v1/orders", fromRoute=str(ended.route)).json()["items"] == []
    assert order_row(env, left)[0] == "carried_over"


def test_orders_on_a_route_say_which(env, ops, started) -> None:
    """The Orders page's Route column: an order of a published plan names its route (it used to
    say "Unassigned" next to "Assigned")."""
    day = route_day(env).isoformat()
    items = ops.get("/v1/orders", date=day).json()["items"]
    assert len(items) == 3
    for o in items:
        assert o["status"] == "out_for_delivery"
        assert o["route"]["routeId"] == str(started.route)
        assert o["route"]["date"] == day and o["route"]["vehicle"].startswith("DL-1LA-")
        assert o["route"]["driver"]
    one_order = items[0]["id"]
    assert ops.get(f"/v1/orders/{one_order}").json()["route"]["routeId"] == str(started.route)


def test_a_replanned_order_is_on_no_route(env, ops, ended) -> None:
    left = order_of(env, ended.stops[2])
    tomorrow = (route_day(env) + timedelta(days=1)).isoformat()
    assert (
        ops.post("/v1/orders/replan", {"orderIds": [left], "deliveryDate": tomorrow}).status_code
        == 200
    )
    assert ops.get(f"/v1/orders/{left}").json()["route"] is None
