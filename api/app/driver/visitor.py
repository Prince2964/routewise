"""Visitor sessions: "Try the driver app" on the public demo (#146).

Anyone with the demo build of the driver app can start a short route of their own, with no
login. A session makes, in the demo org:

- a visitor driver ("Visitor n", an invented phone, never an OTP) and a van;
- a route of `STOPS` stops near the hub: copies of the demo's addresses, invented customers with
  **no phone** (so no text is ever sent for them), two with cash on delivery;
- a delivery code per stop that the app *shows* (`visitor_code`), labelled as a demo: in real
  use only the customer has it. It is derived from the stop (an HMAC), never stored, and only
  `/v1/driver/today` for a visitor plan's stop includes it. Typing it works as usual, with the
  same 3 wrong tries.

Every visitor route of the day is in one published plan (`demo_kind` "visitor") at a "Visitors"
depot at the hub's location, so Live Ops and the Route Planner show them (one plan per depot)
and the simulator and Analytics skip them (`demo_access.operational`). It is view only for Try
the demo, like the live plans.

Safety (the owner's rules): demo only (`driver_demo_enabled`, refused in prod, the `is_demo`
org); no real GPS (pings and action locations of every demo-org driver are dropped: see
`tracking` and `actions`); caps (`driver_demo_max_active` at once, per IP per hour, per day);
nightly wipe (the reset deletes every row of the demo org). A session lasts
`driver_demo_session_s`; the hourly sweep ends it.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from geoalchemy2 import Geometry
from redis.asyncio import Redis
from sqlalchemy import and_, cast, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.repository import revoke_all_for_user
from app.config import Settings
from app.db.models import (
    DAY_S,
    Address,
    DeliveryCode,
    Depot,
    Driver,
    Order,
    Plan,
    Route,
    RouteStop,
    User,
    Vehicle,
)
from app.deps import set_org
from app.driver import actions, codes
from app.errors import AppError
from app.log import get_logger
from app.plans.edits import recalculate
from app.schemas import CompleteRouteIn, LatLng, LivePosition

log = get_logger("app.driver.visitor")

STOPS = 6
COD_STOPS = {1: 45_000, 4: 120_000}  # stop index -> cash due (paise): ₹450 and ₹1,200
NEAR_HUB_M = 7_000  # stops are copies of the demo's addresses this close to the hub
SERVICE_S = 120
SHIFT_S = 4 * 3600
START_IN_S = 5 * 60
PLAN_NAME = "Visitors"
DEPOT_NAME = "Visitors"
HUB_NAME = "Okhla Hub"  # app.demo.DEPOT_NAME
REF_PREFIX = "VISIT-"
CUSTOMERS = ["Asha Verma", "Kabir Sethi", "Meera Joshi", "Imran Qureshi", "Sunita Rawat",
             "Vikram Bhatia", "Ritu Arora", "Dev Anand Rao"]  # fmt: skip
NOT_AVAILABLE = AppError("not found", code="not_found", status_code=404)


def visitor_code(settings: Settings, org_id: uuid.UUID, stop_id: uuid.UUID) -> str:
    """The demo delivery code of a visitor stop: derived, never stored."""
    key = settings.jwt_secret.get_secret_value().encode()
    mac = hmac.new(key, f"visitor-code:{org_id}:{stop_id}".encode(), hashlib.sha256).digest()
    return f"{int.from_bytes(mac[:8], 'big') % 10**codes.CODE_LENGTH:0{codes.CODE_LENGTH}d}"


PHONE_PREFIX = "+9190009"


def visitor_phone(n: int) -> str:
    """Invented, like every demo number: +91 90009 00001 and up (no other demo range)."""
    return f"{PHONE_PREFIX}{n % 100_000:05d}"


async def demo_org(s: AsyncSession) -> uuid.UUID | None:
    """The demo org, found before any org is set (SECURITY DEFINER, migration 0022)."""
    return await s.scalar(text("SELECT demo_driver_org()"))


# --------------------------------------------------------------------------- caps (Redis)

# Sessions running at once: a sorted set of session IDs scored by when they end.
_TAKE_SLOT = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[1])
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[3]) then return 0 end
redis.call('ZADD', KEYS[1], ARGV[2], ARGV[4])
return 1
"""


def _active_key(settings: Settings) -> str:
    return f"{settings.redis_key_prefix}driver-demo:active"


async def take_slot(redis: Redis, settings: Settings, session_id: str, now: datetime) -> bool:
    t = now.timestamp()
    ok = await redis.eval(  # type: ignore[misc]
        _TAKE_SLOT, 1, _active_key(settings), t, t + settings.driver_demo_session_s,
        settings.driver_demo_max_active, session_id,
    )  # fmt: skip
    return bool(ok)


async def release_slot(redis: Redis, settings: Settings, session_id: str) -> None:
    await redis.zrem(_active_key(settings), session_id)


async def next_number(redis: Redis, settings: Settings) -> int:
    return int(await redis.incr(f"{settings.redis_key_prefix}driver-demo:seq"))


# --------------------------------------------------------------------------- the session


@dataclass(frozen=True)
class Session:
    user: User
    route_id: uuid.UUID
    number: int


async def _hub(s: AsyncSession, org_id: uuid.UUID) -> Depot:
    hub = await s.scalar(select(Depot).where(Depot.org_id == org_id, Depot.name == HUB_NAME))
    if hub is None:
        raise AppError(
            "the demo isn't set up yet", code="demo_unavailable", status_code=503
        )  # fmt: skip
    return hub


async def _hub_point(s: AsyncSession, org_id: uuid.UUID, hub: Depot) -> tuple[float, float]:
    lat, lng = (
        await s.execute(
            select(
                func.ST_Y(cast(Depot.location, Geometry)), func.ST_X(cast(Depot.location, Geometry))
            ).where(Depot.org_id == org_id, Depot.id == hub.id)
        )
    ).one()
    return lat, lng


async def _visitors_depot(s: AsyncSession, org_id: uuid.UUID, hub: Depot) -> Depot:
    depot = await s.scalar(select(Depot).where(Depot.org_id == org_id, Depot.name == DEPOT_NAME))
    if depot is None:
        lat, lng = await _hub_point(s, org_id, hub)
        depot = Depot(
            org_id=org_id,
            name=DEPOT_NAME,
            location=f"SRID=4326;POINT({lng} {lat})",
            address=hub.address,
            pincode=hub.pincode,
        )
        s.add(depot)
        await s.flush()
    return depot


async def _visitor_plan(
    s: AsyncSession, org_id: uuid.UUID, depot: Depot, day: date, now: datetime
) -> Plan:
    plan = await s.scalar(
        select(Plan).where(
            Plan.org_id == org_id,
            Plan.depot_id == depot.id,
            Plan.plan_date == day,
            Plan.demo_kind == "visitor",
            Plan.status == "published",
        )
    )
    if plan is None:
        plan = Plan(org_id=org_id, depot_id=depot.id, plan_date=day, name=PLAN_NAME,
                    demo_kind="visitor", status="published", published_at=now,
                    default_service_s=SERVICE_S)  # fmt: skip
        s.add(plan)
        await s.flush()
    return plan


async def _addresses(s: AsyncSession, org_id: uuid.UUID, hub: Depot, n: int) -> list[Address]:
    """`STOPS` of the demo's addresses near the hub, a different set per session, in a sensible
    order (nearest first from the hub, then nearest next)."""
    near = (
        await s.scalars(
            select(Address)
            .where(
                Address.org_id == org_id,
                Address.location.is_not(None),
                func.ST_DWithin(
                    Address.location,
                    select(Depot.location).where(Depot.id == hub.id).scalar_subquery(),
                    NEAR_HUB_M,
                ),
            )
            .order_by(Address.id)
        )
    ).all()
    if len(near) < STOPS:
        raise AppError("the demo isn't set up yet", code="demo_unavailable", status_code=503)
    start = (n * STOPS) % len(near)
    picked = [near[(start + i) % len(near)] for i in range(STOPS)]
    pts = {
        a.id: (lat, lng)
        for a, lat, lng in await s.execute(
            select(
                Address,
                func.ST_Y(cast(Address.location, Geometry)),
                func.ST_X(cast(Address.location, Geometry)),
            ).where(Address.org_id == org_id, Address.id.in_([a.id for a in picked]))
        )
    }
    hub_lat, hub_lng = await _hub_point(s, org_id, hub)
    here, left, ordered = (hub_lat, hub_lng), list(picked), []
    while left:
        nxt = min(left, key=lambda a: _d2(here, pts[a.id]))
        ordered.append(nxt)
        left.remove(nxt)
        here = pts[nxt.id]
    return ordered


def _d2(a: tuple[float, float], b: tuple[float, float]) -> float:
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2


async def start_session(
    s: AsyncSession,
    settings: Settings,
    *,
    org_id: uuid.UUID,
    number: int,
    day: date,
    now_s: int,
    now: datetime,
) -> Session:
    """Make the visitor's driver, van and route in today's visitor plan (one transaction, with
    the org set). Sessions are made one at a time (an advisory lock), so the day's plan is made
    once."""
    await set_org(s, org_id)
    await s.execute(text("SELECT pg_advisory_xact_lock(hashtext('routewise:visitor-session'))"))
    hub = await _hub(s, org_id)
    depot = await _visitors_depot(s, org_id, hub)
    plan = await _visitor_plan(s, org_id, depot, day, now)
    addresses = await _addresses(s, org_id, hub, number)

    # Numbers come from a Redis counter; one still in use (Redis flushed, say) is skipped.
    while await s.scalar(
        select(User.id).where(
            User.org_id == org_id, User.phone == visitor_phone(number), User.is_active
        )
    ):
        number += 1
    name, phone = f"Visitor {number}", visitor_phone(number)
    user = User(org_id=org_id, name=name, role="driver", phone=phone)
    s.add(user)
    await s.flush()
    driver = Driver(org_id=org_id, name=name, phone=phone, user_id=user.id)
    start = min(now_s + START_IN_S, DAY_S - 60)
    van = Vehicle(
        org_id=org_id, registration_number=f"VISIT-{number}", capacity=STOPS * 2,
        depot_id=depot.id, shift_start_s=start, shift_end_s=min(start + SHIFT_S, DAY_S),
    )  # fmt: skip
    s.add_all([driver, van])
    await s.flush()
    route = Route(org_id=org_id, plan_id=plan.id, vehicle_id=van.id, driver_id=driver.id)
    s.add(route)
    await s.flush()

    stops: list[RouteStop] = []
    for i, address in enumerate(addresses):
        order = Order(
            org_id=org_id, external_ref=f"{REF_PREFIX}{number}-{i + 1}", plan_id=plan.id,
            customer_name=CUSTOMERS[(number + i) % len(CUSTOMERS)], customer_phone=None,
            address_id=address.id, delivery_date=day, demand=1, service_time_s=SERVICE_S,
            cod_amount_paise=COD_STOPS.get(i, 0), status="assigned",
        )  # fmt: skip
        s.add(order)
        await s.flush()
        stop = RouteStop(org_id=org_id, route_id=route.id, order_id=order.id, sequence=i + 1)
        s.add(stop)
        stops.append(stop)
    await s.flush()
    for stop in stops:
        # "Sent" with no text: the app shows the code, and the usual checks apply.
        s.add(
            DeliveryCode(
                org_id=org_id, route_stop_id=stop.id,
                code_hash=codes.digest(settings, org_id, stop.id,
                                       visitor_code(settings, org_id, stop.id)),
                sends=codes.MAX_SENDS, attempts=0, sent_at=now,
            )
        )  # fmt: skip
    await recalculate(s, plan, {route.id}, settings.osrm_url)
    plan.version += 1  # the console sees a new route
    await s.flush()
    log.info("visitor session started", number=number, route_id=str(route.id))
    return Session(user=user, route_id=route.id, number=number)


def new_session_id() -> str:
    return secrets.token_hex(16)


async def is_visitor_plan(s: AsyncSession, org_id: uuid.UUID, route_id: uuid.UUID) -> bool:
    kind = await s.scalar(
        select(Plan.demo_kind)
        .join(Route, and_(Route.org_id == Plan.org_id, Route.plan_id == Plan.id))
        .where(Route.org_id == org_id, Route.id == route_id)
    )
    return kind == "visitor"


# --------------------------------------------------------------------------- the simulator's round


async def end_expired(
    sessions: async_sessionmaker[AsyncSession], settings: Settings, now: datetime
) -> int:
    """End the sessions older than `driver_demo_session_s`: the route ends (open stops not
    attempted, their orders cancelled), the visitor's tokens are revoked and the visitor and
    their driver deactivated. Returns how many ended. Run by the demo simulator every round."""
    cutoff = now - timedelta(seconds=settings.driver_demo_session_s)
    async with sessions() as s, s.begin():
        org_id = await demo_org(s)
        if org_id is None:
            return 0
        await set_org(s, org_id)
        rows = (
            await s.execute(
                select(User, Driver)
                .join(Driver, and_(Driver.org_id == User.org_id, Driver.user_id == User.id))
                .where(
                    User.org_id == org_id,
                    User.role == "driver",
                    User.is_active,
                    User.phone.like(f"{PHONE_PREFIX}%"),
                    User.created_at < cutoff,
                )
            )
        ).all()
        for user, driver in rows:
            routes = (
                await s.scalars(
                    select(Route)
                    .join(Plan, and_(Plan.org_id == Route.org_id, Plan.id == Route.plan_id))
                    .where(
                        Route.org_id == org_id,
                        Route.driver_id == driver.id,
                        Plan.demo_kind == "visitor",
                        Route.status != "completed",
                    )
                )
            ).all()
            for route in routes:
                route.started_at = route.started_at or now  # never started: ends all the same
                await s.flush()
                await actions.complete_route(
                    s, org_id=org_id, user_id=user.id, driver_id=driver.id, route_id=route.id,
                    body=CompleteRouteIn(client_action_id=uuid.uuid4(), completed_at=now),
                    now=now,
                )  # fmt: skip
            await revoke_all_for_user(s, user.id, now)
            user.is_active = driver.is_active = False
        if rows:
            log.info("visitor sessions ended", count=len(rows))
        return len(rows)


async def van_positions(s: AsyncSession, now: datetime) -> tuple[uuid.UUID | None, list]:
    """Where each visitor van on the road is, for Live Ops: no GPS is ever taken from a visitor,
    so the van is at its last completed stop, or at the depot before the first (#146)."""
    org_id = await demo_org(s)
    if org_id is None:
        return None, []
    await set_org(s, org_id)
    g, dg = cast(Address.location, Geometry), cast(Depot.location, Geometry)
    routes = (
        await s.execute(
            select(Route, func.ST_Y(dg), func.ST_X(dg))
            .join(Plan, and_(Plan.org_id == Route.org_id, Plan.id == Route.plan_id))
            .join(Depot, and_(Depot.org_id == Plan.org_id, Depot.id == Plan.depot_id))
            .where(
                Route.org_id == org_id,
                Plan.demo_kind == "visitor",
                Route.status == "in_progress",
            )
        )
    ).all()
    out: list[LivePosition] = []
    for route, d_lat, d_lng in routes:
        last = (
            await s.execute(
                select(func.ST_Y(g), func.ST_X(g))
                .select_from(RouteStop)
                .join(Order, and_(Order.org_id == RouteStop.org_id, Order.id == RouteStop.order_id))
                .join(Address, and_(Address.org_id == Order.org_id, Address.id == Order.address_id))
                .where(
                    RouteStop.org_id == org_id,
                    RouteStop.route_id == route.id,
                    RouteStop.status.in_(codes.DONE_STOP_STATUSES),
                )
                .order_by(RouteStop.completed_at.desc().nulls_last(), RouteStop.sequence.desc())
                .limit(1)
            )
        ).first()
        lat, lng = last if last is not None else (d_lat, d_lng)
        out.append(
            LivePosition(
                driver_id=route.driver_id, route_id=route.id, vehicle_id=route.vehicle_id,
                time=now, location=LatLng(lat=lat, lng=lng), accuracy_m=None, speed_mps=None,
                heading_deg=None, battery_pct=None,
            )
        )  # fmt: skip
    return org_id, out
