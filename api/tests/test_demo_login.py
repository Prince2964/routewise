"""Demo login for Google Play review (#15): a fixed code for one configured phone, only for a
driver in a demo org, and never sent by SMS or written to the logs."""

import pytest

from tests.apienv import Env, People, error_code, random_phone, seed

pytestmark = pytest.mark.integration

CODE = "246810"


def demo_env(make_env, phone: str) -> Env:
    return make_env(demo_login_phone=phone, demo_login_code=CODE)


def request(env: Env, phone: str):
    return env.client.post("/v1/auth/otp/request", json={"phone": phone})


def verify(env: Env, phone: str, code: str):
    return env.client.post("/v1/auth/otp/verify", json={"phone": phone, "code": code})


def make_demo(env: Env, people: People) -> None:
    env.db.execute("UPDATE orgs SET is_demo = true WHERE id = %s", (people.org_id,))
    env.db.commit()


def test_demo_phone_in_a_demo_org_logs_in_with_the_fixed_code(make_env, capsys) -> None:
    base = make_env()
    people = seed(base.db)
    make_demo(base, people)
    env = demo_env(make_env, people.driver_phone)

    assert request(env, people.driver_phone).status_code == 202
    assert env.sms.sent == []  # no SMS for the demo phone
    for _ in range(2):  # the code is fixed, not single-use
        res = verify(env, people.driver_phone, CODE)
        assert res.status_code == 200, res.text
        assert res.json()["user"]["role"] == "driver"
        assert res.json()["user"]["orgId"] == str(people.org_id)
    assert CODE not in capsys.readouterr().out  # never logged


def test_the_demo_code_does_not_work_outside_a_demo_org(make_env) -> None:
    """A real org's driver with the demo phone gets the normal SMS code, and only that works."""
    base = make_env()
    people = seed(base.db)  # not a demo org
    env = demo_env(make_env, people.driver_phone)

    assert request(env, people.driver_phone).status_code == 202
    sms_code = env.sms.last_code(people.driver_phone)
    assert sms_code is not None
    res = verify(env, people.driver_phone, CODE)
    assert res.status_code == 401 and error_code(res) == "invalid_code"
    assert verify(env, people.driver_phone, sms_code).status_code == 200


def test_the_demo_code_works_only_for_the_configured_phone(make_env) -> None:
    base = make_env()
    people = seed(base.db)
    make_demo(base, people)
    other = random_phone()
    base.db.execute(
        "INSERT INTO users (org_id, name, role, phone) VALUES (%s, 'Other', 'driver', %s)",
        (people.org_id, other),
    )
    base.db.commit()
    env = demo_env(make_env, people.driver_phone)

    assert request(env, other).status_code == 202
    # Another demo-org driver: a normal code, to the console sender (never a real SMS).
    assert env.demo_sms.last_code(other) is not None and env.sms.sent == []
    res = verify(env, other, CODE)
    assert res.status_code == 401 and error_code(res) == "invalid_code"


def test_demo_login_is_off_unless_configured(make_env) -> None:
    env = make_env()
    people = seed(env.db)
    make_demo(env, people)
    assert request(env, people.driver_phone).status_code == 202
    assert env.demo_sms.last_code(people.driver_phone) is not None  # a normal code, no SMS
    assert verify(env, people.driver_phone, CODE).status_code == 401


def test_demo_login_needs_an_active_driver(make_env) -> None:
    base = make_env()
    people = seed(base.db)
    make_demo(base, people)
    base.db.execute("UPDATE users SET is_active = false WHERE id = %s", (people.driver_user_id,))
    base.db.commit()
    env = demo_env(make_env, people.driver_phone)
    assert verify(env, people.driver_phone, CODE).status_code == 401


# ------------------------------------------------------------------ demo orgs never send SMS


def test_a_demo_orgs_codes_never_go_through_the_real_sender(make_env) -> None:
    """`env.sms` stands in for MSG91: a demo org's driver gets a normal code (no demo login
    configured here), but it goes to the demo sender, never to the real one."""
    env = make_env()
    people = seed(env.db)
    make_demo(env, people)

    assert request(env, people.driver_phone).status_code == 202
    assert env.sms.sent == []
    code = env.demo_sms.last_code(people.driver_phone)
    assert code is not None
    assert verify(env, people.driver_phone, code).status_code == 200


def test_other_orgs_still_get_real_sms(make_env) -> None:
    env = make_env()
    people = seed(env.db)
    assert request(env, people.driver_phone).status_code == 202
    assert env.sms.last_code(people.driver_phone) is not None
    assert env.demo_sms.sent == []


def test_demo_codes_go_to_the_console_sender_by_default(make_env, capsys) -> None:
    """With only the real sender configured (MSG91 in prod), demo orgs use the console sender:
    the code is in the API log, and the real sender sends nothing."""
    from fastapi.testclient import TestClient

    from app.auth.sms import ConsoleSmsSender, FakeSmsSender
    from app.main import create_app

    base = make_env()
    people = seed(base.db)
    make_demo(base, people)
    real = FakeSmsSender()
    app = create_app(base.settings, sms_sender=real, clock=base.clock)
    assert isinstance(app.state.demo_sms_sender, ConsoleSmsSender)
    with TestClient(app) as client:
        capsys.readouterr()
        res = client.post("/v1/auth/otp/request", json={"phone": people.driver_phone})
        assert res.status_code == 202
    assert real.sent == []
    out = capsys.readouterr().out
    assert "otp sms (console sender, not sent)" in out and '"code"' in out
