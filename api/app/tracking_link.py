"""The customer's tracking link (#18).

When a route starts, every stop whose order has a customer phone gets a link,
`{PUBLIC_WEB_URL}/t/{token}`, texted to the customer ("on its way"). When the stop before
theirs is done, they get a second text ("you're next") with the same link. Texts go through
`SmsSender.send_tracking_link`; until the DLT/WhatsApp templates are approved that is the
console sender (it only logs). Demo orgs always use the console sender.

- **Token:** 128 bits, derived from the org, the stop and a server key (HMAC with the JWT
  secret), so it can be texted twice without being stored. The database keeps only its
  SHA-256 (`tracking_links.token_hash`), and the public page finds the link through
  `tracking_link_find()` (SECURITY DEFINER: no org is known before the link is found).
- **Expiry:** 24 hours after the link is made (when the route starts), and never past the end
  of the day after the plan's day (org time zone). Once the stop has an outcome (delivered,
  failed, or not attempted when the route ended) the link stops working an hour later, so the
  customer can still see "Delivered at ..." but not much more. 410 after that.
- **What the page shows** (`view`): the company, the order number, the status (scheduled, on
  the way, next, delivered, failed, not delivered), how many stops come before this one, the
  ETA, the time window, the customer's own pin, and the van's position only while this stop is
  next. Nothing about other customers: never their names, addresses or pins, and the van is
  hidden while it is still on its way to them.
- **ETA** (`eta_s`): the planned arrival shifted by how late (or early) the route is running:
  the last finished stop's actual vs planned departure, or the route's actual vs planned start.
  Never before the window opens (the van waits) and never in the past.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from geoalchemy2 import Geometry
from sqlalchemy import and_, cast, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.sms import SmsSender, TrackingText
from app.config import Settings
from app.db.models import (
    Address,
    GpsPing,
    Order,
    Org,
    Plan,
    Pod,
    Route,
    RouteStop,
    TrackingLink,
)
from app.deps import set_org
from app.log import get_logger

log = get_logger("app.tracking_link")

TOKEN_BYTES = 16
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{22}$")
OPEN_STOP_STATUSES = ("pending", "arrived")
# The van's last position is shown only if it is at most this old.
VAN_MAX_AGE = timedelta(minutes=10)
# A link works this long after it's made (route start) ...
LINK_TTL = timedelta(hours=24)
# ... and this long after its stop has an outcome.
AFTER_OUTCOME = timedelta(hours=1)

TrackStatus = Literal["scheduled", "on_the_way", "next", "delivered", "failed", "not_delivered"]


# --------------------------------------------------------------------------- tokens


def token_for(settings: Settings, org_id: uuid.UUID, stop_id: uuid.UUID) -> str:
    key = settings.jwt_secret.get_secret_value().encode()
    mac = hmac.new(key, f"tracking-link:{org_id}:{stop_id}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac[:TOKEN_BYTES]).rstrip(b"=").decode()


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def link_url(settings: Settings, token: str) -> str:
    return f"{settings.public_web_url.rstrip('/')}/t/{token}"


def midnight(day: date, tz: str) -> datetime:
    return datetime.combine(day, time(), tzinfo=ZoneInfo(tz))


def expires_at(plan_date: date, tz: str, made_at: datetime) -> datetime:
    """24 hours after the link is made, and never past the end of the day after the plan's
    day."""
    return min(made_at + LINK_TTL, midnight(plan_date + timedelta(days=2), tz))


def expiry(stored: datetime, outcome_at: datetime | None) -> datetime:
    """When a link stops working: its stored expiry, or an hour after its stop's outcome."""
    return stored if outcome_at is None else min(stored, outcome_at + AFTER_OUTCOME)


# --------------------------------------------------------------------------- sending


async def _org(s: AsyncSession, org_id: uuid.UUID) -> tuple[str, str, bool]:
    row = (
        await s.execute(select(Org.name, Org.timezone, Org.is_demo).where(Org.id == org_id))
    ).one()
    return row[0], row[1], bool(row[2])


async def _send(
    sender: SmsSender, settings: Settings, org_id: uuid.UUID, org_name: str,
    items: list[tuple[uuid.UUID, str, str]], kind: TrackingText,
) -> list[uuid.UUID]:  # fmt: skip
    sent = []
    for stop_id, phone, ref in items:
        url = link_url(settings, token_for(settings, org_id, stop_id))
        try:
            await sender.send_tracking_link(phone, url, org_name=org_name, order_ref=ref, kind=kind)
            sent.append(stop_id)
        except Exception as exc:  # noqa: BLE001 - one failed text mustn't stop the others
            log.warning("tracking link not sent", stop_id=str(stop_id), kind=kind,
                        error=type(exc).__name__)  # fmt: skip
    return sent


async def send_route_links(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    org_id: uuid.UUID,
    route_id: uuid.UUID,
    *,
    sms: SmsSender,
    demo_sms: SmsSender,
    now: datetime,
) -> int:
    """Make a link for each open stop of a started route that has a customer phone, and text
    the ones not texted yet ("on its way"). Running twice sends nothing twice."""
    async with sessions() as s, s.begin():
        await set_org(s, org_id)
        org_name, tz, is_demo = await _org(s, org_id)
        plan_date = await s.scalar(
            select(Plan.plan_date)
            .join(Route, and_(Route.org_id == Plan.org_id, Route.plan_id == Plan.id))
            .where(Route.org_id == org_id, Route.id == route_id)
        )
        if plan_date is None:
            return 0
        rows = (
            await s.execute(
                select(RouteStop.id, Order.customer_phone, Order.external_ref)
                .join(Order, and_(Order.org_id == RouteStop.org_id, Order.id == RouteStop.order_id))
                .where(
                    RouteStop.org_id == org_id,
                    RouteStop.route_id == route_id,
                    RouteStop.status.in_(OPEN_STOP_STATUSES),
                    Order.customer_phone.is_not(None),
                )
                .order_by(RouteStop.sequence)
            )
        ).all()
        if rows:
            await s.execute(
                pg_insert(TrackingLink)
                .values(
                    [
                        {
                            "org_id": org_id,
                            "route_stop_id": stop_id,
                            "token_hash": token_hash(token_for(settings, org_id, stop_id)),
                            "expires_at": expires_at(plan_date, tz, now),
                        }
                        for stop_id, _, _ in rows
                    ]
                )
                .on_conflict_do_nothing(constraint="uq_tracking_links_org_id_route_stop_id")
            )
        # Claim the unsent ones, so a second run at the same time can't text them again.
        claimed = set(
            (
                await s.scalars(
                    update(TrackingLink)
                    .where(
                        TrackingLink.org_id == org_id,
                        TrackingLink.route_stop_id.in_([r[0] for r in rows]),
                        TrackingLink.sent_at.is_(None),
                    )
                    .values(sent_at=now)
                    .returning(TrackingLink.route_stop_id)
                )
            ).all()
        )
    items = [(sid, phone, ref) for sid, phone, ref in rows if sid in claimed]
    sent = await _send(demo_sms if is_demo else sms, settings, org_id, org_name, items, "started")
    await _unclaim(sessions, org_id, [i[0] for i in items if i[0] not in sent], "sent_at")
    return len(sent)


async def route_links(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    org_id: uuid.UUID,
    route_id: uuid.UUID,
) -> list[tuple[str, str]]:
    """(order number, link) for each stop of a route that has a link, in route order. For the
    demo tools (`simulate-trip` prints them); customers only ever get their own by text."""
    async with sessions() as s, s.begin():
        await set_org(s, org_id)
        rows = await s.execute(
            select(RouteStop.id, Order.external_ref)
            .join(Order, and_(Order.org_id == RouteStop.org_id, Order.id == RouteStop.order_id))
            .join(
                TrackingLink,
                and_(
                    TrackingLink.org_id == RouteStop.org_id,
                    TrackingLink.route_stop_id == RouteStop.id,
                ),
            )
            .where(RouteStop.org_id == org_id, RouteStop.route_id == route_id)
            .order_by(RouteStop.sequence)
        )
        return [(ref, link_url(settings, token_for(settings, org_id, sid))) for sid, ref in rows]


async def notify_next(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    org_id: uuid.UUID,
    route_id: uuid.UUID,
    *,
    sms: SmsSender,
    demo_sms: SmsSender,
    now: datetime,
) -> bool:
    """Text "you're next" to the route's next open stop, once. True if a text went out."""
    async with sessions() as s, s.begin():
        await set_org(s, org_id)
        org_name, _, is_demo = await _org(s, org_id)
        status = await s.scalar(
            select(Route.status).where(Route.org_id == org_id, Route.id == route_id)
        )
        if status != "in_progress":
            return False
        nxt = (
            await s.execute(
                select(RouteStop.id, Order.customer_phone, Order.external_ref)
                .join(Order, and_(Order.org_id == RouteStop.org_id, Order.id == RouteStop.order_id))
                .where(
                    RouteStop.org_id == org_id,
                    RouteStop.route_id == route_id,
                    RouteStop.status.in_(OPEN_STOP_STATUSES),
                )
                .order_by(RouteStop.sequence)
                .limit(1)
            )
        ).first()
        if nxt is None or nxt[1] is None:
            return False
        claimed = await s.scalar(
            update(TrackingLink)
            .where(
                TrackingLink.org_id == org_id,
                TrackingLink.route_stop_id == nxt[0],
                TrackingLink.next_sent_at.is_(None),
            )
            .values(next_sent_at=now)
            .returning(TrackingLink.id)
        )
    if claimed is None:  # no link (no phone at start), or already told
        return False
    item = (nxt[0], nxt[1], nxt[2])
    sent = await _send(demo_sms if is_demo else sms, settings, org_id, org_name, [item], "next")
    if not sent:
        await _unclaim(sessions, org_id, [nxt[0]], "next_sent_at")
    return bool(sent)


async def _unclaim(
    sessions: async_sessionmaker[AsyncSession], org_id: uuid.UUID, stop_ids: list[uuid.UUID],
    column: Literal["sent_at", "next_sent_at"],
) -> None:  # fmt: skip
    """A text that failed: clear its mark so a later run can try again."""
    if not stop_ids:
        return
    async with sessions() as s, s.begin():
        await set_org(s, org_id)
        await s.execute(
            update(TrackingLink)
            .where(TrackingLink.org_id == org_id, TrackingLink.route_stop_id.in_(stop_ids))
            .values({column: None})
        )


# --------------------------------------------------------------------------- the page


def eta_s(
    *, planned_arrival_s: int | None, window_start_s: int | None, delay_s: int, now_s: int | None
) -> int | None:
    """When the van should arrive, in seconds since the plan day's midnight (see the module
    docstring). `now_s` is None when the plan's day hasn't come yet."""
    if planned_arrival_s is None:
        return None
    eta = planned_arrival_s + delay_s
    if window_start_s is not None:
        eta = max(eta, window_start_s)
    if now_s is not None:
        eta = max(eta, now_s)
    return eta


@dataclass
class Found:
    org_id: uuid.UUID
    route_stop_id: uuid.UUID
    expires_at: datetime


async def find(s: AsyncSession, token: str) -> Found | None:
    """The link for a token, from any org (before RLS is scoped)."""
    if not TOKEN_RE.match(token):
        return None
    row = (
        await s.execute(
            text("SELECT org_id, route_stop_id, expires_at FROM tracking_link_find(:h)"),
            {"h": token_hash(token)},
        )
    ).first()
    return Found(*row) if row else None


@dataclass
class Van:
    lat: float
    lng: float
    time: datetime


@dataclass
class View:
    org_name: str
    order_ref: str
    date: date
    timezone: str
    status: TrackStatus
    stops_before: int | None
    eta_s: int | None
    window: tuple[int, int] | None
    completed_at: datetime | None
    destination: tuple[float, float] | None
    van: Van | None
    expires_at: datetime


def _status(stop_status: str, route_status: str, before: int) -> TrackStatus:
    if stop_status == "delivered":
        return "delivered"
    if stop_status == "failed":
        return "failed"
    if stop_status not in OPEN_STOP_STATUSES:
        return "not_delivered"
    if route_status == "planned":
        return "scheduled"
    if route_status != "in_progress":
        return "not_delivered"
    return "next" if before == 0 else "on_the_way"


async def view(s: AsyncSession, found: Found, now: datetime) -> View:
    """What the customer's page shows. `s` must be scoped to `found.org_id` (RLS)."""
    org_name, tz, _ = await _org(s, found.org_id)
    ag = cast(Address.location, Geometry)
    row = (
        await s.execute(
            select(
                RouteStop, Route, Plan.plan_date, Order.external_ref, Order.time_window_start_s,
                Order.time_window_end_s, func.ST_Y(ag), func.ST_X(ag), Pod.captured_at,
            )
            .join(Route, and_(Route.org_id == RouteStop.org_id, Route.id == RouteStop.route_id))
            .join(Plan, and_(Plan.org_id == Route.org_id, Plan.id == Route.plan_id))
            .join(Order, and_(Order.org_id == RouteStop.org_id, Order.id == RouteStop.order_id))
            .join(Address, and_(Address.org_id == Order.org_id, Address.id == Order.address_id))
            .outerjoin(Pod, and_(Pod.org_id == RouteStop.org_id, Pod.route_stop_id == RouteStop.id))
            .where(RouteStop.org_id == found.org_id, RouteStop.id == found.route_stop_id)
        )
    ).one()  # fmt: skip
    stop, route, day, ref, ws, we, lat, lng, completed = row
    earlier = (
        await s.execute(
            select(RouteStop.status, RouteStop.planned_departure_s, Pod.captured_at)
            .outerjoin(Pod, and_(Pod.org_id == RouteStop.org_id, Pod.route_stop_id == RouteStop.id))
            .where(
                RouteStop.org_id == found.org_id,
                RouteStop.route_id == route.id,
                RouteStop.sequence < stop.sequence,
            )
            .order_by(RouteStop.sequence)
        )
    ).all()
    before = sum(1 for st, _, _ in earlier if st in OPEN_STOP_STATUSES)
    status = _status(stop.status, route.status, before)
    outcome_at = None
    if stop.status not in OPEN_STOP_STATUSES:
        outcome_at = stop.completed_at or completed or route.completed_at
    elif route.status not in ("planned", "in_progress"):
        outcome_at = route.completed_at

    eta = None
    van = None
    if status in ("scheduled", "on_the_way", "next"):
        base = midnight(day, tz)
        now_s = int((now - base).total_seconds())
        today = now.astimezone(ZoneInfo(tz)).date()
        delay = 0
        if route.status == "planned":
            if today == day and route.planned_start_s is not None:
                delay = max(0, now_s - route.planned_start_s)
        else:
            done = [(dep, at) for st, dep, at in earlier if at is not None and dep is not None]
            if done:
                dep, at = done[-1]
                delay = int((at - base).total_seconds()) - dep
            elif route.started_at is not None and route.planned_start_s is not None:
                delay = int((route.started_at - base).total_seconds()) - route.planned_start_s
        eta = eta_s(
            planned_arrival_s=stop.planned_arrival_s, window_start_s=ws, delay_s=delay,
            now_s=now_s if today >= day else None,
        )  # fmt: skip
    if status == "next":
        gg = cast(GpsPing.location, Geometry)
        ping = (
            await s.execute(
                select(func.ST_Y(gg), func.ST_X(gg), GpsPing.time)
                .where(GpsPing.org_id == found.org_id, GpsPing.route_id == route.id,
                       GpsPing.time > now - VAN_MAX_AGE, GpsPing.time <= now + timedelta(minutes=2))
                .order_by(GpsPing.time.desc())
                .limit(1)
            )
        ).first()  # fmt: skip
        if ping:
            van = Van(ping[0], ping[1], ping[2])
    return View(
        org_name=org_name, order_ref=ref, date=day, timezone=tz, status=status,
        stops_before=before if status in ("on_the_way", "next", "scheduled") else None,
        eta_s=eta, window=(ws, we) if ws is not None and we is not None else None,
        completed_at=completed if status in ("delivered", "failed") else None,
        destination=(lat, lng) if lat is not None else None, van=van,
        expires_at=expiry(found.expires_at, outcome_at),
    )  # fmt: skip
