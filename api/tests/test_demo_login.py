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
    assert env.sms.last_code(other) is not None  # another demo-org driver: a normal SMS
    res = verify(env, other, CODE)
    assert res.status_code == 401 and error_code(res) == "invalid_code"


def test_demo_login_is_off_unless_configured(make_env) -> None:
    env = make_env()
    people = seed(env.db)
    make_demo(env, people)
    assert request(env, people.driver_phone).status_code == 202
    assert env.sms.last_code(people.driver_phone) is not None
    assert verify(env, people.driver_phone, CODE).status_code == 401


def test_demo_login_needs_an_active_driver(make_env) -> None:
    base = make_env()
    people = seed(base.db)
    make_demo(base, people)
    base.db.execute("UPDATE users SET is_active = false WHERE id = %s", (people.driver_user_id,))
    base.db.commit()
    env = demo_env(make_env, people.driver_phone)
    assert verify(env, people.driver_phone, CODE).status_code == 401
