"""Play demo routes as if their drivers were driving them (#17, #121), for demos of the live map
without a phone.

`python -m app.cli simulate-trip` picks today's published demo route with the most stops in
Gurugram (never the featured driver's: that's the real test phone), starts it if needed, and
sends a fake ping every 10 s moving along the route's road path (depot -> stops -> depot). Pings
go through the same code as the app's (`tracking.ingest`, then `tracking.publish` to Redis), so
the console can't tell the difference.

`simulate-demo` (#121, #133) drives the public demo's routes by the plan's clock (the featured
driver's only when no phone has started it 30 minutes after its planned start): each route
starts at its planned start, the van is where the plan has it, stands at each stop from the
planned arrival to the planned departure, records an outcome there through the driver app's own
action (mostly delivered, with the demo photo and the cash due; some failed) and ends its route
back at the depot at the planned end. It runs for days (a Compose service).

Both run only in dev and staging (`SIM_ENVS`, checked by `cli.py`), and only touch the demo org
(is_demo): nothing here may ever write invented positions for a real driver.
"""

from __future__ import annotations

import asyncio
import bisect
import hashlib
import itertools
import json
import math
import uuid
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from geoalchemy2 import Geometry
from sqlalchemy import cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app import tracking
from app.config import Settings
from app.db.models import (
    Address,
    Driver,
    GpsPing,
    Order,
    Org,
    Plan,
    PlanEvent,
    Route,
    RouteStop,
)
from app.driver import visitor
from app.driver.actions import DONE_STOP_STATUSES
from app.errors import AppError
from app.plans import demo_access
from app.schemas import (
    CompleteRouteIn,
    CompleteStopIn,
    LatLng,
    LivePosition,
    PingBatchIn,
    PingIn,
    StartRouteIn,
)
from app.storage import PhotoStore, new_photo_key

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


def along(path: list[LatLng], points: list[LatLng]) -> list[float]:
    """How far along `path` (meters from its start) each point is reached: the path point
    nearest it, searching on from the previous point's (a route's road path passes its stops
    in order)."""
    if not path:
        return [0.0] * len(points)
    cum = [0.0]
    for a, b in itertools.pairwise(path):
        cum.append(cum[-1] + distance_m(a, b))
    out, i = [], 0
    for p in points:
        i = min(range(i, len(path)), key=lambda k: distance_m(path[k], p))
        out.append(cum[i])
    return out


def in_gurugram(p: LatLng) -> bool:
    return p.lat < GURUGRAM["max_lat"] and p.lng < GURUGRAM["max_lng"]


# --- Pure: the plan's clock (#133) -----------------------------------------------------------


@dataclass(frozen=True)
class Knot:
    """Where the van is along its path at a time of the plan's day; between two knots it moves
    evenly. `at`: standing at a stop (its own location, not the road's nearest point)."""

    t_s: float  # seconds since midnight (IST), like the plan's times
    along_m: float
    at: LatLng | None = None


@dataclass(frozen=True)
class PlannedStop:
    along_m: float
    at: LatLng
    arrival_s: int | None  # the plan's (service starts); None: not timed
    departure_s: int | None
    service_s: int
    window_end_s: int | None


@dataclass(frozen=True)
class Timed:
    """A stop on the van's day: when it arrives and when it records the outcome."""

    arrive_s: float
    record_s: float


def cumulative(path: list[LatLng]) -> list[float]:
    out = [0.0]
    for a, b in itertools.pairwise(path):
        out.append(out[-1] + distance_m(a, b))
    return out


def day_plan(
    path_m: float,
    stops: list[PlannedStop],
    *,
    start_s: float,
    end_s: float | None,
    speed_mps: float,
) -> tuple[list[Knot], list[Timed]]:
    """The van's day by the plan (#133): it leaves the depot at `start_s`, drives to each stop
    (at `speed_mps`, but never arriving after the plan says), waits there for the planned
    arrival, stands until the planned departure and is back at the depot at `end_s`. Times the
    plan doesn't have (a stop it couldn't time) follow from the previous point and the speed.
    Each stop's outcome is recorded at its departure, but by its window's end, so it's never
    open past its window while the van is at the door."""
    t, pos = float(start_s), 0.0
    knots = [Knot(t, 0.0)]
    timed = []
    for st in stops:
        along_m = max(st.along_m, pos)
        drive = (along_m - pos) / speed_mps
        arrive = max(float(st.arrival_s) if st.arrival_s is not None else t + drive, t)
        knots.append(Knot(t + min(drive, arrive - t), along_m, st.at))
        knots.append(Knot(arrive, along_m, st.at))
        depart = st.departure_s if st.departure_s is not None else arrive + st.service_s
        depart = max(float(depart), arrive)
        knots.append(Knot(depart, along_m, st.at))
        record = depart if st.window_end_s is None else max(arrive, min(depart, st.window_end_s))
        timed.append(Timed(arrive_s=arrive, record_s=record))
        t, pos = depart, along_m
    drive = max(path_m - pos, 0.0) / speed_mps
    end = max(float(end_s) if end_s is not None else t + drive, t)
    knots.append(Knot(t + min(drive, end - t), max(path_m, pos)))
    knots.append(Knot(end, max(path_m, pos)))
    return knots, timed


def point_on(path: list[LatLng], cum: list[float], m: float) -> tuple[LatLng, float]:
    """The point `m` meters along `path` and the heading of the road there."""
    if len(path) == 1:
        return path[0], 0.0
    i = max(0, min(bisect.bisect_right(cum, m) - 1, len(path) - 2))
    a, b = path[i], path[i + 1]
    seg = cum[i + 1] - cum[i]
    f = 0.0 if seg <= 0 else max(0.0, min(1.0, (m - cum[i]) / seg))
    at = LatLng(lat=a.lat + (b.lat - a.lat) * f, lng=a.lng + (b.lng - a.lng) * f)
    return at, heading_deg(a, b)


def position_at(
    path: list[LatLng], cum: list[float], knots: list[Knot] | tuple[Knot, ...], t_s: float
) -> tuple[LatLng, float, float, float]:
    """(where, heading, speed m/s, meters along) at `t_s` of the plan's day."""
    t_s = max(knots[0].t_s, min(t_s, knots[-1].t_s))
    i = max(0, min(bisect.bisect_right([k.t_s for k in knots], t_s) - 1, len(knots) - 2))
    a, b = knots[i], knots[i + 1]
    span = b.t_s - a.t_s
    f = 0.0 if span <= 0 else (t_s - a.t_s) / span
    m = a.along_m + (b.along_m - a.along_m) * f
    at, heading = point_on(path, cum, m)
    if b.along_m == a.along_m:  # standing (at a stop, or the depot)
        return (a.at or b.at or at), heading, 0.0, m
    return at, heading, (b.along_m - a.along_m) / span, m


def clock(day: date, s: float) -> datetime:
    """The instant `s` seconds after midnight (IST) of `day`."""
    return datetime.combine(day, time(), IST) + timedelta(seconds=s)


def seconds_of(day: date, at: datetime) -> float:
    return (at - datetime.combine(day, time(), IST)).total_seconds()


# --- The demo route ------------------------------------------------------------------------


@dataclass(frozen=True)
class StopMark:
    """A stop still on the trip (#121): where it is and how far along the path it's reached."""

    stop_id: uuid.UUID
    at: LatLng
    along_m: float
    service_s: int
    cod_paise: int
    done: bool  # already has an outcome
    # simulate-demo (#133): when the van arrives and records the outcome (the plan's day).
    arrive_s: float = 0.0
    record_s: float = 0.0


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
    marks: tuple[StopMark, ...] = ()  # simulate-demo: stops to record outcomes at (#121)
    # simulate-demo (#133): the plan's day and the van's timetable along `path`.
    day: date | None = None
    knots: tuple[Knot, ...] = ()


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
                demo_access.operational(Plan.demo_kind),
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


async def start_if_needed(
    s: AsyncSession, trip: Trip, now: datetime, started_at: datetime | None = None
) -> bool:
    """Start the route the way the app does (the same action); False if it already was."""
    if trip.started:
        return False
    from app.driver import actions

    body = StartRouteIn(
        client_action_id=uuid.uuid4(), started_at=started_at or now, location=trip.path[0]
    )
    result = await actions.start_route(
        s, org_id=trip.org_id, user_id=trip.user_id, driver_id=trip.driver_id,
        route_id=trip.route_id, body=body, now=now,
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
    # The whole path was driven (not stopped by max_pings): the van is back at the depot.
    finished: bool = False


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
    on_stop: Callable[[StopMark], Awaitable[object]] | None = None,
) -> Played:
    """Drive the trip: one ping every `every_s` seconds of real time, covering `speedup` times
    the distance a van at `speed_kmh` would. Returns when the path ends (the route stays in
    progress) or after `max_pings`. `on_road` runs once the route is on the road (the CLI makes
    the customers' tracking links then, #18).

    With `trip.marks` (#121) the van stands at each stop still to do for its service time
    (pings in place, so it never looks idle away from a stop), then `on_stop` records the
    outcome. A trip whose stops are partly done drives on from the last one done."""
    if not (1 <= speed_kmh <= 120 and 1 <= every_s <= 300 and 0.1 <= speedup <= 100):
        raise SimulateError("speed 1-120 km/h, every 1-300 s, speedup 0.1-100")
    async with sessions() as s, s.begin():
        started = await start_if_needed(s, trip, now())
    if on_road is not None:  # after the start is committed, like the API's background jobs
        await on_road()
    speed = speed_kmh / 3.6
    device = _device(trip.route_id)
    out = Played(pings=0, km=0.0, started=started)

    async def send(at: LatLng, heading: float, moving: bool) -> bool:
        """One ping; False once max_pings is reached."""
        if out.pings:
            await sleep(every_s)
        await _ping(sessions, publish, trip, device, at, heading, speed if moving else 0.0,
                    out, now(), report)  # fmt: skip
        return max_pings is None or out.pings < max_pings

    resume_m = max((m.along_m for m in trip.marks if m.done), default=0.0)
    todo = [m for m in trip.marks if not m.done]
    k = 0
    for step in walk(trip.path, speed * every_s * speedup):
        if step.done_m < resume_m:
            continue  # done before a restart: drive on from the last stop done
        out.km = step.done_m / 1000
        if not await send(step.at, step.heading, moving=True):
            return out
        while k < len(todo) and todo[k].along_m <= step.done_m:
            mark, k = todo[k], k + 1
            for _ in range(round(min(mark.service_s, MAX_DWELL_S) / speedup / every_s)):
                if not await send(mark.at, step.heading, moving=False):
                    return out
            if on_stop is not None:
                await on_stop(mark)
    out.finished = True
    return out


async def _ping(
    sessions: async_sessionmaker[AsyncSession],
    publish: Callable[[LivePosition], Awaitable[object]],
    trip: Trip,
    device: str,
    at: LatLng,
    heading: float,
    speed_mps: float,
    out: Played,
    when: datetime,
    report: Callable[[str], None],
) -> None:
    """One ping through the app's own code, then to the live map; counts it in `out`."""
    batch = PingBatchIn(
        device_id=device,
        route_id=trip.route_id,
        pings=[
            PingIn(
                time=when,
                lat=at.lat,
                lng=at.lng,
                accuracy_m=8.0,
                speed_mps=round(speed_mps, 1),
                heading_deg=round(heading, 1) % 360,
                battery_pct=max(20, 90 - out.pings // 30),  # about 1% every 5 minutes
            )
        ],
    )
    async with sessions() as s, s.begin():
        got = await tracking.ingest(
            s, org_id=trip.org_id, driver_id=trip.driver_id, body=batch, now=when
        )
    if got.latest is not None:  # after the commit, like the API
        await publish(got.latest)
    out.pings += 1
    if out.pings == 1 or out.pings % 6 == 0:
        report(
            f"{when.astimezone(IST):%H:%M:%S} {trip.driver_name} ping {out.pings}: "
            f"{at.lat:.5f}, {at.lng:.5f} ({out.km:.1f} km)"
        )


async def follow(
    sessions: async_sessionmaker[AsyncSession],
    publish: Callable[[LivePosition], Awaitable[object]],
    trip: Trip,
    *,
    every_s: int = EVERY_S,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
    report: Callable[[str], None] = print,
    max_pings: int | None = None,
    on_road: Callable[[], Awaitable[object]] | None = None,
    on_stop: Callable[[StopMark], Awaitable[object]] | None = None,
) -> Played:
    """Drive the trip by the plan's clock (#133): starts the route as of its planned start,
    then every `every_s` pings where `trip.knots` put the van now and records each stop's
    outcome (`on_stop`) once its time has come. Returns at the planned end (`finished`) or
    after `max_pings`. Started late, it catches up: the stops already due are recorded first
    and the van appears where the plan has it."""
    if trip.day is None or len(trip.knots) < 2:
        raise SimulateError("follow needs the trip's day and timetable")
    if not 1 <= every_s <= 300:
        raise SimulateError("every 1-300 s")
    day, knots = trip.day, trip.knots
    async with sessions() as s, s.begin():
        at_start = min(clock(day, knots[0].t_s), now())
        started = await start_if_needed(s, trip, now(), started_at=at_start)
    if on_road is not None:  # after the start is committed, like the API's background jobs
        await on_road()
    cum = cumulative(trip.path)
    device = _device(trip.route_id)
    out = Played(pings=0, km=0.0, started=started)
    todo = [m for m in trip.marks if not m.done]
    k = 0
    while True:
        when = now()
        t = seconds_of(day, when)
        while k < len(todo) and todo[k].record_s <= t:
            if on_stop is not None:
                await on_stop(todo[k])
            k += 1
        at, heading, mps, m = position_at(trip.path, cum, knots, t)
        out.km = m / 1000
        await _ping(sessions, publish, trip, device, at, heading, mps, out, when, report)
        if t >= knots[-1].t_s and k == len(todo):
            out.finished = True
            return out
        if max_pings is not None and out.pings >= max_pings:
            return out
        await sleep(every_s)


# --- The demo's vans (#121) ----------------------------------------------------------------

# Where `simulate-trip` and `simulate-demo` may run: never prod (invented positions must
# never reach a real org's live map; both also only touch the demo org).
SIM_ENVS = ("dev", "staging")
MAX_DWELL_S = 600
# The featured driver's route (a real test phone's) is driven only if nothing started it this
# long after its planned start.
FEATURED_TAKEOVER_S = 30 * 60
# A demo plan a visitor unpublished and left this long is published again (`republish_left`).
REPUBLISH_AFTER_S = 30 * 60
FAILED_PCT = 8  # of stops, chosen by the stop's id so a rerun gives the same outcome
SIM_FAILURE_REASONS = ("customer_not_available", "address_not_found", "refused")
_PHOTO = Path(__file__).parent / "assets" / "demo-pod.jpg"


def outcome_of(stop_id: uuid.UUID) -> str | None:
    """None: delivered; else the failure reason. Fixed per stop (no randomness)."""
    h = int.from_bytes(hashlib.sha256(stop_id.bytes).digest()[:8], "big")
    return SIM_FAILURE_REASONS[(h // 100) % 3] if h % 100 < FAILED_PCT else None


async def choose_trips(
    s: AsyncSession,
    *,
    day: date,
    featured_phone: str,
    now_s: float,
    busy: set[uuid.UUID],
    count: int | None = None,
    speed_kmh: float = SPEED_KMH,
) -> list[Trip]:
    """Today's demo routes whose time has come (#133): on the road already, or planned to
    start by `now_s` (seconds since midnight, IST). Not ended, not `busy`. The featured
    driver's route is left for a real phone: it's taken over only when nothing started it
    `FEATURED_TAKEOVER_S` after its planned start, and picked up again on the road only when
    every ping on it is the simulator's (`_ours`), never once a phone started it. Routes on
    the road first (a restarted simulator picks them up again), then by planned start; at most
    `count` (None: all)."""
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
                demo_access.operational(Plan.demo_kind),
                Route.status.in_(("planned", "in_progress")),
                Driver.user_id.is_not(None),
            )
        )
    ).all()
    due = []
    for r, d in rows:
        if r.id in busy:
            continue
        if d.phone == featured_phone:
            if r.status == "planned":
                take = (
                    r.planned_start_s is not None
                    and r.planned_start_s + FEATURED_TAKEOVER_S <= now_s
                )
            else:
                take = await _ours(s, r)
        else:
            take = (
                r.status == "in_progress" or r.planned_start_s is None or r.planned_start_s <= now_s
            )
        if take:
            due.append((r, d))
    due.sort(key=lambda rd: (rd[0].status != "in_progress", rd[0].planned_start_s or 0, rd[1].name))
    trips = []
    for route, drv in due:
        if count is not None and len(trips) >= count:
            break
        rows_ = await _stops(s, route)
        if not rows_:
            continue
        points = [r.at for r in rows_]
        path = await _road_path(s, route)
        if len(path) < 2:  # no stored road path: straight lines through the stops
            path = points
        if len(path) < 2:
            continue
        planned = [
            PlannedStop(
                along_m=a,
                at=r.at,
                arrival_s=r.arrival_s,
                departure_s=r.departure_s,
                service_s=r.service_s,
                window_end_s=r.window_end_s,
            )
            for r, a in zip(rows_, along(path, points), strict=True)
        ]
        knots, timed = day_plan(
            cumulative(path)[-1], planned,
            start_s=route.planned_start_s if route.planned_start_s is not None else now_s,
            end_s=route.planned_end_s, speed_mps=speed_kmh / 3.6,
        )  # fmt: skip
        marks = tuple(
            StopMark(
                stop_id=r.stop_id,
                at=r.at,
                along_m=p.along_m,
                service_s=r.service_s,
                cod_paise=r.cod_paise,
                done=r.done,
                arrive_s=tm.arrive_s,
                record_s=tm.record_s,
            )
            for r, p, tm in zip(rows_, planned, timed, strict=True)
        )
        trips.append(
            Trip(
                org_id=org.id,
                route_id=route.id,
                driver_id=drv.id,
                user_id=drv.user_id,
                driver_name=drv.name,
                stops=len(points),
                path=path,
                started=route.started_at is not None,
                marks=marks,
                day=day,
                knots=tuple(knots),
            )
        )
    return trips


async def republish_left(
    s: AsyncSession, *, day: date, now: datetime, report: Callable[[str], None] = print
) -> int:
    """Keep the always-live demo live (#20): a visitor (Try the demo is a dispatcher) can
    unpublish a demo plan, and nothing would drive its vans until the 05:00 reset (the night
    plan runs before it). A plan of today or tomorrow that was published, is unpublished now
    (`ready`), has been left alone `REPUBLISH_AFTER_S` and has no other published plan on its
    date is published again by the system (no user), as it stands, accepting warnings. One
    that can't be (a route without a driver, ...) is left for the reset. Returns how many."""
    from app.plans import publish

    org = await s.scalar(select(Org).where(Org.slug == "demo-logistics"))
    if org is None or not org.is_demo:
        return 0
    last = (
        select(func.max(PlanEvent.created_at))
        .where(PlanEvent.org_id == Plan.org_id, PlanEvent.plan_id == Plan.id)
        .scalar_subquery()
    )
    was_published = (
        select(PlanEvent.id)
        .where(
            PlanEvent.org_id == Plan.org_id,
            PlanEvent.plan_id == Plan.id,
            PlanEvent.kind == "publish",
        )
        .exists()
    )
    other = aliased(Plan)
    published_twin = (
        select(other.id)
        .where(
            other.org_id == Plan.org_id,
            other.plan_date == Plan.plan_date,
            other.status == "published",
            demo_access.operational(other.demo_kind),
        )
        .exists()
    )
    plans = (
        await s.scalars(
            select(Plan)
            .where(
                Plan.org_id == org.id,
                Plan.plan_date.in_((day, day + timedelta(days=1))),
                Plan.status == "ready",
                demo_access.operational(Plan.demo_kind),
                was_published,
                ~published_twin,
                last <= now - timedelta(seconds=REPUBLISH_AFTER_S),
            )
            .order_by(Plan.plan_date)
            .with_for_update(of=Plan)
        )
    ).all()
    done = 0
    for plan in plans:
        try:
            async with s.begin_nested():
                await publish.publish(s, plan, None, now, accept_violations=True)
        except AppError as e:
            report(f"{plan.name or 'plan'} {plan.plan_date}: left unpublished: {e.message}")
            continue
        report(f"{plan.name or 'plan'} {plan.plan_date}: unpublished and left, published again")
        done += 1
    return done


def _device(route_id: uuid.UUID) -> str:
    return f"simulator-{route_id.hex[:12]}"


async def _ours(s: AsyncSession, route: Route) -> bool:
    """The route is on the road and only the simulator has sent pings for it (it took the route
    over). A phone's ping, or none at all (a phone started it and hasn't sent one), means no."""
    devices = (
        await s.scalars(
            select(GpsPing.device_id)
            .where(GpsPing.org_id == route.org_id, GpsPing.route_id == route.id)
            .distinct()
        )
    ).all()
    return list(devices) == [_device(route.id)]


@dataclass(frozen=True)
class _StopRow:
    stop_id: uuid.UUID
    at: LatLng
    service_s: int
    cod_paise: int
    done: bool  # has an outcome
    arrival_s: int | None
    departure_s: int | None
    window_end_s: int | None


async def _stops(s: AsyncSession, route: Route) -> list[_StopRow]:
    """The route's stops with a location, in route order, with the plan's times."""
    geo = cast(Address.location, Geometry)
    rows = (
        await s.execute(
            select(
                RouteStop.id,
                func.ST_Y(geo),
                func.ST_X(geo),
                Order.service_time_s,
                Order.cod_amount_paise,
                RouteStop.status,
                RouteStop.planned_arrival_s,
                RouteStop.planned_departure_s,
                Order.time_window_end_s,
            )
            .select_from(RouteStop)
            .join(Order, (Order.id == RouteStop.order_id) & (Order.org_id == RouteStop.org_id))
            .join(Address, (Address.id == Order.address_id) & (Address.org_id == Order.org_id))
            .where(RouteStop.route_id == route.id, Address.location.is_not(None))
            .order_by(RouteStop.sequence)
        )
    ).all()
    return [
        _StopRow(
            stop_id=sid,
            at=LatLng(lat=lat, lng=lng),
            service_s=svc or 0,
            cod_paise=cod or 0,
            done=status in DONE_STOP_STATUSES,
            arrival_s=arr,
            departure_s=dep,
            window_end_s=wend,
        )
        for sid, lat, lng, svc, cod, status, arr, dep, wend in rows
    ]


async def record_outcome(
    sessions: async_sessionmaker[AsyncSession],
    photos: PhotoStore,
    settings: Settings,
    trip: Trip,
    mark: StopMark,
    now: datetime,
) -> str:
    """Deliver (photo and cash as due) or fail the stop, through the driver app's action. With
    the trip's day (#133) it arrived and recorded at the plan's times (the action keeps them
    within the route's start and now), else now."""
    from app.driver import actions

    arrived = clock(trip.day, mark.arrive_s) if trip.day else now
    captured = clock(trip.day, mark.record_s) if trip.day else now
    reason = outcome_of(mark.stop_id)
    if reason is None:
        key = new_photo_key(trip.org_id, mark.stop_id)
        await photos.upload(key, _PHOTO.read_bytes())
        body = CompleteStopIn(
            client_action_id=uuid.uuid4(), outcome="delivered", photo_key=key,
            cod_collected_paise=mark.cod_paise or None, arrived_at=arrived, captured_at=captured,
            location=mark.at,
        )  # fmt: skip
    else:
        body = CompleteStopIn(
            client_action_id=uuid.uuid4(), outcome="failed", failure_reason=reason,
            arrived_at=arrived, captured_at=captured, location=mark.at,
        )  # fmt: skip
    try:
        async with sessions() as s, s.begin():
            await actions.complete_stop(
                s, org_id=trip.org_id, user_id=trip.user_id, driver_id=trip.driver_id,
                stop_id=mark.stop_id, body=body, now=now, photos=photos, settings=settings,
            )  # fmt: skip
    except AppError as e:  # e.g. someone recorded it from the console's side meanwhile
        return f"skipped ({e.code})"
    return body.outcome if reason is None else f"failed ({reason})"


async def end_route(sessions: async_sessionmaker[AsyncSession], trip: Trip, now: datetime) -> None:
    """End route, as the driver does back at the depot (#60): at the planned end (#133)."""
    from app.driver import actions

    at = clock(trip.day, trip.knots[-1].t_s) if trip.day and trip.knots else now
    body = CompleteRouteIn(client_action_id=uuid.uuid4(), completed_at=at, location=trip.path[-1])
    async with sessions() as s, s.begin():
        await actions.complete_route(
            s, org_id=trip.org_id, user_id=trip.user_id, driver_id=trip.driver_id,
            route_id=trip.route_id, body=body, now=now,
        )  # fmt: skip


async def visitor_round(
    sessions: async_sessionmaker[AsyncSession],
    publish: Callable[[uuid.UUID, LivePosition], Awaitable[object]],
    settings: Settings,
    now: datetime,
    report: Callable[[str], None],
) -> None:
    """Try the driver app (#146): end visitor sessions past their time, and put each visitor
    van on the road on Live Ops (at its last stop: visitors never send GPS). Never stops the
    vans."""
    try:
        if ended := await visitor.end_expired(sessions, settings, now):
            report(f"visitors: {ended} session(s) ended")
        async with sessions() as s, s.begin():
            org_id, positions = await visitor.van_positions(s, now)
        for pos in positions:
            await publish(org_id, pos)  # type: ignore[arg-type]
    except Exception as e:  # noqa: BLE001
        report(f"visitors: {type(e).__name__}: {str(e)[:200]}")


async def run_demo(
    sessions: async_sessionmaker[AsyncSession],
    publish: Callable[[uuid.UUID, LivePosition], Awaitable[object]],
    photos: PhotoStore,
    settings: Settings,
    *,
    featured_phone: str,
    routes: int | None = None,
    speed_kmh: float = SPEED_KMH,
    every_s: int = EVERY_S,
    poll_s: float = 60.0,
    rounds: int | None = None,
    max_pings: int | None = None,
    today: Callable[[], date] = lambda: datetime.now(IST).date(),
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
    report: Callable[[str], None] = print,
    on_road: Callable[[Trip], Awaitable[object]] | None = None,
) -> int:
    """Drive the demo's routes by the plan (`simulate-demo`, #121, #133): every `poll_s` it
    starts the routes whose planned start has come, each following the plan's times, so the
    day looks like the plan (no missed windows). Carries on through the day and after the
    nightly reset. `routes` caps the vans at once (None: every route). Runs until stopped;
    `rounds` (tests) stops choosing after that many rounds and waits for the trips. Returns
    how many trips it started."""
    busy: dict[uuid.UUID, asyncio.Task[None]] = {}
    started = 0

    async def drive(trip: Trip) -> None:
        async def stopped_at(mark: StopMark) -> None:
            what = await record_outcome(sessions, photos, settings, trip, mark, now())
            report(f"{trip.driver_name}: stop {mark.stop_id.hex[:8]} {what}")

        try:
            played = await follow(
                sessions, lambda pos: publish(trip.org_id, pos), trip, every_s=every_s, now=now,
                sleep=sleep, report=report, max_pings=max_pings,
                on_road=(lambda: on_road(trip)) if on_road else None, on_stop=stopped_at,
            )  # fmt: skip
            if played.finished:
                await end_route(sessions, trip, now())
                report(f"{trip.driver_name}: back at the depot, route ended")
        except Exception as e:  # noqa: BLE001 - one van's trouble (e.g. the nightly reset) mustn't stop the rest
            report(f"{trip.driver_name}: stopped: {type(e).__name__}: {str(e)[:200]}")

    n = 0
    while rounds is None or n < rounds:
        n += 1
        if settings.driver_demo_enabled:
            await visitor_round(sessions, publish, settings, now(), report)
        for rid in [rid for rid, t in busy.items() if t.done()]:
            del busy[rid]
        free = None if routes is None else routes - len(busy)
        if free is None or free > 0:
            day = today()
            try:
                async with sessions() as s, s.begin():
                    await republish_left(s, day=day, now=now(), report=report)
            except Exception as e:  # noqa: BLE001 - never stops the vans
                report(f"republish failed: {type(e).__name__}: {str(e)[:200]}")
            try:
                async with sessions() as s, s.begin():
                    trips = await choose_trips(
                        s, day=day, featured_phone=featured_phone, now_s=seconds_of(day, now()),
                        busy=set(busy), count=free, speed_kmh=speed_kmh,
                    )  # fmt: skip
            except SimulateError as e:
                report(f"waiting: {e}")
                trips = []
            for trip in trips:
                start = clock(day, trip.knots[0].t_s).astimezone(IST)
                report(
                    f"{trip.driver_name}: {trip.stops} stops ({sum(m.done for m in trip.marks)} "
                    f"done), planned start {start:%H:%M}"
                )
                busy[trip.route_id] = asyncio.create_task(drive(trip))
                started += 1
        if rounds is None or n < rounds:
            await sleep(poll_s)
    await asyncio.gather(*busy.values())
    return started
