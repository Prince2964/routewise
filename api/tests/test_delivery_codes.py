"""The customer's delivery code (#16 PR 8): texted when the route starts, checked online (3 wrong
tries), resent on request, and recorded on the delivery (never refused). The code never reaches
the driver: not in a response, not in the database, not in a log."""

import uuid
from datetime import datetime, timedelta

import pytest
from structlog.testing import capture_logs

from app.config import load_settings
from app.driver import codes
from tests import test_driver_actions as actions
from tests.apienv import Env, error_code, seed
from tests.test_driver_actions import (
    complete,
    deliver,
    iso,
    one,
    photo,
    post,
    route_day,
    set_cod,
    signed_in,
    start,
)
from tests.test_driver_today import build, phone_of, planner  # noqa: F401 (fixtures they use)

# The driver-action fixtures: a signed-in driver, today's route, and that route started.
driver, route, started = actions.driver, actions.route, actions.started
from tests.test_plan_publish import add_driver

# ------------------------------------------------------------------ units (no database)


def test_codes_are_four_digits_and_only_their_hmac_is_kept() -> None:
    settings = load_settings(app_env="test")
    org, stop = uuid.uuid4(), uuid.uuid4()
    assert all(len(c) == 4 and c.isdigit() for c in (codes.new_code() for _ in range(200)))
    h = codes.digest(settings, org, stop, "0420")
    assert len(h) == 32 and b"0420" not in h
    assert h == codes.digest(settings, org, stop, "0420")
    assert h != codes.digest(settings, org, uuid.uuid4(), "0420")  # bound to the stop
    assert h != codes.digest(settings, uuid.uuid4(), stop, "0420")  # and the org
    other_key = load_settings(app_env="test", jwt_secret="another-secret-" + "x" * 32)
    assert h != codes.digest(other_key, org, stop, "0420")


# ------------------------------------------------------------------ with the API


def ref_of(env: Env, stop: uuid.UUID) -> str:
    (ref,) = one(
        env,
        "SELECT o.external_ref FROM orders o JOIN route_stops s ON s.order_id = o.id "
        "WHERE s.id = %s",
        stop,
    )
    return ref


def code_of(env: Env, stop: uuid.UUID) -> str:
    """The code the customer got (from the fake SMS gateway)."""
    code = env.sms.delivery_code(ref_of(env, stop))
    assert code is not None
    return code


def wrong(code: str) -> str:
    return f"{(int(code) + 1) % 10_000:04d}"


def check(env: Env, access: str, stop: uuid.UUID, code: str):
    return post(env, access, f"/v1/driver/stops/{stop}/check-code", {"code": code})


def resend(env: Env, access: str, stop: uuid.UUID):
    return post(env, access, f"/v1/driver/stops/{stop}/customer-code", {})


def delivered(env: Env, access: str, stop: uuid.UUID, **body):
    set_cod(env, stop, 0)
    res = deliver(env, access, stop, photoKey=photo(env, access, stop), **body)
    assert res.status_code == 200, res.text
    return res


def code_status(env: Env, stop: uuid.UUID) -> str | None:
    return one(env, "SELECT code_status FROM pod WHERE route_stop_id = %s", stop)[0]


def code_rows(env: Env, stop: uuid.UUID) -> int:
    return one(env, "SELECT count(*) FROM delivery_codes WHERE route_stop_id = %s", stop)[0]


def values(obj) -> list:
    """Every scalar in a JSON document."""
    if isinstance(obj, dict):
        return [v for x in obj.values() for v in values(x)]
    if isinstance(obj, list):
        return [v for x in obj for v in values(x)]
    return [obj]


@pytest.mark.integration
def test_starting_the_route_texts_each_customer_a_code(env, driver, route) -> None:
    action = str(uuid.uuid4())
    res = start(env, driver, route.route, clientActionId=action, startedAt=iso(env, -600))
    assert res.status_code == 200, res.text
    assert [(p, r) for p, _, r in env.sms.delivery_codes] == [
        (one(env, "SELECT o.customer_phone FROM orders o JOIN route_stops s "
             "ON s.order_id = o.id WHERE s.id = %s", stop)[0], ref_of(env, stop))
        for stop in route.stops
    ]  # fmt: skip
    rows = env.db.execute(
        "SELECT code_hash, attempts, sends, sent_at FROM delivery_codes "
        "WHERE route_stop_id = ANY(%s)",
        (route.stops,),
    ).fetchall()
    env.db.commit()
    assert len(rows) == 3
    for (h, attempts, sends, sent_at), (_, code, _) in zip(rows, env.sms.delivery_codes):
        assert len(h) == 32 and code.encode() not in bytes(h)  # an HMAC, never the code
        assert (attempts, sends, sent_at) == (0, 1, env.clock())

    # Starting again (the outbox resending, or another tap) texts nobody again.
    action = str(uuid.uuid4())
    assert start(env, driver, route.route, clientActionId=action).status_code == 200
    assert start(env, driver, route.route, clientActionId=action).status_code == 200
    assert len(env.sms.delivery_codes) == 3


@pytest.mark.integration
def test_the_code_never_reaches_the_driver(env, driver, route) -> None:
    with capture_logs() as logs:
        res = start(env, driver, route.route, startedAt=iso(env, -600))
        stop = route.stops[1]
        code = code_of(env, stop)
        answers = [
            res.json(),
            env.get("/v1/driver/today", driver).json(),
            check(env, driver, stop, wrong(code)).json(),
        ]
        env.clock.t += timedelta(seconds=61)
        answers.append(resend(env, driver, stop).json())
        code = code_of(env, stop)  # the new one
        answers += [
            check(env, driver, stop, code).json(),
            delivered(env, driver, stop, customerCode=code).json(),
        ]
    codes_sent = {c for _, c, _ in env.sms.delivery_codes}
    for answer in answers:
        assert not codes_sent & {str(v) for v in values(answer)}, answer
    stored = env.db.execute("SELECT response FROM driver_actions").fetchall()
    env.db.commit()
    for (body,) in stored:
        assert not codes_sent & {str(v) for v in values(body)}
    for event in logs:  # the fake sender logs nothing; real senders don't log the code
        assert not codes_sent & {str(v) for v in event.values()}, event
    assert code_status(env, stop) == "verified"


@pytest.mark.integration
def test_the_right_code_verifies_the_delivery(env, driver, started) -> None:
    stop = started.stops[0]
    code = code_of(env, stop)
    res = check(env, driver, stop, code)
    assert res.json() == {"result": "matched", "attemptsLeft": 3}
    assert check(env, driver, stop, code).json()["result"] == "matched"  # not used up
    delivered(env, driver, stop, customerCode=code)
    assert code_status(env, stop) == "verified"
    assert code_rows(env, stop) == 0  # gone once the stop has its outcome


@pytest.mark.integration
def test_a_wrong_or_missing_code_is_recorded_not_refused(env, driver, started) -> None:
    a, b = started.stops[0], started.stops[1]
    delivered(env, driver, a, customerCode=wrong(code_of(env, a)))  # e.g. typed offline
    delivered(env, driver, b)  # the customer had no code to give
    assert code_status(env, a) == code_status(env, b) == "unverified"


@pytest.mark.integration
def test_three_wrong_tries_lock_the_code(env, driver, started) -> None:
    stop = started.stops[0]
    code = code_of(env, stop)
    got = [check(env, driver, stop, wrong(code)).json() for _ in range(3)]
    assert got == [
        {"result": "wrong", "attemptsLeft": 2},
        {"result": "wrong", "attemptsLeft": 1},
        {"result": "locked", "attemptsLeft": 0},
    ]
    assert check(env, driver, stop, code).json() == {"result": "locked", "attemptsLeft": 0}
    delivered(env, driver, stop, customerCode=code)  # even the right one, now
    assert code_status(env, stop) == "unverified"


@pytest.mark.integration
def test_no_phone_means_no_code(env, driver, route) -> None:
    stop = route.stops[2]
    env.db.execute(
        "UPDATE orders SET customer_phone = NULL FROM route_stops s "
        "WHERE s.id = %s AND orders.id = s.order_id",
        (stop,),
    )
    env.db.commit()
    assert start(env, driver, route.route).status_code == 200
    assert len(env.sms.delivery_codes) == 2
    assert check(env, driver, stop, "1234").json() == {"result": "not_sent", "attemptsLeft": 0}
    res = resend(env, driver, stop)
    assert res.status_code == 409 and error_code(res) == "no_customer_phone"
    delivered(env, driver, stop, customerCode="1234")
    assert code_status(env, stop) == "not_sent"


@pytest.mark.integration
def test_a_text_that_failed_can_be_sent_again(env, driver, route) -> None:
    env.sms.fail_delivery_codes = True
    assert start(env, driver, route.route).status_code == 200  # the start still counts
    stop = route.stops[0]
    assert one(env, "SELECT sent_at FROM delivery_codes WHERE route_stop_id = %s", stop) == (None,)
    assert check(env, driver, stop, "1234").json()["result"] == "not_sent"

    res = resend(env, driver, stop)
    assert res.status_code == 503 and error_code(res) == "sms_unavailable"
    env.sms.fail_delivery_codes = False
    res = resend(env, driver, stop)
    assert res.status_code == 200, res.text
    assert res.json()["sendsLeft"] == 2
    assert check(env, driver, stop, code_of(env, stop)).json()["result"] == "matched"


@pytest.mark.integration
def test_resend_replaces_the_code_with_fresh_tries(env, driver, started) -> None:
    stop = started.stops[0]
    old = code_of(env, stop)
    for _ in range(2):
        check(env, driver, stop, wrong(old))

    res = resend(env, driver, stop)
    assert res.status_code == 429 and error_code(res) == "code_sent_recently"
    assert res.json()["error"]["details"][0]["retryAfterS"] == 60
    assert res.headers["retry-after"] == "60"

    env.clock.t += timedelta(seconds=61)
    res = resend(env, driver, stop)
    assert res.status_code == 200, res.text
    assert res.json()["sendsLeft"] == 1  # the first text and this one
    assert datetime.fromisoformat(res.json()["sentAt"]) == env.clock()
    new = code_of(env, stop)
    if new != old:
        assert check(env, driver, stop, old).json() == {"result": "wrong", "attemptsLeft": 2}
    assert check(env, driver, stop, new).json()["result"] == "matched"

    env.clock.t += timedelta(seconds=61)
    assert resend(env, driver, stop).status_code == 200  # the third text
    env.clock.t += timedelta(seconds=61)
    res = resend(env, driver, stop)
    assert res.status_code == 429 and error_code(res) == "too_many_codes"


@pytest.mark.integration
def test_codes_are_only_for_my_open_stops(env, people, driver, route) -> None:
    stop = route.stops[0]
    res = resend(env, driver, stop)
    assert res.status_code == 409 and error_code(res) == "route_not_started"
    assert start(env, driver, route.route).status_code == 200

    other = build(env, people.org_id, add_driver(env, people.org_id, "Karan"), day=route_day(env))
    for res in (check(env, driver, other.stops[0], "1234"), resend(env, driver, other.stops[0])):
        assert res.status_code == 404 and error_code(res) == "not_found"

    res = complete(env, driver, stop, failureReason="refused", customerCode="1234")
    assert res.status_code == 422  # a code is only for deliveries
    assert complete(env, driver, stop, failureReason="refused").status_code == 200
    assert code_rows(env, stop) == 0  # a failed stop's code is gone too
    for res in (check(env, driver, stop, "1234"), resend(env, driver, stop)):
        assert res.status_code == 409 and error_code(res) == "stop_already_completed"

    console = signed_in(env, lambda: env.tokens(people.dispatcher))
    assert check(env, console, route.stops[1], "1234").status_code == 403
    res = check(env, driver, route.stops[1], "12a4")
    assert res.status_code == 422


@pytest.mark.integration
def test_a_demo_org_texts_through_the_console_sender(env, people, driver, route) -> None:
    env.db.execute("UPDATE orgs SET is_demo = true WHERE id = %s", (people.org_id,))
    env.db.commit()
    assert start(env, driver, route.route).status_code == 200
    assert env.sms.delivery_codes == [] and len(env.demo_sms.delivery_codes) == 3


@pytest.mark.integration
def test_the_console_sees_whether_the_code_was_verified(env, people, driver, started) -> None:
    a, b = started.stops[0], started.stops[1]
    delivered(env, driver, a, customerCode=code_of(env, a))
    delivered(env, driver, b, customerCode=wrong(code_of(env, b)))
    complete(env, driver, started.stops[2], failureReason="refused")
    console = signed_in(env, lambda: env.tokens(people.dispatcher))
    plan = env.get(f"/v1/plans/{started.plan}", console).json()
    stops = next(r for r in plan["routesDetail"] if r["id"] == str(started.route))["stops"]
    assert [st["codeStatus"] for st in stops] == ["verified", "unverified", None]


@pytest.mark.integration
def test_another_org_cant_check_my_codes(env, driver, started) -> None:
    other = seed(env.db)
    theirs = signed_in(env, lambda: env.driver_tokens(other.driver_phone))
    stop = started.stops[0]
    res = check(env, theirs, stop, code_of(env, stop))
    assert res.status_code == 404


@pytest.mark.integration
def test_today_says_which_customers_got_a_code(env, driver, started) -> None:
    stops = env.get("/v1/driver/today", driver).json()["route"]["stops"]
    assert [s["codeSent"] for s in stops] == [True, True, True]
    for s in stops:  # whether a code was sent, never the code
        assert not {c for _, c, _ in env.sms.delivery_codes} & {str(v) for v in s.values()}


@pytest.mark.integration
def test_a_route_started_before_codes_existed_still_delivers(env, driver, started) -> None:
    # As if started by the API before #16 PR 8: no codes anywhere.
    env.db.execute("DELETE FROM delivery_codes WHERE route_stop_id = ANY(%s)", (started.stops,))
    env.db.commit()
    stops = env.get("/v1/driver/today", driver).json()["route"]["stops"]
    assert [s["codeSent"] for s in stops] == [False, False, False]
    a, b = started.stops[0], started.stops[1]
    assert check(env, driver, a, "1234").json() == {"result": "not_sent", "attemptsLeft": 0}
    delivered(env, driver, a, customerCode="1234")  # whatever the driver typed
    delivered(env, driver, b)
    assert code_status(env, a) == code_status(env, b) == "not_sent"  # "No code" in the console
    # The driver can still have one sent now.
    c = started.stops[2]
    assert resend(env, driver, c).status_code == 200
    assert check(env, driver, c, code_of(env, c)).json()["result"] == "matched"
