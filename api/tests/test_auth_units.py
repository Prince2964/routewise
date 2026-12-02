"""Auth building blocks without a database: passwords, tokens, phones, SMS senders."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.auth import passwords
from app.auth.sms import ConsoleSmsSender, FakeSmsSender, create_sms_sender
from app.auth.tokens import (
    ALGORITHM,
    AUDIENCE,
    TokenExpired,
    TokenInvalid,
    create_access_token,
    decode_access_token,
    hash_refresh_token,
    new_refresh_token,
)
from app.config import load_settings
from app.phone import mask_phone, normalize_phone

SETTINGS = load_settings(app_env="test", jwt_secret="unit-test-secret-" + "x" * 32)
USER, ORG = uuid.uuid4(), uuid.uuid4()


def token(now: datetime | None = None, role: str = "dispatcher", settings=SETTINGS) -> str:
    return create_access_token(
        settings, user_id=USER, org_id=ORG, role=role, now=now or datetime.now(UTC)
    )


# ------------------------------------------------------------------ passwords


def test_password_hash_and_verify() -> None:
    h = passwords.hash_password("correct-horse-battery")
    assert h.startswith("$argon2id$")
    assert passwords.verify_password(h, "correct-horse-battery")
    assert not passwords.verify_password(h, "wrong-password")
    assert not passwords.needs_rehash(h)


def test_short_passwords_are_refused() -> None:
    with pytest.raises(ValueError, match="at least"):
        passwords.hash_password("short")


def test_no_hash_still_spends_the_time(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(passwords, "verify_dummy", lambda pw: calls.append(pw))
    assert passwords.verify_password(None, "anything") is False
    assert calls == ["anything"]


def test_garbage_hash_is_a_mismatch_not_a_crash() -> None:
    assert passwords.verify_password("not-a-hash", "x") is False


# ------------------------------------------------------------------ access tokens


def test_access_token_round_trip() -> None:
    claims = decode_access_token(SETTINGS, token(role="org_admin"))
    assert (claims.user_id, claims.org_id, claims.role) == (USER, ORG, "org_admin")


def test_access_token_expires_after_the_ttl() -> None:
    old = datetime.now(UTC) - timedelta(seconds=SETTINGS.access_token_ttl_s + 60)
    with pytest.raises(TokenExpired):
        decode_access_token(SETTINGS, token(now=old))


def test_tampered_token_is_rejected() -> None:
    head, body, sig = token().split(".")
    forged = jwt.encode(
        {**jwt.decode(token(), options={"verify_signature": False}), "role": "org_admin"},
        "attacker-secret-" + "y" * 32,
        algorithm=ALGORITHM,
    )
    with pytest.raises(TokenInvalid):
        decode_access_token(SETTINGS, forged)
    with pytest.raises(TokenInvalid):
        decode_access_token(SETTINGS, f"{head}.{body}.{sig[::-1]}")


@pytest.mark.parametrize(
    "change",
    [{"aud": "someone-else"}, {"iss": "someone-else"}, {"role": "superuser"}, {"sub": "nope"}],
)
def test_wrong_claims_are_rejected(change) -> None:
    payload = {**jwt.decode(token(), options={"verify_signature": False}), **change}
    forged = jwt.encode(payload, SETTINGS.jwt_secret.get_secret_value(), algorithm=ALGORITHM)
    with pytest.raises(TokenInvalid):
        decode_access_token(SETTINGS, forged)


def test_alg_none_is_rejected() -> None:
    payload = jwt.decode(token(), options={"verify_signature": False})
    unsigned = jwt.encode(payload, None, algorithm="none")
    with pytest.raises(TokenInvalid):
        decode_access_token(SETTINGS, unsigned)


def test_token_carries_audience_and_unique_id() -> None:
    a = jwt.decode(token(), options={"verify_signature": False})
    b = jwt.decode(token(), options={"verify_signature": False})
    assert a["aud"] == AUDIENCE
    assert a["jti"] != b["jti"]


def test_refresh_tokens_are_random_and_hashed() -> None:
    a, b = new_refresh_token(), new_refresh_token()
    assert a != b and len(a) >= 40
    assert len(hash_refresh_token(a)) == 32
    assert hash_refresh_token(a) == hash_refresh_token(a)


# ------------------------------------------------------------------ phones


@pytest.mark.parametrize(
    "raw",
    [
        "9000000001",
        "09000000001",
        "919000000001",
        "+919000000001",
        "+91 90000 00001",
        "+91-90000-00001",
        "(+91) 90000.00001",
        "00919000000001",
    ],
)
def test_indian_numbers_normalize(raw) -> None:
    assert normalize_phone(raw) == "+919000000001"


def test_other_countries_pass_through_as_e164() -> None:
    assert normalize_phone("+44 20 7946 0958") == "+442079460958"


@pytest.mark.parametrize("raw", ["", "12345", "5876543210", "+91 12345 67890", "phone", "+0123"])
def test_bad_numbers_are_rejected(raw) -> None:
    with pytest.raises(ValueError):
        normalize_phone(raw)


def test_mask_phone() -> None:
    assert mask_phone("+919000000001") == "+91******0001"


# ------------------------------------------------------------------ SMS


def test_fake_sender_records() -> None:
    sms = FakeSmsSender()
    asyncio.run(sms.send_otp("+919000000001", "123456", 300))
    assert sms.last_code("+919000000001") == "123456"
    assert sms.last_code("+910000000000") is None


def test_console_sender_logs_the_code(capsys) -> None:
    from app.log import configure_logging

    configure_logging("INFO", "json")
    asyncio.run(ConsoleSmsSender().send_otp("+919000000001", "654321", 300))
    out = capsys.readouterr().out
    assert '"code": "654321"' in out and "+91******0001" in out
    assert "+919000000001" not in out


def test_console_sender_logs_a_delivery_code_with_a_masked_phone(capsys) -> None:
    from app.log import configure_logging

    configure_logging("INFO", "json")
    sender = ConsoleSmsSender()
    asyncio.run(sender.send_delivery_code("+919000000001", "0420", org_name="Acme", order_ref="A1"))
    out = capsys.readouterr().out
    assert '"code": "0420"' in out and "+91******0001" in out and '"order_ref": "A1"' in out
    assert "+919000000001" not in out


def test_create_sms_sender() -> None:
    assert isinstance(create_sms_sender(SETTINGS), ConsoleSmsSender)
