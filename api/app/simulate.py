"""Dev only: play a demo route as if its driver were driving it (#17), for demos and screenshots
of the live map without a phone.

`python -m app.cli simulate-trip` picks today's published demo route with the most stops in
Gurugram (never the featured driver's: that's the real test phone), starts it if needed, and
sends a fake ping every 10 s moving along the route's road path (depot -> stops -> depot). Pings
go through the same code as the app's (`tracking.ingest`, then `tracking.publish` to Redis), so
the console can't tell the difference.

It refuses to run unless APP_ENV is dev (`cli.py`), and only touches the demo org (is_demo):
nothing here may ever write invented positions for a real driver.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import math
import uuid
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from geoalchemy2 import Geometry
from sqlalchemy import cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import tracking
from app.db.models import Address, Driver, Order, Org, Plan, Route, RouteStop
from app.schemas import LatLng, LivePosition, PingBatchIn, PingIn, StartRouteIn

IST = ZoneInfo("Asia/Kolkata")
EVERY_S = 10
SPEED_KMH = 25.0  # a van in city traffic
# Gurugram, roughly: west and south of Delhi's border at Kapashera / Aya Nagar.
GURUGRAM = {"max_lat": 28.55, "max_lng": 77.12}
EARTH_M = 6_371_000.0


class SimulateError(ValueError):
    """Why the trip can't be played (shown as is by the CLI)."""


# --- Pure: walking a path --------------------------------------------------------------------


def distance_m(a: LatLng, b: LatLng) -> float:
    """Great-circle distance in meters."""
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dp, dl = p2 - p1, math.radians(b.lng - a.lng)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_M * math.asin(math.sqrt(min(1.0, h)))


def heading_deg(a: LatLng, b: LatLng) -> float:
    """Compass bearing from a to b, 0 <= h < 360."""
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dl = math.radians(b.lng - a.lng)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return math.degrees(math.atan2(y, x)) % 360


@dataclass(frozen=True)
class Step:
    at: LatLng
    heading: float
    done_m: float  # along the path so far


def walk(path: list[LatLng], step_m: float) -> Iterator[Step]:
    """Points every `step_m` meters along `path`, from its first point to its last (always both)."""
    if step_m <= 0:
        raise ValueError("step_m must be positive")
    pts = [
        p
        for i, p in enumerate(path)
        if i == 0 or (p.lat, p.lng) != (path[i - 1].lat, path[i - 1].lng)
    ]
    if not pts:
        return
    if len(pts) == 1:
        yield Step(pts[0], 0.0, 0.0)
        return
    yield Step(pts[0], heading_deg(pts[0], pts[1]), 0.0)
    done = 0.0  # meters walked
    next_at = step_m  # where the next step falls
    for a, b in itertools.pairwise(pts):
        seg = distance_m(a, b)
        h = heading_deg(a, b)
        while next_at <= done + seg:
            t = (next_at - done) / seg
            yield Step(
                LatLng(lat=a.lat + (b.lat - a.lat) * t, lng=a.lng + (b.lng - a.lng) * t), h, next_at
            )
            next_at += step_m
        done += seg
    if next_at - step_m < done:  # the end, unless a step landed exactly on it
        yield Step(pts[-1], heading_deg(pts[-2], pts[-1]), done)


def between(path: list[LatLng], first: LatLng, last: LatLng) -> list[LatLng]:
    """The part of `path` from the point nearest `first` to the point after it nearest `last`
    (a road path runs depot -> stops -> depot: this is the stops part)."""
    if not path:
        return []
    i = min(range(len(path)), key=lambda k: distance_m(path[k], first))
    j = min(range(i, len(path)), key=lambda k: distance_m(path[k], last))
    return path[i : j + 1]


def in_gurugram(p: LatLng) -> bool:
    return p.lat < GURUGRAM["max_lat"] and p.lng < GURUGRAM["max_lng"]


# --- The demo route ------------------------------------------------------------------------


@dataclass(frozen=True)
class Trip:
    org_id: uuid.UUID
    route_id: uuid.UUID
    driver_id: uuid.UUID
    user_id: uuid.UUID
    driver_name: str
    stops: int
    path: list[LatLng]
    started: bool


async def choose_trip(
    s: AsyncSession,
    *,
    day: date,
    featured_phone: str,
    driver: str | None = None,
    from_depot: bool = False,
) -> Trip:
    """Today's published demo route to play: `driver` (name, case-insensitive), else the one
    with the most stops in Gurugram. Never the featured driver's unless named. The path runs
    from the first stop to the last; `from_depot`: from the depot and back."""
    org = await s.scalar(select(Org).where(Org.slug == "demo-logistics"))
    if org is None or not org.is_demo:
        raise SimulateError("no demo org: run `python -m app.cli seed-demo --publish` first")
    rows = (
        await s.execute(
            select(Route, Driver)
            .join(Plan, (Plan.id == Route.plan_id) & (Plan.org_id == Route.org_id))
            .join(Driver, (Driver.id == Route.driver_id) & (Driver.org_id == Route.org_id))
            .where(
                Route.org_id == org.id,
                Plan.plan_date == day,
                Plan.status == "published",
                Route.status != "completed",
            )
        )
    ).all()
    if not rows:
        raise SimulateError(f"no demo route to play on {day}: run `seed-demo --publish`")

    stops: dict[uuid.UUID, list[LatLng]] = {}
    for route, _ in rows:
        stops[route.id] = await _stop_locations(s, route)

    if driver is not None:
        named = [(r, d) for r, d in rows if d.name.casefold() == driver.casefold()]
        if not named:
            names = ", ".join(sorted(d.name for _, d in rows))
            raise SimulateError(f"no demo route today for {driver!r}; drivers: {names}")
        route, drv = named[0]
    else:
        choices = [(r, d) for r, d in rows if d.phone != featured_phone]
        if not choices:
            raise SimulateError("only the featured driver's route is left; name one with --driver")
        route, drv = max(
            choices,
            key=lambda rd: (sum(in_gurugram(p) for p in stops[rd[0].id]), len(stops[rd[0].id])),
        )
    if drv.user_id is None:
        raise SimulateError(f"{drv.name} has no login; re-run seed-demo")

    path = await _road_path(s, route)
    if not from_depot and stops[route.id]:
        path = between(path, stops[route.id][0], stops[route.id][-1])
    if len(path) < 2:  # no stored road path: straight lines through the stops
        path = stops[route.id]
    if len(path) < 2:
        raise SimulateError(f"{drv.name}'s route has no locations to drive through")
    return Trip(
        org_id=org.id, route_id=route.id, driver_id=drv.id, user_id=drv.user_id,
        driver_name=drv.name, stops=len(stops[route.id]), path=path,
        started=route.started_at is not None,
    )  # fmt: skip


async def _stop_locations(s: AsyncSession, route: Route) -> list[LatLng]:
    geo = cast(Address.location, Geometry)
    rows = (
        await s.execute(
            select(func.ST_Y(geo), func.ST_X(geo))
            .select_from(RouteStop)
            .join(Order, (Order.id == RouteStop.order_id) & (Order.org_id == RouteStop.org_id))
            .join(Address, (Address.id == Order.address_id) & (Address.org_id == Order.org_id))
            .where(RouteStop.route_id == route.id, Address.location.is_not(None))
            .order_by(RouteStop.sequence)
        )
    ).all()
    return [LatLng(lat=lat, lng=lng) for lat, lng in rows]


async def _road_path(s: AsyncSession, route: Route) -> list[LatLng]:
    raw = await s.scalar(
        select(func.ST_AsGeoJSON(cast(Route.path, Geometry))).where(Route.id == route.id)
    )
    if not raw:
        return []
    return [LatLng(lat=lat, lng=lng) for lng, lat in json.loads(raw)["coordinates"]]


async def start_if_needed(s: AsyncSession, trip: Trip, now: datetime) -> bool:
    """Start the route the way the app does (the same action); False if it already was."""
    if trip.started:
        return False
    from app.driver import actions

    result = await actions.start_route(
        s, org_id=trip.org_id, user_id=trip.user_id, driver_id=trip.driver_id,
        route_id=trip.route_id,
        body=StartRouteIn(client_action_id=uuid.uuid4(), started_at=now, location=trip.path[0]),
        now=now,
    )  # fmt: skip
    if result.status_code >= 400:
        raise SimulateError(f"couldn't start the route: {result.body}")
    return True


# --- Playing it ----------------------------------------------------------------------------


@dataclass
class Played:
    pings: int
    km: float
    started: bool


async def play(
    sessions: async_sessionmaker[AsyncSession],
    publish: Callable[[LivePosition], Awaitable[object]],
    trip: Trip,
    *,
    speed_kmh: float = SPEED_KMH,
    every_s: int = EVERY_S,
    speedup: float = 1.0,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
    report: Callable[[str], None] = print,
    max_pings: int | None = None,
    on_road: Callable[[], Awaitable[object]] | None = None,
) -> Played:
    """Drive the trip: one ping every `every_s` seconds of real time, covering `speedup` times
    the distance a van at `speed_kmh` would. Returns when the path ends (the route stays in
    progress) or after `max_pings`. `on_road` runs once the route is on the road (the CLI makes
    the customers' tracking links then, #18)."""
    if not (1 <= speed_kmh <= 120 and 1 <= every_s <= 300 and 0.1 <= speedup <= 100):
        raise SimulateError("speed 1-120 km/h, every 1-300 s, speedup 0.1-100")
    async with sessions() as s, s.begin():
        started = await start_if_needed(s, trip, now())
    if on_road is not None:  # after the start is committed, like the API's background jobs
        await on_road()
    speed = speed_kmh / 3.6
    device = f"simulator-{trip.route_id.hex[:12]}"
    pings, km = 0, 0.0
    for i, step in enumerate(walk(trip.path, speed * every_s * speedup)):
        if i:
            await sleep(every_s)
        battery = max(20, 90 - i // 30)  # about 1% every 5 minutes
        batch = PingBatchIn(
            device_id=device,
            route_id=trip.route_id,
            pings=[
                PingIn(
                    time=now(),
                    lat=step.at.lat,
                    lng=step.at.lng,
                    accuracy_m=8.0,
                    speed_mps=round(speed, 1),
                    heading_deg=round(step.heading, 1) % 360,
                    battery_pct=battery,
                )
            ],
        )
        async with sessions() as s, s.begin():
            got = await tracking.ingest(
                s, org_id=trip.org_id, driver_id=trip.driver_id, body=batch, now=now()
            )
        if got.latest is not None:  # after the commit, like the API
            await publish(got.latest)
        pings, km = pings + 1, step.done_m / 1000
        if pings == 1 or pings % 6 == 0:
            report(
                f"{now().astimezone(IST):%H:%M:%S} ping {pings}: "
                f"{step.at.lat:.5f}, {step.at.lng:.5f} ({km:.1f} km)"
            )
        if max_pings is not None and pings >= max_pings:
            break
    return Played(pings=pings, km=km, started=started)
