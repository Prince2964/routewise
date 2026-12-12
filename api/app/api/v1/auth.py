"""/v1/auth: email + password login, phone + OTP login, refresh, logout."""

from __future__ import annotations

import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import repository as repo
from app.auth.deps import Now
from app.auth.otp import OtpStore, new_code
from app.auth.passwords import hash_password, needs_rehash, verify_password
from app.auth.ratelimit import Limit, RateLimiter
from app.auth.sms import SmsSender
from app.auth.tokens import create_access_token
from app.config import Settings
from app.db.models import User
from app.deps import DbSession, RedisClient, set_org
from app.driver import visitor
from app.errors import AppError, error_response
from app.log import get_logger
from app.phone import mask_phone
from app.plans.edits import org_tz
from app.schemas import (
    AuthResponse,
    DemoDriverAvailability,
    LoginRequest,
    OtpRequest,
    OtpRequestResponse,
    OtpVerifyRequest,
    RefreshRequest,
    UserOut,
)

router = APIRouter(prefix="/auth", tags=["auth"])
log = get_logger("app.auth")

HOUR = 3600


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_sms(request: Request) -> SmsSender:
    return request.app.state.sms_sender


def get_demo_sms(request: Request) -> SmsSender:
    return request.app.state.demo_sms_sender


AppSettings = Annotated[Settings, Depends(get_settings_dep)]
Sms = Annotated[SmsSender, Depends(get_sms)]
DemoSms = Annotated[SmsSender, Depends(get_demo_sms)]


def client_ip(request: Request) -> str:
    # The visitor, also behind Caddy and the console (#118): uvicorn's proxy headers (on by
    # default) take X-Forwarded-For from the addresses in FORWARDED_ALLOW_IPS only.
    return request.client.host if request.client else "unknown"


def too_many(limit: Limit) -> AppError:
    return AppError(
        "too many attempts; try again later",
        code="too_many_requests",
        status_code=429,
        headers={"Retry-After": str(limit.retry_after_s)},
    )


async def enforce(limit: Limit) -> None:
    if not limit.allowed:
        raise too_many(limit)


async def issue_tokens(
    session: DbSession, settings: Settings, user: User, request: Request, now: Now
) -> AuthResponse:
    """A new login: a new refresh-token family plus an access token."""
    refresh = await repo.issue_refresh_token(
        session,
        user=user,
        now=now,
        ttl_s=settings.refresh_token_ttl_s,
        user_agent=request.headers.get("user-agent"),
    )
    return auth_response(settings, user, refresh, now)


def auth_response(settings: Settings, user: User, refresh: str, now: Now) -> AuthResponse:
    access = create_access_token(
        settings, user_id=user.id, org_id=user.org_id, role=user.role, now=now
    )
    return AuthResponse(
        access_token=access,
        refresh_token=refresh,
        expires_in=settings.access_token_ttl_s,
        user=UserOut.model_validate(user, from_attributes=True),
    )


# --------------------------------------------------------------------------- email + password


@router.post("/login", response_model=AuthResponse, summary="Log in with email and password")
async def login(
    body: LoginRequest,
    request: Request,
    session: DbSession,
    redis: RedisClient,
    settings: AppSettings,
    now: Now,
) -> AuthResponse:
    limiter = RateLimiter(redis, settings.redis_key_prefix)
    window = settings.login_window_s
    await enforce(
        await limiter.hit(f"login:ip:{client_ip(request)}", settings.login_attempts_per_ip, window)
    )
    failures_key = f"login:fail:{body.email}"
    await enforce(await limiter.check(failures_key, settings.login_failures_per_email))

    user = await repo.user_by_email(session, body.email)
    # Unknown user and no password both check a dummy hash: same answer, same time.
    if not verify_password(user.password_hash if user else None, body.password):
        await limiter.hit(failures_key, settings.login_failures_per_email, window)
        raise AppError("wrong email or password", code="invalid_credentials", status_code=401)
    assert user is not None
    if not user.is_active:
        raise AppError("this account is disabled", code="account_disabled", status_code=403)

    await limiter.clear(failures_key)
    new_hash = hash_password(body.password) if needs_rehash(user.password_hash) else None
    await repo.mark_login(session, user, now, new_hash)
    return await issue_tokens(session, settings, user, request, now)


# --------------------------------------------------------------------------- phone + OTP


async def is_demo_login(session: AsyncSession, settings: Settings, user: User, phone: str) -> bool:
    """True when `phone` is the configured demo login phone and its driver is in a demo org.
    The demo phone of a real org's driver gets the normal SMS code (and a warning)."""
    if not settings.demo_login_enabled or phone != settings.demo_login_phone:
        return False
    if await repo.org_is_demo(session, user.org_id):
        return True
    log.warning("demo login phone is not in a demo org; sending a normal code",
                phone=mask_phone(phone))  # fmt: skip
    return False


async def demo_login_user(
    session: AsyncSession, settings: Settings, phone: str, code: str
) -> User | None:
    """The demo org's driver, when this is the demo phone with the demo code; None otherwise."""
    if settings.demo_login_code is None or phone != settings.demo_login_phone:
        return None
    if not hmac.compare_digest(code, settings.demo_login_code.get_secret_value()):
        return None
    user = await repo.active_driver_by_phone(session, phone)
    if user is None or not await is_demo_login(session, settings, user, phone):
        return None
    return user


@router.post(
    "/otp/request",
    response_model=OtpRequestResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Send a login code to a driver's phone",
)
async def otp_request(
    body: OtpRequest,
    request: Request,
    session: DbSession,
    redis: RedisClient,
    settings: AppSettings,
    sms: Sms,
    demo_sms: DemoSms,
) -> OtpRequestResponse:
    limiter = RateLimiter(redis, settings.redis_key_prefix)
    ip = client_ip(request)
    await enforce(
        await limiter.hit(f"otp:req:ip:{ip}", settings.otp_requests_per_ip_per_hour, HOUR)
    )
    await enforce(await limiter.cooldown(f"otp:req:phone:{body.phone}", settings.otp_cooldown_s))
    await enforce(
        await limiter.hit(f"otp:req:phone:{body.phone}", settings.otp_per_phone_per_hour, HOUR)
    )

    # Only active drivers get a code; everyone gets the same response, so this can't be used
    # to find drivers' numbers or to send SMS to arbitrary phones.
    user = await repo.active_driver_by_phone(session, body.phone)
    if user is not None and await is_demo_login(session, settings, user, body.phone):
        log.info("demo login code requested; no SMS sent", phone=mask_phone(body.phone))
    elif user is not None:
        code = new_code()
        await OtpStore(redis, settings).save(body.phone, code)
        # A demo org's numbers are invented: never a real SMS, even when MSG91 is set up.
        sender = demo_sms if await repo.org_is_demo(session, user.org_id) else sms
        await sender.send_otp(body.phone, code, settings.otp_ttl_s)
    else:
        log.info("otp requested for unknown phone", phone=mask_phone(body.phone))
    return OtpRequestResponse(
        expires_in_s=settings.otp_ttl_s, retry_after_s=settings.otp_cooldown_s
    )


@router.post("/otp/verify", response_model=AuthResponse, summary="Log in with a phone code")
async def otp_verify(
    body: OtpVerifyRequest,
    request: Request,
    session: DbSession,
    redis: RedisClient,
    settings: AppSettings,
    now: Now,
) -> AuthResponse:
    limiter = RateLimiter(redis, settings.redis_key_prefix)
    await enforce(
        await limiter.hit(
            f"otp:verify:ip:{client_ip(request)}", settings.otp_verifies_per_ip_per_hour, HOUR
        )
    )
    user = await demo_login_user(session, settings, body.phone, body.code)
    if user is None:
        ok = await OtpStore(redis, settings).verify(body.phone, body.code)
        user = await repo.active_driver_by_phone(session, body.phone) if ok else None
    else:
        log.info("demo login", phone=mask_phone(body.phone), org_id=str(user.org_id))
    if user is None:
        raise AppError("wrong or expired code", code="invalid_code", status_code=401)
    await repo.mark_login(session, user, now)
    return await issue_tokens(session, settings, user, request, now)


# --------------------------------------------------------------------------- visitor (#146)


@router.get(
    "/demo-driver",
    response_model=DemoDriverAvailability,
    summary="Whether 'Try the driver app' is offered here (the public demo only)",
)
async def demo_driver_available(
    session: DbSession, settings: AppSettings
) -> DemoDriverAvailability:
    ok = settings.driver_demo_enabled and await visitor.demo_org(session) is not None
    return DemoDriverAvailability(available=ok)


@router.post(
    "/demo-driver",
    response_model=AuthResponse,
    summary="Start a visitor's demo route and sign in as its driver (the public demo only)",
)
async def demo_driver_start(
    request: Request,
    session: DbSession,
    redis: RedisClient,
    settings: AppSettings,
    now: Now,
) -> AuthResponse:
    if not settings.driver_demo_enabled:
        raise visitor.NOT_AVAILABLE
    org_id = await visitor.demo_org(session)
    if org_id is None:
        raise visitor.NOT_AVAILABLE
    await set_org(session, org_id)
    day = now.astimezone(await org_tz(session, org_id)).date()
    limiter = RateLimiter(redis, settings.redis_key_prefix)
    await enforce(
        await limiter.hit(
            f"driver-demo:ip:{client_ip(request)}", settings.driver_demo_per_ip_per_hour, HOUR
        )
    )
    await enforce(
        await limiter.hit(f"driver-demo:day:{day}", settings.driver_demo_per_day, 24 * HOUR)
    )
    slot = visitor.new_session_id()
    if not await visitor.take_slot(redis, settings, slot, now):
        raise AppError(
            "everyone's trying the driver app right now; try again in a few minutes",
            code="demo_busy",
            status_code=429,
            headers={"Retry-After": "300"},
        )
    try:
        local = now.astimezone(await org_tz(session, org_id))
        started = await visitor.start_session(
            session,
            settings,
            org_id=org_id,
            number=await visitor.next_number(redis, settings),
            day=day,
            now_s=local.hour * 3600 + local.minute * 60 + local.second,
            now=now,
        )
    except Exception:
        await visitor.release_slot(redis, settings, slot)
        raise
    await repo.mark_login(session, started.user, now)
    return await issue_tokens(session, settings, started.user, request, now)


# --------------------------------------------------------------------------- refresh, logout


@router.post("/refresh", response_model=AuthResponse, summary="Exchange a refresh token")
async def refresh(
    body: RefreshRequest,
    request: Request,
    session: DbSession,
    settings: AppSettings,
    now: Now,
) -> AuthResponse | JSONResponse:
    rotation = await repo.rotate_refresh_token(
        session,
        body.refresh_token,
        now=now,
        ttl_s=settings.refresh_token_ttl_s,
        grace_s=settings.refresh_reuse_grace_s,
        user_agent=request.headers.get("user-agent"),
    )
    result = rotation.result
    if result is repo.RotateResult.INVALID:
        raise AppError("invalid refresh token", code="invalid_refresh_token", status_code=401)
    if result is repo.RotateResult.REUSED:
        assert rotation.user is not None
        log.warning("refresh token reused; family revoked", user_id=str(rotation.user.id))
        # Return (not raise) so the transaction commits the revocation.
        return error_response(
            request, 401, "invalid_refresh_token", "invalid refresh token; sign in again"
        )
    if result is repo.RotateResult.GRACE:
        log.info("refresh token retried within grace window", user_id=str(rotation.user.id))
    assert rotation.user is not None and rotation.refresh_token is not None
    return auth_response(settings, rotation.user, rotation.refresh_token, now)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke this login's refresh tokens",
)
async def logout(body: RefreshRequest, session: DbSession, now: Now) -> Response:
    # Idempotent: an unknown or already-revoked token still gets 204.
    await repo.revoke_by_token(session, body.refresh_token, now)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
