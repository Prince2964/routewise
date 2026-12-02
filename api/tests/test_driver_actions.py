"""Driver actions (#16): start a route, record a failed delivery or a delivery (photo, cash). Both come from the app's
outbox: idempotent by clientActionId, with phone times (clamped), "synced late" after an hour,
and the first outcome wins."""

import uuid
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from tests.apienv import Env, error_code, seed
from tests.test_driver_today import build, driver_of, phone_of, planner  # noqa: F401
from tests.test_plan_edits import two_routes
from tests.test_plan_publish import add_driver, publish, set_driver, staffed, todays

pytestmark = pytest.mark.integration

IST = ZoneInfo("Asia/Kolkata")


def at_noon(env: Env) -> date:
    """Fix the API's clock at 12:00 IST today (sign in first: tokens are checked against the
    real time)."""
    day = datetime.now(IST).date()
    env.clock.t = datetime.combine(day, time(12), IST)
    return day


def signed_in(env: Env, get_tokens):
    """Sign in at the real time (tokens are checked against it), whatever the API's clock says."""
    fixed, env.clock.t = env.clock.t, datetime.now(IST)
    try:
        return get_tokens()["accessToken"]
    finally:
        env.clock.t = fixed


def post(env: Env, access: str, path: str, body: dict):
    return env.client.post(path, json=body, headers={"Authorization": f"Bearer {access}"})


def start(env: Env, access: str, route: uuid.UUID, **body):
    body.setdefault("clientActionId", str(uuid.uuid4()))
    return post(env, access, f"/v1/driver/routes/{route}/start", body)


def complete(env: Env, access: str, stop: uuid.UUID, **body):
    body.setdefault("clientActionId", str(uuid.uuid4()))
    body.setdefault("outcome", "failed")
    return post(env, access, f"/v1/driver/stops/{stop}/complete", body)


def iso(env: Env, delta_s: float = 0) -> str:
    return (env.clock() + timedelta(seconds=delta_s)).isoformat()


def one(env: Env, sql: str, *args):
    row = env.db.execute(sql, args).fetchone()
    env.db.commit()
    return row


@pytest.fixture
def driver(env, people) -> str:
    return env.driver_tokens(people.driver_phone)["accessToken"]


@pytest.fixture
def route(env, people, driver):
    """Today's published route (3 stops) for the signed-in driver, clock at noon IST."""
    day = at_noon(env)
    return build(env, people.org_id, driver_of(env, people), day=day)


# ------------------------------------------------------------------ start


def test_start_puts_the_route_and_its_orders_on_the_road(env, driver, route) -> None:
    res = start(env, driver, route.route, startedAt=iso(env, -600))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["routeId"] == str(route.route) and body["status"] == "in_progress"
    assert datetime.fromisoformat(body["startedAt"]) == env.clock() - timedelta(seconds=600)
    assert body["syncedLate"] is False
    statuses = env.db.execute(
        "SELECT DISTINCT status FROM orders WHERE plan_id = %s", (route.plan,)
    ).fetchall()
    env.db.commit()
    assert statuses == [("out_for_delivery",)]
    today = env.client.get("/v1/driver/today", headers={"Authorization": f"Bearer {driver}"})
    assert today.json()["route"]["status"] == "in_progress"


def test_a_resend_gets_the_first_answer_and_acts_once(env, driver, route) -> None:
    cid = str(uuid.uuid4())
    first = start(env, driver, route.route, clientActionId=cid, startedAt=iso(env, -60))
    env.clock.advance(3600)
    again = start(env, driver, route.route, clientActionId=cid, startedAt=iso(env))
    assert again.status_code == 200 and again.json() == first.json()
    (n,) = one(env, "SELECT count(*) FROM driver_actions WHERE client_action_id = %s", cid)
    assert n == 1


def test_starting_a_started_route_is_harmless(env, driver, route) -> None:
    first = start(env, driver, route.route, startedAt=iso(env, -60)).json()
    other = start(env, driver, route.route, startedAt=iso(env)).json()  # a new action
    assert other["startedAt"] == first["startedAt"]


def test_a_client_action_id_is_for_one_action(env, people, driver, route) -> None:
    cid = str(uuid.uuid4())
    assert start(env, driver, route.route, clientActionId=cid).status_code == 200
    res = complete(env, driver, route.stops[0], clientActionId=cid, failureReason="refused")
    assert res.status_code == 409 and error_code(res) == "client_action_conflict"


def test_only_my_route(env, people, driver, route) -> None:
    other = build(
        env, people.org_id, uuid.UUID(add_driver(env, people.org_id, "Karan")), day=route_day(env)
    )
    res = start(env, driver, other.route)
    assert res.status_code == 404 and error_code(res) == "not_found"
    assert start(env, driver, uuid.uuid4()).status_code == 404
    res = start(env, signed_in(env, lambda: env.tokens(people.dispatcher)), route.route)
    assert res.status_code == 403


def route_day(env: Env) -> date:
    return env.clock().astimezone(IST).date()


def test_an_unpublished_route_is_withdrawn(env, people, driver) -> None:
    day = at_noon(env)
    draft = build(env, people.org_id, driver_of(env, people), day=day, plan_status="ready")
    res = start(env, driver, draft.route)
    assert res.status_code == 409 and error_code(res) == "route_withdrawn"


def test_a_later_day_can_t_start(env, people, driver) -> None:
    day = at_noon(env)
    later = build(env, people.org_id, driver_of(env, people), day=day + timedelta(days=1))
    res = start(env, driver, later.route)
    assert res.status_code == 409 and error_code(res) == "route_not_today"


def test_a_start_from_yesterday_syncs_late(env, people, driver) -> None:
    """Started offline yesterday evening, reached the server today: accepted, marked late."""
    day = at_noon(env)
    yesterday = build(env, people.org_id, driver_of(env, people), day=day - timedelta(days=1))
    tapped = datetime.combine(day - timedelta(days=1), time(18), IST)
    res = start(env, driver, yesterday.route, startedAt=tapped.isoformat())
    assert res.status_code == 200, res.text
    assert datetime.fromisoformat(res.json()["startedAt"]) == tapped
    assert res.json()["syncedLate"] is True
    (late,) = one(
        env, "SELECT synced_late FROM driver_actions WHERE route_id = %s", yesterday.route
    )
    assert late is True


def test_yesterday_s_route_can_t_be_started_today(env, people, driver) -> None:
    day = at_noon(env)
    yesterday = build(env, people.org_id, driver_of(env, people), day=day - timedelta(days=1))
    for body in ({}, {"startedAt": iso(env)}):
        res = start(env, driver, yesterday.route, **body)
        assert res.status_code == 409 and error_code(res) == "route_not_today"


@pytest.mark.parametrize(
    ("delta_s", "expected_delta_s", "late"),
    [
        (-30 * 60, -30 * 60, False),  # half an hour ago: on time
        (-2 * 3600, -2 * 3600, True),  # two hours ago: synced late
        (3600, 0, False),  # a phone clock in the future: now
        (-13 * 3600, -12 * 3600, True),  # before the day began: midnight
    ],
)
def test_start_times_are_clamped(env, driver, route, delta_s, expected_delta_s, late) -> None:
    res = start(env, driver, route.route, startedAt=iso(env, delta_s))
    assert res.status_code == 200, res.text
    expected = env.clock() + timedelta(seconds=expected_delta_s)
    assert datetime.fromisoformat(res.json()["startedAt"]) == expected
    assert res.json()["syncedLate"] is late


def test_once_started_dispatch_can_t_move_or_unpublish_it(planner) -> None:  # noqa: F811
    env, (people, depot, _vans, api) = planner
    p = todays(env, api, depot)
    a, _ = two_routes(p)
    ravi_id = add_driver(env, people.org_id, "Ravi Kumar")
    p = set_driver(api, p, a["id"], ravi_id).json()
    p = staffed(env, people, api, p)
    p = publish(api, p, acceptViolations=True).json()
    ravi = env.driver_tokens(phone_of(env, ravi_id))["accessToken"]
    assert start(env, ravi, uuid.UUID(a["id"])).status_code == 200

    res = set_driver(api, p, a["id"], add_driver(env, people.org_id, "Karan Mehta"))
    assert res.status_code == 409 and error_code(res) == "route_started"
    res = api.post(f"/v1/plans/{p['id']}/unpublish", {"version": p["version"]})
    assert res.status_code == 409 and error_code(res) == "route_started"


# ------------------------------------------------------------------ failed deliveries


@pytest.fixture
def started(env, driver, route):
    assert start(env, driver, route.route, startedAt=iso(env, -3600)).status_code == 200
    return route


def test_a_failed_delivery_is_recorded(env, driver, started) -> None:
    stop = started.stops[1]
    res = complete(
        env, driver, stop, failureReason="other", note="  Gate locked, guard absent  ",
        arrivedAt=iso(env, -120), capturedAt=iso(env, -60),
        location={"lat": 28.53, "lng": 77.22},
    )  # fmt: skip
    assert res.status_code == 200, res.text
    body = res.json()
    assert datetime.fromisoformat(body.pop("completedAt")) == env.clock() - timedelta(seconds=60)
    assert body == {
        "stopId": str(stop),
        "status": "failed",
        "failureReason": "other",
        "syncedLate": False,
    }
    pod = one(
        env,
        "SELECT outcome, failure_reason, note, arrived_at, captured_at, synced_late, "
        "ST_Y(location::geometry), ST_X(location::geometry) FROM pod WHERE route_stop_id = %s",
        stop,
    )
    assert pod[:3] == ("failed", "other", "Gate locked, guard absent")
    assert pod[3] == env.clock() - timedelta(seconds=120)
    assert pod[5] is False and pod[6:] == (28.53, 77.22)
    (order_status,) = one(
        env,
        "SELECT o.status FROM orders o JOIN route_stops s ON s.order_id = o.id WHERE s.id = %s",
        stop,
    )
    assert order_status == "failed"
    today = env.client.get("/v1/driver/today", headers={"Authorization": f"Bearer {driver}"})
    assert today.json()["route"]["stops"][1]["status"] == "failed"


def test_a_route_must_be_started_first(env, driver, route) -> None:
    res = complete(env, driver, route.stops[0], failureReason="refused")
    assert res.status_code == 409 and error_code(res) == "route_not_started"


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({}, "failureReason"),
        ({"failureReason": "other"}, "note"),
        ({"failureReason": "other", "note": "   "}, "note"),
        ({"failureReason": "refused", "photoKey": "pod/x.jpg"}, "photoKey"),
        ({"failureReason": "refused", "codCollectedPaise": 100}, "codCollectedPaise"),
    ],
)
def test_reasons_are_checked(env, driver, started, body, field) -> None:
    res = complete(env, driver, started.stops[0], **body)
    assert res.status_code == 422, res.text
    assert res.json()["error"]["details"][0]["loc"] == ["body", field]


@pytest.mark.parametrize(
    "body", [{"failureReason": "dog_ate_it"}, {"failureReason": "refused", "note": "x" * 501}]
)
def test_unknown_reasons_and_long_notes_are_refused(env, driver, started, body) -> None:
    res = complete(env, driver, started.stops[0], **body)
    assert res.status_code == 422 and error_code(res) == "validation_error"


@pytest.mark.parametrize("reason", ["customer_not_available", "address_not_found", "refused"])
def test_the_listed_reasons_need_no_note(env, driver, started, reason) -> None:
    assert complete(env, driver, started.stops[0], failureReason=reason).status_code == 200


def test_the_first_outcome_wins(env, driver, started) -> None:
    stop, cid = started.stops[0], str(uuid.uuid4())
    first = complete(env, driver, stop, clientActionId=cid, failureReason="refused")
    assert first.status_code == 200
    res = complete(env, driver, stop, failureReason="address_not_found")  # another action
    assert res.status_code == 409 and error_code(res) == "stop_already_completed"
    assert res.json()["error"]["details"][0]["status"] == "failed"
    again = complete(env, driver, stop, clientActionId=cid, failureReason="refused")
    assert again.status_code == 200 and again.json() == first.json()  # a resend
    (n,) = one(env, "SELECT count(*) FROM pod WHERE route_stop_id = %s", stop)
    assert n == 1


def test_only_my_stops(env, people, driver, started) -> None:
    other = build(
        env, people.org_id, uuid.UUID(add_driver(env, people.org_id, "Karan")), day=route_day(env)
    )
    res = complete(env, driver, other.stops[0], failureReason="refused")
    assert res.status_code == 404 and error_code(res) == "not_found"


@pytest.mark.parametrize(
    ("captured_delta_s", "expected_delta_s", "late"),
    [
        (-30 * 60, -30 * 60, False),
        (-90 * 60, -60 * 60, False),  # before the route started: when it started
        (-61 * 60, -60 * 60, False),
        (600, 0, False),  # in the future: now
    ],
)
def test_completion_times_are_clamped(
    env, driver, started, captured_delta_s, expected_delta_s, late
) -> None:
    res = complete(env, driver, started.stops[0], failureReason="refused",
                   capturedAt=iso(env, captured_delta_s))  # fmt: skip
    assert res.status_code == 200, res.text
    expected = env.clock() + timedelta(seconds=expected_delta_s)
    assert datetime.fromisoformat(res.json()["completedAt"]) == expected
    assert res.json()["syncedLate"] is late


def test_a_failure_that_syncs_hours_later_is_kept_and_marked_late(env, driver, started) -> None:
    captured = iso(env, -30 * 60)
    env.clock.advance(3 * 3600)  # the phone was offline for three hours
    res = complete(env, driver, started.stops[2], failureReason="customer_not_available",
                   capturedAt=captured)  # fmt: skip
    assert res.status_code == 200 and res.json()["syncedLate"] is True
    assert datetime.fromisoformat(res.json()["completedAt"]) == datetime.fromisoformat(captured)
    (late,) = one(env, "SELECT synced_late FROM pod WHERE route_stop_id = %s", started.stops[2])
    assert late is True


# ------------------------------------------------------------------ deliveries (PR 7)


def upload_url(env: Env, access: str, stop: uuid.UUID):
    return post(env, access, f"/v1/driver/stops/{stop}/photo-upload", {})


def photo(env: Env, access: str, stop: uuid.UUID, **put) -> str:
    """Ask for an upload and "upload" it to the fake store; the key to complete with."""
    res = upload_url(env, access, stop)
    assert res.status_code == 200, res.text
    key = res.json()["key"]
    env.photos.put(key, **put)
    return key


def deliver(env: Env, access: str, stop: uuid.UUID, **body):
    return complete(env, access, stop, outcome="delivered", **body)


def set_cod(env: Env, stop: uuid.UUID, paise: int) -> None:
    env.db.execute(
        "UPDATE orders SET cod_amount_paise = %s FROM route_stops s "
        "WHERE s.id = %s AND orders.id = s.order_id",
        (paise, stop),
    )
    env.db.commit()


def test_a_photo_upload_is_for_one_key_of_my_stop(env, people, driver, route) -> None:
    stop = route.stops[0]
    res = upload_url(env, driver, stop)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["key"].startswith(f"pod/{people.org_id}/{stop}/") and body["key"].endswith(".jpg")
    assert body["fields"]["key"] == body["key"] and body["maxBytes"] == 1024 * 1024
    expires = datetime.fromisoformat(body["expiresAt"])
    assert expires == env.clock() + timedelta(minutes=10)
    assert upload_url(env, driver, stop).json()["key"] != body["key"]  # a new key each time

    other = build(
        env, people.org_id, uuid.UUID(add_driver(env, people.org_id, "Karan")), day=route_day(env)
    )
    res = upload_url(env, driver, other.stops[0])
    assert res.status_code == 404 and error_code(res) == "not_found"


def test_a_delivery_is_recorded(env, driver, started) -> None:
    stop = started.stops[0]
    set_cod(env, stop, 0)
    key = photo(env, driver, stop)
    res = deliver(env, driver, stop, photoKey=key, capturedAt=iso(env, -60),
                  location={"lat": 28.53, "lng": 77.22})  # fmt: skip
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "delivered" and body["failureReason"] is None
    pod = one(
        env,
        "SELECT outcome, photo_key, cod_collected_paise, failure_reason, code_status "
        "FROM pod WHERE route_stop_id = %s",
        stop,
    )
    assert pod == ("delivered", key, None, None, "unverified")  # a code was sent; none given
    (order_status,) = one(
        env,
        "SELECT o.status FROM orders o JOIN route_stops s ON s.order_id = o.id WHERE s.id = %s",
        stop,
    )
    assert order_status == "delivered"
    res = upload_url(env, driver, stop)  # done: no more photos for it
    assert res.status_code == 409 and error_code(res) == "stop_already_completed"


@pytest.mark.parametrize(
    "put",
    [
        None,  # never uploaded (or the upload failed)
        {"size": 1024 * 1024 + 1},  # bigger than allowed
        {"content_type": "image/png"},
    ],
)
def test_a_delivery_needs_its_photo_in_the_store(env, driver, started, put) -> None:
    stop = started.stops[0]
    set_cod(env, stop, 0)
    key = upload_url(env, driver, stop).json()["key"]
    if put is not None:
        env.photos.put(key, **put)
    cid = str(uuid.uuid4())
    res = deliver(env, driver, stop, clientActionId=cid, photoKey=key)
    assert res.status_code == 409 and error_code(res) == "photo_missing"
    assert res.json()["error"]["details"][0]["loc"] == ["body", "photoKey"]
    (n,) = one(env, "SELECT count(*) FROM pod WHERE route_stop_id = %s", stop)
    assert n == 0
    # The app uploads again and resends the same action: now it goes through.
    env.photos.put(key)
    assert deliver(env, driver, stop, clientActionId=cid, photoKey=key).status_code == 200


def test_the_photo_must_be_for_this_stop(env, driver, started) -> None:
    other_stop = photo(env, driver, started.stops[1])
    for key in (other_stop, "pod/../../etc/passwd.jpg", "anything.jpg"):
        res = deliver(env, driver, started.stops[0], photoKey=key)
        assert res.status_code == 422, res.text
        assert res.json()["error"]["details"][0]["loc"] == ["body", "photoKey"]


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({}, "photoKey"),
        ({"photoKey": "k", "failureReason": "refused"}, "failureReason"),
        ({"photoKey": "k", "note": "left with guard"}, "note"),
        ({"photoKey": "k", "codCollectedPaise": -1}, "codCollectedPaise"),
    ],
)
def test_delivery_fields_are_checked(env, driver, started, body, field) -> None:
    res = deliver(env, driver, started.stops[0], **body)
    assert res.status_code == 422, res.text
    assert res.json()["error"]["details"][0]["loc"][-1] == field


def test_cash_due_must_be_entered_and_a_different_amount_is_kept(env, driver, started) -> None:
    a, b = started.stops[0], started.stops[1]
    set_cod(env, a, 1_250_00)
    set_cod(env, b, 1_250_00)
    res = deliver(env, driver, a, photoKey=photo(env, driver, a))
    assert res.status_code == 422
    assert res.json()["error"]["details"][0]["loc"] == ["body", "codCollectedPaise"]
    res = deliver(env, driver, a, photoKey=photo(env, driver, a), codCollectedPaise=1_250_00)
    assert res.status_code == 200, res.text
    # Short by Rs 50: recorded as collected (the dispatcher sees the difference), not refused.
    res = deliver(env, driver, b, photoKey=photo(env, driver, b), codCollectedPaise=1_200_00)
    assert res.status_code == 200, res.text
    rows = env.db.execute(
        "SELECT s.id, p.cod_collected_paise, o.cod_amount_paise FROM pod p "
        "JOIN route_stops s ON s.id = p.route_stop_id JOIN orders o ON o.id = s.order_id "
        "WHERE s.id IN (%s, %s)",
        (a, b),
    ).fetchall()
    env.db.commit()
    assert {r[0]: r[1:] for r in rows} == {a: (1_250_00, 1_250_00), b: (1_200_00, 1_250_00)}


def test_no_cash_due_needs_no_amount(env, driver, started) -> None:
    stop = started.stops[0]
    set_cod(env, stop, 0)
    assert deliver(env, driver, stop, photoKey=photo(env, driver, stop)).status_code == 200


def test_a_store_outage_is_retried_not_refused(env, driver, started) -> None:
    stop = started.stops[0]
    set_cod(env, stop, 0)
    key = photo(env, driver, stop)
    env.photos.down = True
    res = deliver(env, driver, stop, photoKey=key)
    assert res.status_code == 503 and error_code(res) == "storage_unavailable"
    env.photos.down = False
    assert deliver(env, driver, stop, photoKey=key).status_code == 200


def test_a_delivery_resend_gets_the_first_answer(env, driver, started) -> None:
    stop, cid = started.stops[0], str(uuid.uuid4())
    set_cod(env, stop, 0)
    key = photo(env, driver, stop)
    first = deliver(env, driver, stop, clientActionId=cid, photoKey=key)
    assert first.status_code == 200
    env.photos.objects.clear()  # even if the photo were gone by now
    again = deliver(env, driver, stop, clientActionId=cid, photoKey=key)
    assert again.status_code == 200 and again.json() == first.json()
    res = complete(env, driver, stop, failureReason="refused")  # another action
    assert res.status_code == 409 and error_code(res) == "stop_already_completed"


# ------------------------------------------------------------------ isolation, privacy


def test_client_action_ids_are_per_org(env, driver, started) -> None:
    cid = str(uuid.uuid4())
    assert complete(env, driver, started.stops[0], clientActionId=cid,
                    failureReason="refused").status_code == 200  # fmt: skip
    other = seed(env.db)
    access = signed_in(env, lambda: env.driver_tokens(other.driver_phone))
    theirs = build(env, other.org_id, driver_of(env, other), day=route_day(env))
    assert start(env, access, theirs.route, clientActionId=cid).status_code == 200


def test_no_personal_data_in_driver_actions_or_logs(env, driver, started, capsys) -> None:
    note = "Mrs Sharma at +91 90000 00001 said come back tomorrow"
    capsys.readouterr()
    res = complete(env, driver, started.stops[0], failureReason="other", note=note)
    assert res.status_code == 200
    assert note not in res.text
    (response,) = one(
        env, "SELECT response::text FROM driver_actions WHERE route_stop_id = %s", started.stops[0]
    )
    assert "Sharma" not in response and "90000 00001" not in response
    out = capsys.readouterr()
    assert "Sharma" not in out.out + out.err


# ------------------------------------------------------------------ the console sees it (#71)


def test_the_planner_shows_driver_progress(planner) -> None:  # noqa: F811
    env, (people, depot, _vans, api) = planner
    p = todays(env, api, depot)
    a, _ = two_routes(p)
    ravi_id = add_driver(env, people.org_id, "Ravi Kumar")
    p = set_driver(api, p, a["id"], ravi_id).json()
    p = staffed(env, people, api, p)
    p = publish(api, p, acceptViolations=True).json()
    assert p["started"] is False
    route = next(r for r in p["routesDetail"] if r["id"] == a["id"])
    assert (route["status"], route["startedAt"], route["done"]) == ("planned", None, 0)
    assert {st["status"] for st in route["stops"]} == {"pending"}

    ravi = env.driver_tokens(phone_of(env, ravi_id))["accessToken"]
    assert start(env, ravi, uuid.UUID(a["id"])).status_code == 200
    first, second = route["stops"][0], route["stops"][1]
    assert complete(env, ravi, uuid.UUID(first["id"]), failureReason="refused").status_code == 200
    captured = (env.clock() - timedelta(hours=3)).isoformat()
    res = complete(env, ravi, uuid.UUID(second["id"]), failureReason="other", note="Gate locked",
                   capturedAt=captured)  # fmt: skip
    assert res.status_code == 200, res.text

    detail = api.get(f"/v1/plans/{p['id']}").json()
    assert detail["started"] is True
    route = next(r for r in detail["routesDetail"] if r["id"] == a["id"])
    assert route["status"] == "in_progress" and route["startedAt"] is not None
    assert route["done"] == 2
    s1, s2 = route["stops"][0], route["stops"][1]
    assert (s1["status"], s1["failureReason"], s1["syncedLate"]) == ("failed", "refused", False)
    assert s1["completedAt"] is not None
    assert (s2["status"], s2["failureReason"]) == ("failed", "other")
    assert s2["note"]  # the driver's note on a failure is part of the POD (#16 PR 9)
    others = [r for r in detail["routesDetail"] if r["id"] != a["id"]]
    assert all(r["status"] == "planned" and r["done"] == 0 for r in others)

    # A delivery with a photo: the plan says so (the link itself comes from /photo, on click).
    third = uuid.UUID(route["stops"][2]["id"])
    env.db.execute(
        "UPDATE orders SET cod_amount_paise = 0 FROM route_stops s WHERE s.id = %s "
        "AND orders.id = s.order_id",
        (third,),
    )
    env.db.commit()
    res = deliver(env, ravi, third, photoKey=photo(env, ravi, third))
    assert res.status_code == 200, res.text
    stops = next(r for r in api.get(f"/v1/plans/{p['id']}").json()["routesDetail"]
                 if r["id"] == a["id"])["stops"]  # fmt: skip
    assert [st["hasPhoto"] for st in stops[:3]] == [False, False, True]


def test_the_console_gets_a_short_lived_link_to_the_photo(env, people, driver, started) -> None:
    stop = started.stops[0]
    set_cod(env, stop, 0)
    key = photo(env, driver, stop)
    assert deliver(env, driver, stop, photoKey=key).status_code == 200
    console = signed_in(env, lambda: env.tokens(people.dispatcher))

    res = env.get(f"/v1/stops/{stop}/photo", console)
    assert res.status_code == 200, res.text
    assert res.json()["url"] == f"http://fake-store/pod/{key}?ttl=300"
    assert datetime.fromisoformat(res.json()["expiresAt"]) == env.clock() + timedelta(minutes=5)

    no_photo = env.get(f"/v1/stops/{started.stops[1]}/photo", console)
    assert no_photo.status_code == 404 and error_code(no_photo) == "not_found"
    assert env.get(f"/v1/stops/{stop}/photo", driver).status_code == 403  # console only
    other = seed(env.db)
    theirs = signed_in(env, lambda: env.tokens(other.dispatcher))
    assert env.get(f"/v1/stops/{stop}/photo", theirs).status_code == 404  # another org's
