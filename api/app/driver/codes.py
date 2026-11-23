"""The customer's delivery code (#16 PR 8).

When a route starts, every stop whose order has a customer phone gets a 4-digit code, texted to
the customer by `send_route_codes` (a background job, enqueued once the start is committed).
The driver asks the customer for it on delivery.

- **Never stored, never shown to the driver.** `delivery_codes` keeps an HMAC of the code
  (keyed with the JWT secret, bound to the org and the stop). The code itself exists only in
  the job's memory and in the SMS; only the console sender (dev, demo orgs) logs it. No
  driver response, error or other log line has it.
- **Online check** (`check_code`): a match doesn't use it up; 3 wrong tries lock it.
- **Resend** (`resend_code`): a new code replaces the old one and resets the tries. At most
  `MAX_SENDS` texts per stop (the first included), `RESEND_COOLDOWN_S` apart.
- **On delivery** (`code_status_on_delivery`): a delivery is never refused over its code (it
  may come from an offline phone hours later). `verified` when it matches and isn't locked;
  `unverified` when a code was sent but this one is wrong, missing or locked; `not_sent` when no
  code reached the customer. Once the stop has an outcome its row is deleted (`forget`).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import datetime
from typing import Literal

from sqlalchemy import and_, delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.sms import SmsSender
from app.config import Settings
from app.db.models import DeliveryCode, Order, Org, Route, RouteStop
from app.deps import set_org
from app.errors import AppError
from app.log import get_logger
from app.schemas import CodeCheck, CodeSent

log = get_logger("app.driver.codes")

CODE_LENGTH = 4
MAX_ATTEMPTS = 3
MAX_SENDS = 3
RESEND_COOLDOWN_S = 60
DONE_STOP_STATUSES = ("delivered", "failed", "skipped")

CodeStatus = Literal["verified", "unverified", "not_sent"]


def new_code() -> str:
    return f"{secrets.randbelow(10**CODE_LENGTH):0{CODE_LENGTH}d}"


def digest(settings: Settings, org_id: uuid.UUID, stop_id: uuid.UUID, code: str) -> bytes:
    key = settings.jwt_secret.get_secret_value().encode()
    return hmac.new(key, f"delivery:{org_id}:{stop_id}:{code}".encode(), hashlib.sha256).digest()


def _matches(settings: Settings, row: DeliveryCode, code: str) -> bool:
    return hmac.compare_digest(row.code_hash, digest(settings, row.org_id, row.route_stop_id, code))


async def _org(s: AsyncSession, org_id: uuid.UUID) -> tuple[str, bool]:
    name, is_demo = (await s.execute(select(Org.name, Org.is_demo).where(Org.id == org_id))).one()
    return name, bool(is_demo)


# --------------------------------------------------------------------------- the job


async def send_route_codes(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    org_id: uuid.UUID,
    route_id: uuid.UUID,
    *,
    sms: SmsSender,
    demo_sms: SmsSender,
    now: datetime,
) -> int:
    """Make and text a code for each open stop of the route that has a customer phone and no
    code yet (so running twice sends nothing twice). Returns how many were sent. A text that
    fails leaves its code unsent (`sent_at` NULL): the driver can resend it."""
    to_send: list[tuple[uuid.UUID, str, str, str]] = []
    async with sessions() as s, s.begin():
        await set_org(s, org_id)
        org_name, is_demo = await _org(s, org_id)
        rows = await s.execute(
            select(RouteStop.id, Order.customer_phone, Order.external_ref)
            .join(Order, and_(Order.org_id == RouteStop.org_id, Order.id == RouteStop.order_id))
            .outerjoin(
                DeliveryCode,
                and_(
                    DeliveryCode.org_id == RouteStop.org_id,
                    DeliveryCode.route_stop_id == RouteStop.id,
                ),
            )
            .where(
                RouteStop.org_id == org_id,
                RouteStop.route_id == route_id,
                RouteStop.status.not_in(DONE_STOP_STATUSES),
                Order.customer_phone.is_not(None),
                DeliveryCode.id.is_(None),
            )
            .order_by(RouteStop.sequence)
        )
        for stop_id, phone, ref in rows.all():
            code = new_code()
            made = await s.scalar(
                pg_insert(DeliveryCode)
                .values(
                    org_id=org_id,
                    route_stop_id=stop_id,
                    code_hash=digest(settings, org_id, stop_id, code),
                    sends=0,
                )
                .on_conflict_do_nothing(constraint="uq_delivery_codes_org_id_route_stop_id")
                .returning(DeliveryCode.id)
            )
            if made is not None:  # another run got there first: it texts that one
                to_send.append((stop_id, phone, ref, code))

    # Demo orgs (invented numbers) never reach a real SMS gateway.
    sender = demo_sms if is_demo else sms
    sent: list[uuid.UUID] = []
    for stop_id, phone, ref, code in to_send:
        try:
            await sender.send_delivery_code(phone, code, org_name=org_name, order_ref=ref)
            sent.append(stop_id)
        except Exception as exc:  # noqa: BLE001 - one failed text mustn't stop the others
            log.warning("delivery code not sent", stop_id=str(stop_id), error=type(exc).__name__)
    if sent:
        async with sessions() as s, s.begin():
            await set_org(s, org_id)
            await s.execute(
                update(DeliveryCode)
                .where(DeliveryCode.org_id == org_id, DeliveryCode.route_stop_id.in_(sent))
                .values(sent_at=now, sends=DeliveryCode.sends + 1, updated_at=now)
            )
    log.info(
        "delivery codes sent", route_id=str(route_id), sent=len(sent),
        failed=len(to_send) - len(sent),
    )  # fmt: skip
    return len(sent)


# --------------------------------------------------------------------------- the driver


async def _my_open_stop(
    s: AsyncSession, org_id: uuid.UUID, driver_id: uuid.UUID, stop_id: uuid.UUID
) -> tuple[RouteStop, Route]:
    """The driver's stop (locked: one check or resend at a time), still to be done."""
    found = (
        await s.execute(
            select(RouteStop, Route)
            .join(Route, and_(Route.org_id == RouteStop.org_id, Route.id == RouteStop.route_id))
            .where(RouteStop.org_id == org_id, RouteStop.id == stop_id)
            .with_for_update(of=RouteStop)
        )
    ).first()
    if found is None or found[1].driver_id != driver_id:
        raise AppError("stop not found", code="not_found", status_code=404)
    stop, route = found
    if stop.status in DONE_STOP_STATUSES:
        raise AppError(
            f"this stop was already recorded as {stop.status}",
            code="stop_already_completed", status_code=409,
        )  # fmt: skip
    return stop, route


async def _row(s: AsyncSession, org_id: uuid.UUID, stop_id: uuid.UUID) -> DeliveryCode | None:
    return await s.scalar(
        select(DeliveryCode)
        .where(DeliveryCode.org_id == org_id, DeliveryCode.route_stop_id == stop_id)
        .with_for_update()
    )


async def check_code(
    s: AsyncSession,
    settings: Settings,
    *,
    org_id: uuid.UUID,
    driver_id: uuid.UUID,
    stop_id: uuid.UUID,
    code: str,
) -> CodeCheck:
    """Does the code the customer gave match? A wrong one counts (and is committed)."""
    await _my_open_stop(s, org_id, driver_id, stop_id)
    row = await _row(s, org_id, stop_id)
    if row is None or row.sent_at is None:
        return CodeCheck(result="not_sent", attempts_left=0)
    if row.attempts >= MAX_ATTEMPTS:
        return CodeCheck(result="locked", attempts_left=0)
    if _matches(settings, row, code):
        return CodeCheck(result="matched", attempts_left=MAX_ATTEMPTS - row.attempts)
    row.attempts += 1
    left = MAX_ATTEMPTS - row.attempts
    log.info("delivery code didn't match", stop_id=str(stop_id), attempts_left=left)
    return CodeCheck(result="wrong" if left else "locked", attempts_left=left)


async def resend_code(
    s: AsyncSession,
    settings: Settings,
    *,
    sms: SmsSender,
    demo_sms: SmsSender,
    org_id: uuid.UUID,
    driver_id: uuid.UUID,
    stop_id: uuid.UUID,
    now: datetime,
) -> CodeSent:
    """Text the customer a new code (replacing the old one, with fresh tries)."""
    stop, route = await _my_open_stop(s, org_id, driver_id, stop_id)
    if route.status != "in_progress":
        raise AppError(
            "start the route before sending codes", code="route_not_started", status_code=409
        )
    phone, ref = (
        await s.execute(
            select(Order.customer_phone, Order.external_ref).where(
                Order.org_id == org_id, Order.id == stop.order_id
            )
        )
    ).one()
    if phone is None:
        raise AppError(
            "this order has no customer phone", code="no_customer_phone", status_code=409
        )
    row = await _row(s, org_id, stop_id)
    if row is not None and row.sends >= MAX_SENDS:
        raise AppError(
            "the code was already sent too many times", code="too_many_codes", status_code=429
        )
    if row is not None and row.sent_at is not None:
        wait = RESEND_COOLDOWN_S - int((now - row.sent_at).total_seconds())
        if wait > 0:
            raise AppError(
                "the code was sent a moment ago; wait before sending it again",
                code="code_sent_recently", status_code=429, headers={"Retry-After": str(wait)},
                details=[{"loc": ["path", "stopId"], "message": f"wait {wait} s",
                          "type": "code_sent_recently", "retryAfterS": wait}],
            )  # fmt: skip
    org_name, is_demo = await _org(s, org_id)
    code = new_code()
    if row is None:
        row = DeliveryCode(org_id=org_id, route_stop_id=stop_id, sends=0, attempts=0)
        s.add(row)
    row.code_hash = digest(settings, org_id, stop_id, code)
    row.attempts, row.sends, row.sent_at, row.updated_at = 0, row.sends + 1, now, now
    await s.flush()
    try:
        # Sent before the commit: if sending fails, nothing changes and the driver can retry.
        await (demo_sms if is_demo else sms).send_delivery_code(
            phone, code, org_name=org_name, order_ref=ref
        )
    except Exception as exc:
        log.warning("delivery code not sent", stop_id=str(stop_id), error=type(exc).__name__)
        raise AppError(
            "couldn't send the code right now; try again", code="sms_unavailable",
            status_code=503,
        ) from exc  # fmt: skip
    log.info("delivery code sent again", stop_id=str(stop_id), sends=row.sends)
    return CodeSent(sent_at=now, sends_left=MAX_SENDS - row.sends)


# --------------------------------------------------------------------------- the outcome


async def code_status_on_delivery(
    s: AsyncSession, settings: Settings, org_id: uuid.UUID, stop_id: uuid.UUID, code: str | None
) -> CodeStatus:
    row = await _row(s, org_id, stop_id)
    if row is None or row.sent_at is None:
        return "not_sent"
    if code is None or row.attempts >= MAX_ATTEMPTS or not _matches(settings, row, code):
        return "unverified"
    return "verified"


async def forget(s: AsyncSession, org_id: uuid.UUID, stop_id: uuid.UUID) -> None:
    """The stop has its outcome: its code is no longer needed."""
    await s.execute(
        delete(DeliveryCode).where(
            DeliveryCode.org_id == org_id, DeliveryCode.route_stop_id == stop_id
        )
    )
