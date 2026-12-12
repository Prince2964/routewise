"""Analytics (#19): what happened on published plans over a date range.

Every number comes from the routes of **published** plans whose plan date is in the range (the
plan date, not when things happened, so a day's numbers stay with that day). Filters: depot
(the plan's), driver and vehicle (the route's).

- **Planned km:** `routes.planned_distance_m`, as published (after manual edits).
- **Actual km:** from the phone's GPS pings linked to the route (`gps_pings.route_id`, set only
  once the route has started), summed leg by leg in order of time. A leg counts only when it is
  at least `MOVED_M` long (the driver app's own "moved" threshold: pings while moving are always
  that far apart, so shorter legs are a parked phone's jitter), when it doesn't imply more than
  `MAX_SPEED_MPS` (a GPS jump) and when both fixes are at most `MAX_ACCURACY_M` off. Routes
  without pings have no actual km; "tracked planned km" is the planned km of the routes that do,
  so planned vs actual compares the same routes.
- **On time:** a delivered stop with a time window is on time when the driver arrived (or, if
  they didn't mark arriving, delivered) no later than the window's end plus the org's
  `late_grace_minutes`, the planner's own "grace" (#14). Early is on time. Stops without a window
  and failed stops don't count either way.
- **Km saved:** the plan's total km vs the nearest-neighbour baseline on the same problem
  (#13; the benchmark's baseline), per plan as the planner works it out (`plans.savings`), but
  like for like: only plans that served exactly as many stops as the baseline count towards
  km. A plan that served more is counted in `extra_stops` instead (its km cover stops the
  baseline left out, so comparing them would show a "loss"); one that served fewer counts
  nowhere. It is a plan-level number, so it isn't given when filtering by driver or vehicle.

No personal data: drivers are named, customers never appear.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.plans import savings  # the planner's own "km saved" (#13)
from app.db.models import Org, Plan

MOVED_M = 50  # = MOVED_M in apps/driver/src/tracking/policy.ts
MAX_SPEED_MPS = 50  # 180 km/h: anything faster between two fixes is a GPS jump
MAX_ACCURACY_M = 100
MAX_DAYS = 366


@dataclass
class Counts:
    routes: int = 0
    planned_distance_m: int = 0
    tracked_routes: int = 0
    tracked_planned_distance_m: int = 0
    actual_distance_m: int = 0
    stops: int = 0
    delivered: int = 0
    failed: int = 0
    not_attempted: int = 0
    on_time_eligible: int = 0
    on_time: int = 0

    def add_route(self, r: RouteRow) -> None:
        self.routes += 1
        self.planned_distance_m += r.planned_distance_m
        if r.actual_distance_m is not None:
            self.tracked_routes += 1
            self.tracked_planned_distance_m += r.planned_distance_m
            self.actual_distance_m += r.actual_distance_m
        self.stops += r.stops
        self.delivered += r.delivered
        self.failed += r.failed
        self.not_attempted += r.not_attempted
        self.on_time_eligible += r.on_time_eligible
        self.on_time += r.on_time


@dataclass
class RouteRow:
    id: uuid.UUID
    plan_id: uuid.UUID
    plan_date: date
    driver_id: uuid.UUID | None
    driver_name: str | None
    planned_distance_m: int
    actual_distance_m: int | None = None
    stops: int = 0
    delivered: int = 0
    failed: int = 0
    not_attempted: int = 0
    on_time_eligible: int = 0
    on_time: int = 0


@dataclass
class Saved:
    """Km saved vs the nearest-neighbour baseline, summed over plans."""

    plans: int = 0
    baseline_distance_m: int = 0
    distance_m: int = 0
    rupees_paise: int = 0  # km saved x cost per km, plus vans saved x cost per van-day
    extra_plans: int = 0  # plans that served more stops than the baseline (not in the km)
    extra_stops: int = 0  # how many more, over those plans


@dataclass
class Report:
    totals: Counts
    daily: dict[date, Counts]
    daily_saved: dict[date, Saved] | None
    saved: Saved | None
    drivers: dict[uuid.UUID | None, tuple[str | None, Counts]]
    failure_reasons: dict[str, int]
    timezone: str


_ROUTES = """
SELECT r.id, r.plan_id, p.plan_date, r.driver_id, d.name, r.planned_distance_m
FROM routes r
JOIN plans p ON p.org_id = r.org_id AND p.id = r.plan_id
LEFT JOIN drivers d ON d.org_id = r.org_id AND d.id = r.driver_id
WHERE r.org_id = :org AND p.status = 'published' AND p.plan_date BETWEEN :start AND :end
  AND COALESCE(p.demo_kind, '') NOT IN ('practice', 'visitor')
  AND (CAST(:depot AS uuid) IS NULL OR p.depot_id = :depot)
  AND (CAST(:driver AS uuid) IS NULL OR r.driver_id = :driver)
  AND (CAST(:vehicle AS uuid) IS NULL OR r.vehicle_id = :vehicle)
"""

_STOPS = """
SELECT rs.route_id,
  count(*),
  count(*) FILTER (WHERE rs.status = 'delivered'),
  count(*) FILTER (WHERE rs.status = 'failed'),
  count(*) FILTER (WHERE rs.status = 'not_attempted'),
  count(*) FILTER (WHERE rs.status = 'delivered' AND o.time_window_end_s IS NOT NULL
                   AND pd.id IS NOT NULL),
  count(*) FILTER (WHERE rs.status = 'delivered' AND o.time_window_end_s IS NOT NULL
                   AND pd.id IS NOT NULL
                   AND extract(epoch FROM (coalesce(pd.arrived_at, pd.captured_at)
                                           AT TIME ZONE :tz) - p.plan_date::timestamp)
                       <= o.time_window_end_s + :grace_s)
FROM route_stops rs
JOIN routes r ON r.org_id = rs.org_id AND r.id = rs.route_id
JOIN plans p ON p.org_id = r.org_id AND p.id = r.plan_id
JOIN orders o ON o.org_id = rs.org_id AND o.id = rs.order_id
LEFT JOIN pod pd ON pd.org_id = rs.org_id AND pd.route_stop_id = rs.id
WHERE rs.org_id = :org AND rs.route_id IN :routes
GROUP BY rs.route_id
"""

_FAILURES = """
SELECT rs.failure_reason, count(*)
FROM route_stops rs
WHERE rs.org_id = :org AND rs.route_id IN :routes AND rs.status = 'failed'
  AND rs.failure_reason IS NOT NULL
GROUP BY rs.failure_reason
"""

# The time bounds let Timescale skip chunks outside the range (pings of a day's route fall on
# that day, give or take a late night and the time zone).
_GPS = """
WITH fixes AS (
  SELECT g.route_id, g.time, g.location,
         lag(g.location) OVER w AS prev_location,
         lag(g.time) OVER w AS prev_time
  FROM gps_pings g
  WHERE g.org_id = :org AND g.route_id IN :routes
    AND g.time >= :t0 AND g.time < :t1
    AND (g.accuracy_m IS NULL OR g.accuracy_m <= :max_acc)
  WINDOW w AS (PARTITION BY g.route_id ORDER BY g.time)
), legs AS (
  SELECT route_id, ST_Distance(prev_location, location) AS d,
         extract(epoch FROM time - prev_time) AS dt
  FROM fixes WHERE prev_location IS NOT NULL
)
SELECT route_id, coalesce(sum(d) FILTER (WHERE d >= :moved AND d <= :max_speed * dt), 0)
FROM legs GROUP BY route_id
"""

_PLANS = """
SELECT p.id, p.plan_date,
  (SELECT count(*) FROM route_stops rs JOIN routes r ON r.org_id = rs.org_id AND r.id = rs.route_id
   WHERE rs.org_id = p.org_id AND r.plan_id = p.id),
  (SELECT count(*) FROM routes r WHERE r.org_id = p.org_id AND r.plan_id = p.id)
FROM plans p
WHERE p.org_id = :org AND p.status = 'published' AND p.plan_date BETWEEN :start AND :end
  AND COALESCE(p.demo_kind, '') NOT IN ('practice', 'visitor')
  AND (CAST(:depot AS uuid) IS NULL OR p.depot_id = :depot)
"""


def _in(sql: str) -> object:
    return text(sql).bindparams(bindparam("routes", expanding=True))


async def report(
    s: AsyncSession,
    org_id: uuid.UUID,
    start: date,
    end: date,
    *,
    depot_id: uuid.UUID | None = None,
    driver_id: uuid.UUID | None = None,
    vehicle_id: uuid.UUID | None = None,
) -> Report:
    org = await s.get(Org, org_id)
    assert org is not None
    tz, grace_s = org.timezone, org.late_grace_minutes * 60
    scope = {"org": org_id, "start": start, "end": end, "depot": depot_id}
    rows = (
        await s.execute(text(_ROUTES), {**scope, "driver": driver_id, "vehicle": vehicle_id})
    ).all()
    routes = {r[0]: RouteRow(r[0], r[1], r[2], r[3], r[4], r[5]) for r in rows}

    failure_reasons: dict[str, int] = {}
    if routes:
        ids = list(routes)
        base = {"org": org_id, "routes": ids}
        for rid, *n in await s.execute(_in(_STOPS), {**base, "tz": tz, "grace_s": grace_s}):
            r = routes[rid]
            r.stops, r.delivered, r.failed, r.not_attempted, r.on_time_eligible, r.on_time = n
        failure_reasons = {r: n for r, n in await s.execute(_in(_FAILURES), base)}
        gps = {
            **base, "t0": _midnight_utc(start, tz, -1), "t1": _midnight_utc(end, tz, 2),
            "max_acc": MAX_ACCURACY_M, "moved": MOVED_M, "max_speed": MAX_SPEED_MPS,
        }  # fmt: skip
        for rid, metres in await s.execute(_in(_GPS), gps):
            routes[rid].actual_distance_m = round(metres)

    totals, daily = Counts(), defaultdict(Counts)
    drivers: dict[uuid.UUID | None, tuple[str | None, Counts]] = {}
    for r in sorted(routes.values(), key=lambda r: r.plan_date):
        totals.add_route(r)
        daily[r.plan_date].add_route(r)
        drivers.setdefault(r.driver_id, (r.driver_name, Counts()))[1].add_route(r)

    saved = daily_saved = None
    if driver_id is None and vehicle_id is None:
        saved, daily_saved = Saved(), defaultdict(Saved)
        for pid, day, served, vans in await s.execute(text(_PLANS), scope):
            plan = await s.get(Plan, pid)
            got = savings(plan, served, vans, org.cost_per_km_paise, org.cost_per_vehicle_day_paise)
            if got is None:
                continue
            if got.extra_stops > 0:
                for acc in (saved, daily_saved[day]):
                    acc.extra_plans += 1
                    acc.extra_stops += got.extra_stops
                continue
            for acc in (saved, daily_saved[day]):
                acc.plans += 1
                acc.baseline_distance_m += got.baseline_distance_m
                acc.distance_m += got.distance_m
                acc.rupees_paise += got.rupees_paise
        daily_saved = dict(daily_saved)

    return Report(
        totals=totals, daily=dict(daily), daily_saved=daily_saved, saved=saved, drivers=drivers,
        failure_reasons=failure_reasons, timezone=tz,
    )  # fmt: skip


def _midnight_utc(day: date, tz: str, plus_days: int) -> datetime:
    return datetime.combine(day + timedelta(days=plus_days), time(), tzinfo=ZoneInfo(tz))
