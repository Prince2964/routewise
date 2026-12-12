"""`python -m app.cli seed-demo`: a ready-to-plan demo org.

Creates or refreshes "Demo Logistics" (slug demo-logistics): the Okhla depot, 10 vans, 10
drivers (one per van) and the 200 orders of the Delhi NCR benchmark dataset for a given date
(today in IST by default), with pins straight from the dataset (no geocoding). Idempotent:
running it again updates the same rows and replaces that date's demo orders and draft plans
(published plans are left alone). All names and phone numbers are invented.

`--reset` (#122, the public demo's nightly run) first deletes everything in the demo org except
its admin and Try the demo accounts, and puts its settings back (`reset_demo_org`).

`--publish` (#15) also optimizes and publishes the day's plan, like a dispatcher would, so the
driver app has routes: it replaces every earlier demo plan (published ones too) and makes sure
`FEATURED_DRIVER_PHONE` has a route. `--if-no-plan` does nothing when that day already has a
published demo plan, so routes a driver is part-way through survive (`pnpm dev:up` uses it).
"""

from __future__ import annotations

import hashlib
import math
import uuid
from collections.abc import Callable
from concurrent.futures import Executor
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from routewise_optimizer.bench import dataset as bench
from sqlalchemy import and_, delete, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.passwords import hash_password
from app.config import Settings
from app.db.models import (
    Address,
    Base,
    Depot,
    Driver,
    DriverAction,
    GpsPing,
    Job,
    Order,
    Org,
    Plan,
    Pod,
    Route,
    RouteStop,
    User,
    Vehicle,
)
from app.plans import demo_access

SLUG = "demo-logistics"
NAME = "Demo Logistics"
DEPOT_NAME = "Okhla Hub"
REF_PREFIX = "DEMO-"
# The practice plan (#20): a draft of the day's stops (the day plan's, as their own orders) that
# visitors optimize, edit and publish freely; it never reaches a driver, the simulator, Live
# Ops or Analytics, and every seed-demo run (the nightly reset) makes it again.
PRACTICE_PREFIX = "PRACTICE-"
PRACTICE_NAME = "Practice plan"
DRIVERS = [
    "Ravi Kumar", "Suresh Yadav", "Imran Khan", "Amit Sharma", "Deepak Singh",
    "Mohd. Arif", "Vikram Chauhan", "Sunil Rawat", "Pooja Verma", "Karan Mehta",
]  # fmt: skip
VAN_TYPES = ["Tata Ace Gold", "Mahindra Supro", "Ashok Leyland Dost+", "Tata Ace Gold",
             "Piaggio Ape e-Xtra (EV)"]  # fmt: skip
CUSTOMERS = ["Neha Gupta", "Rohit Malhotra", "Farhan Ali", "Priya Nair", "Gurpreet Kaur",
             "Anil Bansal", "Vikram Mehra", "Sunita Rao", "Rajesh Khanna", "Kavita Sharma",
             "Amitabh Sen", "Meena Iyer", "Sanjay Chauhan", "Divya Kapoor", "Harish Joshi"]  # fmt: skip
LANDMARKS = [None, "Near the metro station", "Opposite the park", "Behind the temple",
             "Next to the school gate", None, "Above the chemist", "Near the water tank"]  # fmt: skip
NOTES = {0: "Call before arriving", 3: "Leave with the security guard", 5: "Ring twice"}
# Suresh Yadav, the 2nd demo driver: --publish always gives him a route. (Ravi, the 1st, is the
# Play review login, which signs in with a fixed code and logs no code.)
FEATURED_DRIVER_PHONE = "+919000021002"

# --- Around the clock (#20, `--around-the-clock`, the public demo): so Live Ops has vans on the
# road at any hour, the day's 200 orders are split. The 10 day vans work staggered shifts from
# 05:05 to midnight (3 early, 4 through the day, 3 late: 2 to 5 on the road at any time), and 4
# night vans have the next date's plan from 00:00 to 04:50 (the 05:00 reset clears it). Each van
# serves one slice of the map, and each of its stops a 1-hour window spread over its shift, so
# it stays out the whole shift; the simulator follows the plan, so no window is missed.
DAY_SHIFT_S = 6 * 3600 + 45 * 60
DAY_STARTS_S = tuple(
    h * 3600 + m * 60
    for h, m in ((5, 5), (5, 5), (5, 5), (7, 30), (9, 45), (12, 0), (14, 15),
                 (17, 15), (17, 15), (17, 15))
)  # fmt: skip
NIGHT_SHIFT_S = 4 * 3600 + 40 * 60
NIGHT_STARTS_S = (0, 0, 10 * 60, 10 * 60)
NIGHT_DRIVERS = ["Rahul Bisht", "Nikhil Das", "Ajay Thakur", "Sameer Qureshi"]
NIGHT_ORDERS = 40  # every 5th stop around the depot: the night slices are far apart
SLOT_WINDOW_S = 3600
# The first window opens this long after the shift starts, the last this long before it ends
# (time to serve it and drive back to the depot).
SLOT_LEAD_S = 15 * 60
SLOT_TAIL_S = 40 * 60
# Which slice of the map (in bearing order) each van gets: vans whose shifts overlap get slices
# far apart, so none can take over another's on the way (it would, to save a van).
DAY_SLICES = (0, 2, 4, 6, 8, 1, 3, 5, 7, 9)
NIGHT_SLICES = (0, 2, 1, 3)


@dataclass(frozen=True)
class Slot:
    night: bool  # the next date's night plan, else the day plan
    van: int  # index into DAY_STARTS_S or NIGHT_STARTS_S
    window: tuple[int, int]


def _window(start_s: int, shift_s: int, j: int, n: int) -> tuple[int, int]:
    """The j-th of n 1-hour windows, their starts spread evenly over a shift, the last one
    `SLOT_TAIL_S` before its end; none ends after the shift. (The van serves a stop as soon as
    its window opens, so where the windows start is where the route is.)"""
    first, last = start_s + SLOT_LEAD_S, start_s + shift_s - SLOT_TAIL_S
    at = first + (last - first) * j // max(n - 1, 1)
    return at, min(at + SLOT_WINDOW_S, start_s + shift_s)


def clock_slots(data: dict[str, Any]) -> dict[str, Slot]:
    """Stop id -> its plan, van and window for the around-the-clock demo. Pure and fixed: every
    5th stop around the depot goes to the night, and each plan's stops are cut into slices by
    bearing from the depot (one per van: `DAY_SLICES`, `NIGHT_SLICES`); within a slice, windows
    follow the bearing, so a route
    sweeps. Slices far apart with 1-hour windows keep every van needed: the optimizer would
    otherwise fold a slice into a van whose shift overlaps (a van costs a day's km)."""
    depot = data["depot"]["location"]

    def bearing(st: dict[str, Any]) -> float:
        loc = st["location"]
        return math.atan2(loc["lng"] - depot["lng"], loc["lat"] - depot["lat"])

    around = sorted(data["stops"], key=lambda st: (bearing(st), st["id"]))
    every = len(around) // NIGHT_ORDERS
    nights = [st for i, st in enumerate(around) if i % every == 0][:NIGHT_ORDERS]
    night_ids = {st["id"] for st in nights}
    out: dict[str, Slot] = {}
    day = [st for st in around if st["id"] not in night_ids]
    for night, stops, starts, slices, shift_s in (
        (True, nights, NIGHT_STARTS_S, NIGHT_SLICES, NIGHT_SHIFT_S),
        (False, day, DAY_STARTS_S, DAY_SLICES, DAY_SHIFT_S),
    ):
        n = len(starts)
        for k, start_s in enumerate(starts):
            c = slices[k]
            part = stops[c * len(stops) // n : (c + 1) * len(stops) // n]
            for j, st in enumerate(part):
                out[st["id"]] = Slot(night, k, _window(start_s, shift_s, j, len(part)))
    return out


def driver_phone(i: int) -> str:
    return f"+91900002{1001 + i:04d}"


def night_registration(k: int) -> str:
    return f"DL-1DM-{1011 + k}"


def customer_phone(i: int) -> str:
    """Invented, like every demo number: +91 90000 30001 and up."""
    return f"+91900003{i + 1:04d}"


@dataclass
class DemoResult:
    org_slug: str
    admin_email: str
    created_org: bool
    vans: int
    drivers: int
    orders: int
    day: date
    practice_orders: int = 0


def _key(stop_id: str) -> str:
    return hashlib.sha256(f"demo|{stop_id}".encode()).hexdigest()


async def published_plan_on(s: AsyncSession, day: date) -> uuid.UUID | None:
    """The demo org's published plan for `day`, if it has one (`seed-demo --if-no-plan`)."""
    return await s.scalar(
        select(Plan.id)
        .join(Org, Org.id == Plan.org_id)
        .where(
            Org.slug == SLUG,
            Plan.plan_date == day,
            Plan.status == "published",
            demo_access.operational(Plan.demo_kind),
        )
        .limit(1)
    )


async def _delete_plans(s: AsyncSession, org_id: uuid.UUID, which) -> None:
    """Delete these plans (their routes go with them), and first the GPS pings (#17) recorded
    on those routes: they're demo data too, and they'd block deleting the routes."""
    plans = select(Plan.id).where(which)
    routes = select(Route.id).where(Route.org_id == org_id, Route.plan_id.in_(plans))
    await s.execute(delete(GpsPing).where(GpsPing.org_id == org_id, GpsPing.route_id.in_(routes)))
    await s.execute(delete(Plan).where(which))


async def seed_demo(
    s: AsyncSession,
    *,
    day: date,
    admin_email: str,
    password: str | None,
    replace_published: bool = False,
    dispatcher: tuple[str, str] | None = None,
    around_the_clock: bool = False,
) -> DemoResult:
    """Run as the owner role (bypasses RLS), inside one transaction. `replace_published` also
    deletes the demo org's published plans (with their proof of delivery: invented data only),
    so all 200 orders come back for `day`. `dispatcher` (email, password): the account "Try the
    demo" signs in as (#119), a `dispatcher`, so it can't change the org's settings or users.
    `around_the_clock` (#20): staggered day shifts, night vans and drivers, and the orders split
    between `day` and the next date's night (`clock_slots`); without it the night vans are
    inactive and the day is the benchmark's (every van 09:00-19:00)."""
    data = bench.load()
    org = await s.scalar(select(Org).where(Org.slug == SLUG))
    created = org is None
    if org is None:
        org = Org(name=NAME, slug=SLUG)
        s.add(org)
    org.is_demo = True  # demo login (#15) works only in a demo org
    await s.flush()

    admin = await s.scalar(select(User).where(User.org_id == org.id, User.email == admin_email))
    if admin is None:
        if password is None:
            raise ValueError("a new demo org needs an admin password (--password-stdin)")
        s.add(User(org_id=org.id, name="Demo Admin", role="org_admin", email=admin_email,
                   password_hash=hash_password(password)))  # fmt: skip
    elif password is not None:
        admin.password_hash, admin.is_active = hash_password(password), True
    if dispatcher is not None:
        await _demo_dispatcher(s, org.id, *dispatcher)

    loc = data["depot"]["location"]
    depot = await s.scalar(select(Depot).where(Depot.org_id == org.id, Depot.name == DEPOT_NAME))
    if depot is None:
        depot = Depot(org_id=org.id, name=DEPOT_NAME, location="")
        s.add(depot)
    depot.address, depot.pincode = data["depot"]["label"], "110020"
    depot.location = f"SRID=4326;POINT({loc['lng']} {loc['lat']})"
    await s.flush()

    vans: list[Vehicle] = []
    for i, v in enumerate(data["vehicles"]):
        reg = f"DL-1DM-{1001 + i}"
        van = await s.scalar(
            select(Vehicle).where(Vehicle.org_id == org.id, Vehicle.registration_number == reg)
        )
        if van is None:
            van = Vehicle(org_id=org.id, registration_number=reg, capacity=0)
            s.add(van)
        van.name, van.vehicle_type = v["name"], VAN_TYPES[i % len(VAN_TYPES)]
        van.capacity, van.depot_id, van.is_active = v["capacity"], depot.id, True
        van.shift_start_s, van.shift_end_s = (
            (DAY_STARTS_S[i], DAY_STARTS_S[i] + DAY_SHIFT_S) if around_the_clock else v["shift"]
        )
        vans.append(van)
    for k, start_s in enumerate(NIGHT_STARTS_S):
        reg = night_registration(k)
        van = await s.scalar(
            select(Vehicle).where(Vehicle.org_id == org.id, Vehicle.registration_number == reg)
        )
        if van is None:
            if not around_the_clock:
                continue
            van = Vehicle(org_id=org.id, registration_number=reg, capacity=0)
            s.add(van)
        van.name, van.vehicle_type = f"Night van {k + 1}", VAN_TYPES[k % len(VAN_TYPES)]
        van.capacity, van.depot_id, van.is_active = 200, depot.id, around_the_clock
        van.shift_start_s, van.shift_end_s = start_s, start_s + NIGHT_SHIFT_S
        if around_the_clock:
            vans.append(van)
    await s.flush()

    names = DRIVERS[: len(data["vehicles"])] + (NIGHT_DRIVERS if around_the_clock else [])
    for i, name in enumerate(names):
        phone = driver_phone(i)
        user = await s.scalar(
            select(User).where(User.org_id == org.id, User.phone == phone, User.role == "driver")
        )
        if user is None:
            user = User(org_id=org.id, name=name, role="driver", phone=phone)
            s.add(user)
            await s.flush()
        user.is_active = True
        driver = await s.scalar(
            select(Driver).where(Driver.org_id == org.id, Driver.user_id == user.id)
        )
        if driver is None:
            driver = Driver(org_id=org.id, user_id=user.id, name=name, phone=phone)
            s.add(driver)
        driver.is_active, driver.default_vehicle_id = True, vans[i].id
        await s.flush()

    # The demo orders move to this day. References are unique per org, so the set from an
    # earlier run (any day) is replaced, with this day's plans and any plan holding demo
    # orders. Published plans and their orders stay; those references are skipped below.
    demo_orders = (Order.org_id == org.id) & Order.external_ref.like(f"{REF_PREFIX}%")
    if replace_published:
        await s.execute(delete(DriverAction).where(DriverAction.org_id == org.id))
        await s.execute(delete(Pod).where(Pod.org_id == org.id))
        await _delete_plans(s, org.id, Plan.org_id == org.id)
        await s.execute(delete(Order).where(demo_orders))
    holding = select(Order.plan_id).where(demo_orders, Order.plan_id.is_not(None))
    await _delete_plans(
        s,
        org.id,
        and_(
            Plan.org_id == org.id,
            Plan.status != "published",
            or_(Plan.plan_date == day, Plan.id.in_(holding)),
        ),
    )
    await s.execute(
        delete(Order).where(
            demo_orders,
            Order.status.in_(("pending", "planned")),
            Order.plan_id.is_(None),  # orders on a published plan stay
        )
    )
    kept = set(await s.scalars(select(Order.external_ref).where(demo_orders)))
    addresses = {
        a.address_key: a for a in await s.scalars(select(Address).where(Address.org_id == org.id))
    }
    slots = clock_slots(data) if around_the_clock else {}
    added = 0
    for i, stop in enumerate(data["stops"]):
        key = _key(stop["id"])
        a = addresses.get(key)
        if a is None:
            a = Address(org_id=org.id, raw_text="", address_key=key)
            s.add(a)
            addresses[key] = a
        a.raw_text = f"House {i + 1}, {stop['label']}, Delhi NCR"
        a.landmark = LANDMARKS[i % len(LANDMARKS)]
        a.normalized_text = a.raw_text.lower()
        a.location = f"SRID=4326;POINT({stop['location']['lng']} {stop['location']['lat']})"
        a.geocode_status, a.geocode_provider, a.geocode_confidence = "ok", "benchmark", 1.0
        a.geocode_reason = None
        await s.flush()
        ref = f"{REF_PREFIX}{stop['id']}"
        if ref in kept:
            continue
        window = stop.get("timeWindow")
        on = day
        if (slot := slots.get(stop["id"])) is not None:
            window, on = slot.window, day + timedelta(days=1) if slot.night else day
        added += 1
        s.add(
            Order(
                org_id=org.id, external_ref=ref,
                customer_name=CUSTOMERS[i % len(CUSTOMERS)], customer_phone=customer_phone(i),
                notes=NOTES.get(i % 7), address_id=a.id, delivery_date=on,
                demand=stop["demand"], service_time_s=stop.get("serviceTimeSeconds", 0),
                time_window_start_s=window[0] if window else None,
                time_window_end_s=window[1] if window else None,
                cod_amount_paise=(i % 4) * 45000, status="pending",
            )
        )  # fmt: skip
    await s.flush()
    day_vans = vans[: len(data["vehicles"])]
    practice = await _practice_plan(s, org.id, depot.id, day, data, slots, addresses, day_vans)
    return DemoResult(SLUG, admin_email, created, len(vans), len(names), added, day, practice)


async def _practice_plan(
    s: AsyncSession,
    org_id: uuid.UUID,
    depot_id: uuid.UUID,
    day: date,
    data: dict[str, Any],
    slots: dict[str, Slot],
    addresses: dict[str, Address],
    day_vans: list[Vehicle],
) -> int:
    """Replace the practice plan: a draft for `day` with the day vans and its own copy of the
    day's stops (same windows), not optimized yet. Returns its number of orders."""
    await _delete_plans(s, org_id, (Plan.org_id == org_id) & (Plan.demo_kind == "practice"))
    await s.execute(
        delete(Order).where(Order.org_id == org_id, Order.external_ref.like(f"{PRACTICE_PREFIX}%"))
    )
    plan = Plan(
        org_id=org_id, depot_id=depot_id, plan_date=day, name=PRACTICE_NAME,
        demo_kind="practice", vehicle_ids=[str(v.id) for v in day_vans],
    )  # fmt: skip
    s.add(plan)
    await s.flush()
    n = 0
    for i, stop in enumerate(data["stops"]):
        slot = slots.get(stop["id"])
        if slot is not None and slot.night:
            continue
        window = slot.window if slot is not None else stop.get("timeWindow")
        n += 1
        s.add(
            Order(
                org_id=org_id, external_ref=f"{PRACTICE_PREFIX}{stop['id']}", plan_id=plan.id,
                customer_name=CUSTOMERS[i % len(CUSTOMERS)], customer_phone=customer_phone(i),
                notes=NOTES.get(i % 7), address_id=addresses[_key(stop["id"])].id,
                delivery_date=day, demand=stop["demand"],
                service_time_s=stop.get("serviceTimeSeconds", 0),
                time_window_start_s=window[0] if window else None,
                time_window_end_s=window[1] if window else None,
                cod_amount_paise=(i % 4) * 45000, status="pending",
            )
        )  # fmt: skip
    await s.flush()
    return n


async def _demo_dispatcher(s: AsyncSession, org_id: uuid.UUID, email: str, password: str) -> None:
    """Create or refresh the Try the demo account (#119): always a dispatcher, always active,
    always this password (the deploy's `.env` is the source)."""
    user = await s.scalar(select(User).where(User.org_id == org_id, User.email == email))
    if user is None:
        user = User(org_id=org_id, name="Demo Dispatcher", role="dispatcher", email=email)
        s.add(user)
    user.role, user.is_active = "dispatcher", True
    user.password_hash = hash_password(password)
    await s.flush()


@dataclass
class Reset:
    org_id: uuid.UUID
    rows: int
    users_removed: int


# Org columns a visitor can change on Settings; the reset puts them back to their defaults.
_KEEP_ORG_COLUMNS = {"id", "name", "slug", "is_demo", "created_at", "updated_at"}


async def reset_demo_org(s: AsyncSession, *, keep_emails: set[str]) -> Reset | None:
    """The public demo's nightly reset (#122): delete every row of the demo org (whatever
    visitors added, imported, planned or changed) except its users with `keep_emails`, and put
    its settings back to their defaults. The org itself stays, so its id (and photo prefix)
    doesn't change. Run as the owner role (bypasses RLS), then `seed_demo` in the same
    transaction. Refuses an org that isn't a demo org; None when there's none yet.

    Every table with an `org_id` is cleared, dependents first, so a table added later is
    covered without a change here. The kept users' sessions (refresh tokens) go too."""
    org = await s.scalar(select(Org).where(Org.slug == SLUG).with_for_update())
    if org is None:
        return None
    if not org.is_demo:
        raise ValueError(f"{SLUG} isn't a demo org: refusing to reset it")
    rows = 0
    tenant = [t for t in Base.metadata.sorted_tables if "org_id" in t.c and t.name != "users"]
    for table in reversed(tenant):
        rows += (await s.execute(delete(table).where(table.c.org_id == org.id))).rowcount
    gone = await s.execute(
        delete(User).where(User.org_id == org.id, ~func.coalesce(User.email, "").in_(keep_emails))
    )
    defaults = [
        c.name
        for c in Org.__table__.columns
        if c.name not in _KEEP_ORG_COLUMNS and c.server_default is not None
    ]
    await s.execute(
        text(f"UPDATE orgs SET {', '.join(f'{c} = DEFAULT' for c in defaults)} WHERE id = :id"),
        {"id": org.id},
    )
    await s.flush()
    return Reset(org.id, rows, gone.rowcount)


@dataclass
class PublishedDemo:
    plan_id: uuid.UUID
    routes: int
    served: int
    featured_driver: str
    featured_stops: int


async def publish_demo_plan(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    day: date,
    admin_email: str,
    now: Callable[[], datetime],
    pool: Executor | None = None,
    osrm_fetch: Callable[..., Any] | None = None,
    time_limit: float | None = None,
    vans: list[str] | None = None,
    name: str = "Demo day",
    featured: bool = True,
) -> PublishedDemo:
    """What a dispatcher does: a plan for `day` at the demo depot, the real optimize job (each
    route gets its van's default driver), then publish, accepting warnings. Run after
    `seed_demo(replace_published=True)` has committed. `vans`: registrations to plan with
    (None: every active van); `featured`: make sure `FEATURED_DRIVER_PHONE` has a route."""
    from app.plans import publish, runner

    async with sessions() as s, s.begin():
        org = await s.scalar(select(Org).where(Org.slug == SLUG))
        if org is None:
            raise ValueError("no demo org; run seed-demo first")
        admin = await s.scalar(select(User).where(User.org_id == org.id, User.email == admin_email))
        depot = await s.scalar(
            select(Depot).where(Depot.org_id == org.id, Depot.name == DEPOT_NAME)
        )
        assert admin is not None and depot is not None
        plan = Plan(org_id=org.id, depot_id=depot.id, plan_date=day, name=name, demo_kind="live")
        if vans is not None:
            ids = await s.scalars(
                select(Vehicle.id).where(
                    Vehicle.org_id == org.id, Vehicle.registration_number.in_(vans)
                )
            )
            plan.vehicle_ids = [str(i) for i in ids]
        s.add(plan)
        await s.flush()
        await runner.sync_orders(s, plan)
        job = Job(org_id=org.id, kind="optimize_plan", plan_id=plan.id, created_by=admin.id,
                  status="queued")  # fmt: skip
        s.add(job)
        plan.status = "optimizing"
        await s.flush()
        org_id, admin_id, plan_id, job_id = org.id, admin.id, plan.id, job.id

    await runner.run_optimize(sessions, settings, org_id, job_id, now=now, pool=pool,
                              osrm_fetch=osrm_fetch, time_limit=time_limit)  # fmt: skip

    async with sessions() as s, s.begin():
        job = await s.scalar(select(Job).where(Job.id == job_id))
        assert job is not None
        if job.status != "done":
            raise ValueError(f"the demo plan didn't optimize: {job.error or job.status}")
        plan = await s.scalar(select(Plan).where(Plan.id == plan_id).with_for_update())
        assert plan is not None
        featured_driver = await s.scalar(
            select(Driver).where(Driver.org_id == org_id, Driver.phone == FEATURED_DRIVER_PHONE)
        )
        assert featured_driver is not None
        stops = (
            select(func.count())
            .where(RouteStop.org_id == Route.org_id, RouteStop.route_id == Route.id)
            .scalar_subquery()
        )
        routes = list(
            await s.execute(
                select(Route, stops.label("n"))
                .where(Route.org_id == org_id, Route.plan_id == plan_id)
                .order_by(Route.planned_start_s, Route.id)
            )
        )
        used = [(r, n) for r, n in routes if n > 0]
        if not used:
            raise ValueError("the demo plan has no routes with stops")
        if not featured:
            await publish.publish(s, plan, admin_id, now(), accept_violations=True)
            return PublishedDemo(plan_id, len(used), sum(n for _r, n in used), "", 0)
        if not any(r.driver_id == featured_driver.id for r, _n in used):
            # The optimizer didn't use his van: he takes over the longest route.
            mine = next((r for r, _n in routes if r.driver_id == featured_driver.id), None)
            if mine is not None:
                mine.driver_id = None
            longest = max(used, key=lambda rn: rn[1])[0]
            longest.driver_id = featured_driver.id
            await s.flush()
        await publish.publish(s, plan, admin_id, now(), accept_violations=True)
        mine_n = next(n for r, n in used if r.driver_id == featured_driver.id)
        return PublishedDemo(
            plan_id, len(used), sum(n for _r, n in used), featured_driver.name, mine_n
        )
