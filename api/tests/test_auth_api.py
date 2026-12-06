"""Auth endpoints end to end, against a migrated throwaway database and real Redis."""

import asyncio
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import redis

from app.auth import passwords
from app.auth import repository as repo
from app.auth.tokens import create_access_token
from app.config import load_settings
from app.deps import create_resources, set_org
from tests.apienv import PASSWORD, Env, error_code, random_phone, seed

pytestmark = pytest.mark.integration

# ------------------------------------------------------------------ email + password


def test_login_returns_tokens_and_user(env, people) -> None:
    res = env.login(people.admin.upper())  # email is case-insensitive
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["tokenType"] == "bearer"
    assert body["expiresIn"] == 15 * 60
    assert body["user"]["role"] == "org_admin"
    assert body["user"]["orgId"] == str(people.org_id)
    last = env.db.execute(
        "SELECT last_login_at FROM users WHERE email = %s", (people.admin,)
    ).fetchone()[0]
    assert last is not None


def test_wrong_password_and_unknown_email_look_the_same(env, people, monkeypatch) -> None:
    dummy_checks = []
    real = passwords.verify_dummy
    monkeypatch.setattr(passwords, "verify_dummy", lambda pw: (dummy_checks.append(1), real(pw)))

    wrong = env.login(people.admin, "not-the-password")
    unknown = env.login(f"nobody-{uuid.uuid4().hex}@example.com")
    for res in (wrong, unknown):
        assert res.status_code == 401
        assert res.json()["error"]["code"] == "invalid_credentials"
        assert res.json()["error"]["message"] == "wrong email or password"
    assert dummy_checks == [1]  # the unknown email still paid for a hash check


def test_user_without_password_cannot_use_password_login(env, people) -> None:
    env.db.execute(
        "UPDATE users SET email = %s WHERE id = %s",
        (f"drv-{uuid.uuid4().hex[:6]}@example.com", people.driver_user_id),
    )
    email = env.db.execute(
        "SELECT email FROM users WHERE id = %s", (people.driver_user_id,)
    ).fetchone()[0]
    env.db.commit()
    assert error_code(env.login(email, "anything-at-all")) == "invalid_credentials"


def test_disabled_account_is_not_found_by_login(env, people) -> None:
    # Login only matches active users (#10), so a disabled account looks like any wrong login.
    env.db.execute("UPDATE users SET is_active = false WHERE email = %s", (people.admin,))
    env.db.commit()
    for password in ("wrong-password", PASSWORD):
        res = env.login(people.admin, password)
        assert res.status_code == 401 and error_code(res) == "invalid_credentials"


def test_email_login_finds_the_active_account_among_inactive_ones(env, people) -> None:
    # The same email, deactivated in another org, doesn't get in the way.
    other = seed(env.db)
    env.db.execute("UPDATE users SET is_active = false WHERE email = %s", (other.admin,))
    env.db.execute("UPDATE users SET email = %s WHERE email = %s", (people.admin, other.admin))
    env.db.commit()
    res = env.login(people.admin)
    assert res.status_code == 200
    assert res.json()["user"]["orgId"] == str(people.org_id)


def test_failed_logins_are_limited_per_email(make_env) -> None:
    env = make_env(login_failures_per_email=3)
    people = seed(env.db)
    for _ in range(3):
        assert env.login(people.admin, "wrong-password").status_code == 401
    blocked = env.login(people.admin)  # even the right password
    assert blocked.status_code == 429 and error_code(blocked) == "too_many_requests"
    assert int(blocked.headers["retry-after"]) > 0
    assert env.login(people.dispatcher).status_code == 200  # other emails unaffected


def test_success_clears_the_failure_count(make_env) -> None:
    env = make_env(login_failures_per_email=3)
    people = seed(env.db)
    for _ in range(2):
        env.login(people.admin, "wrong-password")
    assert env.login(people.admin).status_code == 200
    for _ in range(2):
        env.login(people.admin, "wrong-password")
    assert env.login(people.admin).status_code == 200


def test_login_attempts_per_ip_are_configurable(make_env) -> None:
    env = make_env(login_attempts_per_ip=4)
    people = seed(env.db)
    codes = [env.login(people.dispatcher).status_code for _ in range(5)]
    assert codes == [200, 200, 200, 200, 429]


def test_per_ip_limits_trust_forwarded_for_only_from_our_proxies(make_env) -> None:
    """#118: behind Caddy and the console, the API sees their addresses. uvicorn's proxy headers
    (on by default; FORWARDED_ALLOW_IPS lists the proxies) put the visitor's IP in its place,
    but only for requests from those proxies: anyone else's X-Forwarded-For is ignored."""
    from fastapi.testclient import TestClient
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    env = make_env(login_attempts_per_ip=2)
    people = seed(env.db)
    behind = ProxyHeadersMiddleware(env.client.app, trusted_hosts=["172.30.0.10", "172.30.0.11"])

    def login_from(host: str, forwarded: str) -> int:
        client = TestClient(behind, client=(host, 40000))
        client.portal = env.client.portal  # the app's loop (its Redis and DB pools live there)
        body = {"email": people.dispatcher, "password": PASSWORD}
        return client.post(
            "/v1/auth/login", json=body, headers={"x-forwarded-for": forwarded}
        ).status_code

    # Through a proxy, each visitor has their own bucket: one using it up doesn't lock out others.
    assert [login_from("172.30.0.10", "203.0.113.1") for _ in range(3)] == [200, 200, 429]
    assert login_from("172.30.0.11", "203.0.113.2") == 200
    # A client's own claim before the proxy's entry doesn't buy a fresh bucket.
    assert login_from("172.30.0.10", "198.51.100.9, 203.0.113.1") == 429
    # Not from a proxy: the header is ignored and the caller is counted as itself.
    assert [login_from("198.51.100.1", f"203.0.113.{i}") for i in (3, 4, 5)] == [200, 200, 429]


# ------------------------------------------------------------------ access tokens and roles


def test_missing_bad_and_expired_access_tokens(env, people) -> None:
    missing = env.client.get("/v1/me")
    assert missing.status_code == 401 and missing.headers["www-authenticate"] == "Bearer"
    assert error_code(env.get("/v1/me", "not.a.jwt")) == "unauthorized"

    old = datetime.now(UTC) - timedelta(hours=1)
    expired = create_access_token(
        env.settings, user_id=people.driver_user_id, org_id=people.org_id, role="driver", now=old
    )
    res = env.get("/v1/me", expired)
    assert res.status_code == 401 and error_code(res) == "token_expired"


def test_each_role_reaches_its_endpoints_and_nothing_else(env, people) -> None:
    access = {
        "org_admin": env.tokens(people.admin)["accessToken"],
        "dispatcher": env.tokens(people.dispatcher)["accessToken"],
        "driver": env.driver_tokens(people.driver_phone)["accessToken"],
    }
    expected = {
        "/v1/me": {"org_admin": 200, "dispatcher": 200, "driver": 200},
        "/v1/org": {"org_admin": 200, "dispatcher": 200, "driver": 403},
        "/v1/users": {"org_admin": 200, "dispatcher": 403, "driver": 403},
        "/v1/driver/me": {"org_admin": 403, "dispatcher": 403, "driver": 200},
        "/v1/driver/today": {"org_admin": 403, "dispatcher": 403, "driver": 200},
    }
    for path, by_role in expected.items():
        for role, status in by_role.items():
            res = env.get(path, access[role])
            assert res.status_code == status, (path, role, res.text)
            if status == 403:
                assert error_code(res) == "forbidden"


def test_me_returns_user_and_org(env, people) -> None:
    body = env.get("/v1/me", env.tokens(people.dispatcher)["accessToken"]).json()
    assert body["user"]["email"] == people.dispatcher
    assert body["org"]["id"] == str(people.org_id)
    assert body["org"]["timezone"] == "Asia/Kolkata"
    assert body["org"]["isDemo"] is False  # only seed-demo's org shows the demo badge (#120)


def test_users_lists_only_the_admins_org(env, people) -> None:
    other = seed(env.db)
    users = env.get("/v1/users", env.tokens(people.admin)["accessToken"]).json()
    assert {u["orgId"] for u in users} == {str(people.org_id)}
    assert len(users) == 3
    assert other.admin not in {u["email"] for u in users}


def test_driver_me(env, people) -> None:
    body = env.get("/v1/driver/me", env.driver_tokens(people.driver_phone)["accessToken"]).json()
    assert body["phone"] == people.driver_phone
    assert body["defaultVehicle"] is None


def test_driver_without_a_profile_gets_404(env) -> None:
    people = seed(env.db, driver_profile=False)
    res = env.get("/v1/driver/me", env.driver_tokens(people.driver_phone)["accessToken"])
    assert res.status_code == 404


def test_deactivated_user_loses_me_at_once(env, people) -> None:
    access = env.tokens(people.dispatcher)["accessToken"]
    env.db.execute("UPDATE users SET is_active = false WHERE email = %s", (people.dispatcher,))
    env.db.commit()
    assert env.get("/v1/me", access).status_code == 401


# ------------------------------------------------------------------ refresh tokens


def family_of(env: Env, raw: str) -> uuid.UUID:
    from app.auth.tokens import hash_refresh_token

    return env.db.execute(
        "SELECT family_id FROM refresh_tokens WHERE token_hash = %s", (hash_refresh_token(raw),)
    ).fetchone()[0]


def test_refresh_rotates(env, people) -> None:
    first = env.tokens(people.dispatcher)
    second = env.refresh(first["refreshToken"])
    assert second.status_code == 200
    body = second.json()
    assert body["refreshToken"] != first["refreshToken"]
    assert env.get("/v1/me", body["accessToken"]).status_code == 200
    assert family_of(env, body["refreshToken"]) == family_of(env, first["refreshToken"])
    stored = env.db.execute("SELECT token_hash FROM refresh_tokens").fetchall()
    assert all(first["refreshToken"].encode() not in bytes(h) for (h,) in stored)


def test_retry_within_grace_window_gets_a_fresh_pair(env, people) -> None:
    """A driver on a weak network refreshes, loses the response, and retries."""
    old = env.tokens(people.dispatcher)["refreshToken"]
    lost = env.refresh(old).json()["refreshToken"]  # response never reached the phone
    env.clock.advance(30)
    retry = env.refresh(old)
    assert retry.status_code == 200
    fresh = retry.json()["refreshToken"]
    assert fresh not in (old, lost)
    assert family_of(env, fresh) == family_of(env, old)
    # The family is intact: both new tokens still work.
    assert env.refresh(fresh).status_code == 200
    assert env.refresh(lost).status_code == 200


def test_reuse_after_grace_window_revokes_the_family(env, people) -> None:
    old = env.tokens(people.dispatcher)["refreshToken"]
    current = env.refresh(old).json()["refreshToken"]
    env.clock.advance(61)
    reused = env.refresh(old)
    assert reused.status_code == 401 and error_code(reused) == "invalid_refresh_token"
    # The revocation was committed: the legitimate holder must sign in again.
    assert env.refresh(current).status_code == 401
    revoked = env.db.execute(
        "SELECT count(*) FILTER (WHERE revoked_at IS NULL) FROM refresh_tokens "
        "WHERE family_id = %s",
        (family_of(env, old),),
    ).fetchone()[0]
    assert revoked == 0


def test_grace_window_is_a_setting(make_env) -> None:
    env = make_env(refresh_reuse_grace_s=0)
    people = seed(env.db)
    old = env.tokens(people.dispatcher)["refreshToken"]
    current = env.refresh(old).json()["refreshToken"]
    env.clock.advance(1)
    assert env.refresh(old).status_code == 401
    assert env.refresh(current).status_code == 401


def test_other_logins_survive_a_revoked_family(env, people) -> None:
    phone_login = env.tokens(people.dispatcher)["refreshToken"]
    laptop = env.tokens(people.dispatcher)["refreshToken"]
    env.refresh(phone_login)
    env.clock.advance(120)
    env.refresh(phone_login)  # reuse: revokes the phone family only
    assert env.refresh(laptop).status_code == 200


def test_expired_refresh_token(env, people) -> None:
    token = env.tokens(people.dispatcher)["refreshToken"]
    env.clock.advance(env.settings.refresh_token_ttl_s + 1)
    assert env.refresh(token).status_code == 401


def test_unknown_refresh_token(env) -> None:
    assert error_code(env.refresh("x" * 43)) == "invalid_refresh_token"


def test_refresh_refused_for_a_disabled_user(env, people) -> None:
    token = env.tokens(people.dispatcher)["refreshToken"]
    env.db.execute("UPDATE users SET is_active = false WHERE email = %s", (people.dispatcher,))
    env.db.commit()
    assert env.refresh(token).status_code == 401


def test_logout(env, people) -> None:
    tokens = env.tokens(people.dispatcher)
    res = env.client.post("/v1/auth/logout", json={"refreshToken": tokens["refreshToken"]})
    assert res.status_code == 204
    assert env.refresh(tokens["refreshToken"]).status_code == 401
    again = env.client.post("/v1/auth/logout", json={"refreshToken": tokens["refreshToken"]})
    assert again.status_code == 204  # idempotent
    unknown = env.client.post("/v1/auth/logout", json={"refreshToken": "y" * 43})
    assert unknown.status_code == 204


def test_revoke_all_for_user(env, people, migrated_db) -> None:
    a = env.tokens(people.dispatcher)["refreshToken"]
    b = env.tokens(people.dispatcher)["refreshToken"]
    other = env.tokens(people.admin)["refreshToken"]
    user_id = env.db.execute(
        "SELECT id FROM users WHERE email = %s", (people.dispatcher,)
    ).fetchone()[0]

    async def revoke() -> int:
        # As #10 will: an admin's org-scoped session, as the app role (RLS applies).
        resources = create_resources(env.settings)
        try:
            async with resources.sessions() as session, session.begin():
                await set_org(session, people.org_id)
                return await repo.revoke_all_for_user(session, user_id, datetime.now(UTC))
        finally:
            await resources.aclose()

    assert asyncio.run(revoke()) == 2
    assert env.refresh(a).status_code == 401
    assert env.refresh(b).status_code == 401
    assert env.refresh(other).status_code == 200


# ------------------------------------------------------------------ phone + OTP


def test_otp_login(env, people) -> None:
    res = env.client.post("/v1/auth/otp/request", json={"phone": people.driver_phone[3:]})
    assert res.status_code == 202
    assert res.json() == {"expiresInS": 300, "retryAfterS": 30}
    code = env.sms.last_code(people.driver_phone)
    assert code and len(code) == 6 and code.isdigit()

    verify = {"phone": people.driver_phone, "code": code}
    ok = env.client.post("/v1/auth/otp/verify", json=verify)
    assert ok.status_code == 200 and ok.json()["user"]["role"] == "driver"
    again = env.client.post("/v1/auth/otp/verify", json=verify)  # single use
    assert again.status_code == 401 and error_code(again) == "invalid_code"


def test_unknown_phone_gets_the_same_answer_and_no_sms(env, people) -> None:
    known = env.client.post("/v1/auth/otp/request", json={"phone": people.driver_phone})
    unknown = env.client.post("/v1/auth/otp/request", json={"phone": random_phone()})
    assert (unknown.status_code, unknown.json()) == (known.status_code, known.json())
    assert [p for p, _ in env.sms.sent] == [people.driver_phone]


def test_non_drivers_and_disabled_drivers_get_no_code(env, people) -> None:
    phone = random_phone()
    env.db.execute("UPDATE users SET phone = %s WHERE email = %s", (phone, people.dispatcher))
    env.db.execute("UPDATE users SET is_active = false WHERE id = %s", (people.driver_user_id,))
    env.db.commit()
    for p in (phone, people.driver_phone):
        assert env.client.post("/v1/auth/otp/request", json={"phone": p}).status_code == 202
    assert env.sms.sent == []


def test_too_many_wrong_codes_burn_the_code(make_env) -> None:
    env = make_env(otp_max_attempts=3)
    people = seed(env.db)
    env.client.post("/v1/auth/otp/request", json={"phone": people.driver_phone})
    code = env.sms.last_code(people.driver_phone)
    wrong = f"{(int(code) + 1) % 10**6:06d}"
    for _ in range(3):
        bad = env.client.post(
            "/v1/auth/otp/verify", json={"phone": people.driver_phone, "code": wrong}
        )
        assert bad.status_code == 401
    late = env.client.post("/v1/auth/otp/verify", json={"phone": people.driver_phone, "code": code})
    assert late.status_code == 401


def test_otp_expires(make_env) -> None:
    env = make_env(otp_ttl_s=1)
    people = seed(env.db)
    env.client.post("/v1/auth/otp/request", json={"phone": people.driver_phone})
    code = env.sms.last_code(people.driver_phone)
    time.sleep(1.3)  # Redis TTL is real time
    res = env.client.post("/v1/auth/otp/verify", json={"phone": people.driver_phone, "code": code})
    assert res.status_code == 401


def test_otp_cooldown_and_hourly_limit_per_phone(make_env) -> None:
    env = make_env(otp_cooldown_s=30, otp_per_phone_per_hour=5)
    people = seed(env.db)
    req = {"phone": people.driver_phone}
    assert env.client.post("/v1/auth/otp/request", json=req).status_code == 202
    blocked = env.client.post("/v1/auth/otp/request", json=req)
    assert blocked.status_code == 429 and 0 < int(blocked.headers["retry-after"]) <= 30

    env2 = make_env(otp_cooldown_s=0, otp_per_phone_per_hour=2)
    people2 = seed(env2.db)
    req2 = {"phone": people2.driver_phone}
    codes = [env2.client.post("/v1/auth/otp/request", json=req2).status_code for _ in range(3)]
    assert codes == [202, 202, 429]
    assert len(env2.sms.sent) == 2


def test_otp_requests_per_ip_are_generous_and_configurable(make_env) -> None:
    """Many phones share one IP behind carrier-grade NAT: the per-IP cap is separate from,
    and much higher than, the per-phone one."""
    assert load_settings().otp_requests_per_ip_per_hour == 100
    env = make_env(otp_requests_per_ip_per_hour=3)
    phones = [random_phone() for _ in range(4)]
    codes = [env.client.post("/v1/auth/otp/request", json={"phone": p}).status_code for p in phones]
    assert codes == [202, 202, 202, 429]


def test_otp_verifies_per_ip_are_limited(make_env) -> None:
    env = make_env(otp_verifies_per_ip_per_hour=2)
    body = {"phone": random_phone(), "code": "000000"}
    codes = [env.client.post("/v1/auth/otp/verify", json=body).status_code for _ in range(3)]
    assert codes == [401, 401, 429]


def test_otp_code_is_not_stored_in_plain_text(env, people, live_settings) -> None:
    env.client.post("/v1/auth/otp/request", json={"phone": people.driver_phone})
    code = env.sms.last_code(people.driver_phone)
    r = redis.Redis.from_url(str(live_settings.redis_url))
    key = f"{env.settings.redis_key_prefix}otp:{people.driver_phone}"
    stored = r.hgetall(key)
    r.close()
    assert stored and code.encode() not in b"".join(stored.values())


@pytest.mark.parametrize("phone", ["12345", "not-a-phone", "+91 12345 67890"])
def test_invalid_phone_is_a_validation_error(env, phone) -> None:
    res = env.client.post("/v1/auth/otp/request", json={"phone": phone})
    assert res.status_code == 422 and error_code(res) == "validation_error"


def test_code_must_be_six_digits(env) -> None:
    res = env.client.post("/v1/auth/otp/verify", json={"phone": random_phone(), "code": "12ab"})
    assert res.status_code == 422
