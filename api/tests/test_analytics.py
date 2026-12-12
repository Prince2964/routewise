"""GET /v1/analytics (#19): each metric from fixture data (see app/analytics.py for the rules).

Two days in one org: day 1 has a published plan with two routes (one tracked by GPS), day 2 a
published plan at another depot and a draft (ignored). Another org has a plan on day 1 too, and
must never show."""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from tests.apienv import Env, People, error_code, seed
from tests.test_driver_today import driver_of

pytestmark = pytest.mark.integration

IST = ZoneInfo("Asia/Kolkata")
BEFORE, D0, D1, D2 = date(2026, 11, 8), date(2026, 11, 9), date(2026, 11, 10), date(2026, 11, 11)
URL = "/v1/analytics"


def at(day: date, hh: int, mm: int, ss: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hh, mm, ss, tzinfo=IST)


@dataclass
class Fixture:
    depot: uuid.UUID
    other_depot: uuid.UUID
    ravi: uuid.UUID
    amit: uuid.UUID
    van1: uuid.UUID
    van2: uuid.UUID
    r1: uuid.UUID
    r2: uuid.UUID
    r3: uuid.UUID


class Rows:
    def __init__(self, env: Env, org: uuid.UUID) -> None:
        self.db, self.org = env.db, org
        self.device = f"phone-{uuid.uuid4().hex[:12]}"  # tests share one database

    def one(self, sql: str, *args: object) -> uuid.UUID:
        return self.db.execute(sql, (self.org, *args)).fetchone()[0]

    def depot(self) -> uuid.UUID:
        return self.one(
            "INSERT INTO depots (org_id, name, location) "
            "VALUES (%s, 'Hub', 'SRID=4326;POINT(77.27 28.54)') RETURNING id"
        )

    def van(self, depot: uuid.UUID) -> uuid.UUID:
        return self.one(
            "INSERT INTO vehicles (org_id, name, capacity, depot_id) VALUES (%s, 'Van', 100, %s) "
            "RETURNING id",
            depot,
        )

    def plan(self, depot: uuid.UUID, day: date, status: str = "published", **cols) -> uuid.UUID:
        names = "".join(f", {k}" for k in cols)
        marks = "".join(", %s" for _ in cols)
        return self.one(
            f"INSERT INTO plans (org_id, depot_id, plan_date, status{names}) "
            f"VALUES (%s, %s, %s, %s{marks}) RETURNING id",
            depot, day, status, *cols.values(),
        )  # fmt: skip

    def route(self, plan, van, driver, planned_m: int) -> uuid.UUID:
        return self.one(
            "INSERT INTO routes (org_id, plan_id, vehicle_id, driver_id, planned_distance_m, "
            "status) VALUES (%s, %s, %s, %s, %s, 'completed') RETURNING id",
            plan, van, driver, planned_m,
        )  # fmt: skip

    def stop(
        self, route, seq: int, status: str, *, window=None, arrived=None, captured=None,
        reason=None,
    ) -> uuid.UUID:  # fmt: skip
        address = self.one(
            "INSERT INTO addresses (org_id, raw_text) VALUES (%s, 'A-1, Saket') RETURNING id"
        )
        ws, we = window or (None, None)
        order = self.one(
            "INSERT INTO orders (org_id, external_ref, address_id, delivery_date, "
            "time_window_start_s, time_window_end_s, status) "
            "VALUES (%s, %s, %s, %s, %s, %s, 'assigned') RETURNING id",
            f"A-{uuid.uuid4().hex[:8]}", address, D1, ws, we,
        )  # fmt: skip
        stop = self.one(
            "INSERT INTO route_stops (org_id, route_id, order_id, sequence, status, "
            "failure_reason) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            route, order, seq, status, reason,
        )  # fmt: skip
        if status in ("delivered", "failed"):
            self.one(
                "INSERT INTO pod (org_id, route_stop_id, outcome, captured_at, arrived_at, "
                "code_status, failure_reason) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                stop, status, captured or at(D1, 12, 0), arrived,
                "not_sent" if status == "delivered" else None, reason,
            )  # fmt: skip
        return stop

    def ping(self, route, driver, when: datetime, lat: float, lng: float = 77.2, acc=8.0):
        self.db.execute(
            "INSERT INTO gps_pings (org_id, device_id, time, driver_id, route_id, location, "
            "accuracy_m) VALUES (%s, %s, %s, %s, %s, "
            "ST_SetSRID(ST_MakePoint(%s, %s), 4326), %s)",
            (self.org, self.device, when, driver, route, lng, lat, acc),
        )


NINE_TO_TEN = (9 * 3600, 10 * 3600)


def build(env: Env, people: People) -> Fixture:
    db = Rows(env, people.org_id)
    ravi = driver_of(env, people)
    amit = db.one("INSERT INTO drivers (org_id, name) VALUES (%s, 'Amit') RETURNING id")
    depot, other = db.depot(), db.depot()
    van1, van2, van3 = db.van(depot), db.van(depot), db.van(other)

    # Day 1: 40 km planned vs a 50 km nearest-neighbour baseline that served the same 7 stops.
    p1 = db.plan(depot, D1, total_distance_m=40_000, baseline_distance_m=50_000,
                 baseline_served=7, baseline_vehicles=2)  # fmt: skip
    r1 = db.route(p1, van1, ravi, 20_000)
    db.stop(r1, 1, "delivered", window=NINE_TO_TEN, arrived=at(D1, 9, 30), captured=at(D1, 9, 35))
    db.stop(r1, 2, "delivered", window=NINE_TO_TEN, captured=at(D1, 10, 4))  # in the 5 min grace
    db.stop(r1, 3, "delivered", window=NINE_TO_TEN, arrived=at(D1, 10, 6))  # late
    db.stop(r1, 4, "failed", reason="refused")
    r2 = db.route(p1, van2, amit, 20_000)
    db.stop(r2, 1, "delivered")  # no window: neither on time nor late
    db.stop(r2, 2, "not_attempted")
    db.stop(r2, 3, "failed", reason="customer_not_available")

    # Day 2: a published plan at the other depot (no baseline), and a draft that doesn't count.
    p2 = db.plan(other, D2)
    r3 = db.route(p2, van3, ravi, 5_000)
    draft = db.plan(depot, D2, status="draft")
    db.route(draft, van1, ravi, 99_000)
    # Outside the range.
    db.route(db.plan(depot, BEFORE), van2, amit, 77_000)

    # R1's GPS: 4 legs north of ~111 m each while moving, then parked jitter, a GPS jump out and
    # back, and a fix too inaccurate to use.
    for i in range(5):
        db.ping(r1, ravi, at(D1, 9, 0, i * 10), 28.600 + i * 0.001)
    for i, d in enumerate((0.00005, -0.00008, 0.00003)):  # ~5-9 m around the last point
        db.ping(r1, ravi, at(D1, 9, 1 + i, 30), 28.604 + d)
    db.ping(r1, ravi, at(D1, 9, 4, 40), 28.650)  # 5 km in 10 s
    db.ping(r1, ravi, at(D1, 9, 4, 50), 28.604)
    db.ping(r1, ravi, at(D1, 9, 5, 0), 28.700, acc=500.0)
    env.db.commit()
    return Fixture(depot, other, ravi, amit, van1, van2, r1, r2, r3)


def four_legs(env: Env) -> int:
    """What 4 legs of 0.001° of latitude measure, as PostGIS measures them."""
    (m,) = env.db.execute(
        "SELECT ST_Distance('SRID=4326;POINT(77.2 28.600)'::geography, "
        "'SRID=4326;POINT(77.2 28.604)'::geography)"
    ).fetchone()
    return round(m)


@pytest.fixture
def data(env, people) -> Fixture:
    # Another org's published plan the same day: must never count.
    other = seed(env.db)
    db = Rows(env, other.org_id)
    depot = db.depot()
    p = db.plan(depot, D1, total_distance_m=1, baseline_distance_m=9_000, baseline_served=0)
    r = db.route(p, db.van(depot), driver_of(env, other), 123_000)
    db.stop(r, 1, "delivered")
    env.db.commit()
    return build(env, people)


@pytest.fixture
def ops(env, people) -> str:
    return env.tokens(people.dispatcher)["accessToken"]


def get(env: Env, token: str, **params):
    q = "&".join(f"{k}={v}" for k, v in {"start": D0, "end": D2, **params}.items())
    return env.get(f"{URL}?{q}", token)


def test_totals_count_each_metric(env, data, ops) -> None:
    res = get(env, ops)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["timezone"] == "Asia/Kolkata"
    assert body["totals"] == {
        "routes": 3, "plannedDistanceM": 45_000,
        "trackedRoutes": 1, "trackedPlannedDistanceM": 20_000, "actualDistanceM": four_legs(env),
        "stops": 7, "delivered": 4, "failed": 2, "notAttempted": 1,
        "onTimeEligible": 3, "onTime": 2,
    }  # fmt: skip
    # Day 1's plan only (day 2's has no baseline): 10 km saved, at the default ₹8/km.
    assert body["savings"] == {
        "plans": 1, "baselineDistanceM": 50_000, "distanceM": 10_000, "rupeesPaise": 8_000,
        "extraPlans": 0, "extraStops": 0,
    }  # fmt: skip
    assert sorted(body["failureReasons"], key=lambda f: f["reason"]) == [
        {"reason": "customer_not_available", "count": 1},
        {"reason": "refused", "count": 1},
    ]


def test_km_saved_is_like_for_like(env, people, ops) -> None:
    """A plan that served more stops than the baseline drove more km for more work: it is
    left out of the km and counted as extra stops instead (#139's tight windows made the demo
    show -116%). One that served fewer counts nowhere."""
    db = Rows(env, people.org_id)
    ravi = driver_of(env, people)
    depot = db.depot()
    same = db.plan(depot, D1, total_distance_m=40_000, baseline_distance_m=50_000,
                   baseline_served=2)  # fmt: skip
    more = db.plan(depot, D1, total_distance_m=90_000, baseline_distance_m=30_000,
                   baseline_served=1)  # fmt: skip
    fewer = db.plan(depot, D1, total_distance_m=10_000, baseline_distance_m=60_000,
                    baseline_served=3)  # fmt: skip
    for plan in (same, more, fewer):
        r = db.route(plan, db.van(depot), ravi, 1_000)
        db.stop(r, 1, "delivered")
        db.stop(r, 2, "delivered")
    env.db.commit()

    body = get(env, ops, depotId=depot).json()
    assert body["savings"] == {
        "plans": 1, "baselineDistanceM": 50_000, "distanceM": 10_000, "rupeesPaise": 8_000,
        "extraPlans": 1, "extraStops": 1,
    }  # fmt: skip
    day = next(d for d in body["daily"] if d["date"] == str(D1))
    assert (day["savings"]["extraPlans"], day["savings"]["extraStops"]) == (1, 1)


def test_daily_covers_every_day_of_the_range(env, data, ops) -> None:
    days = {d["date"]: d for d in get(env, ops).json()["daily"]}
    assert list(days) == ["2026-11-09", "2026-11-10", "2026-11-11"]
    assert days["2026-11-09"]["routes"] == 0  # the plan before the range isn't in it
    assert days["2026-11-09"]["savings"] == {
        "plans": 0, "baselineDistanceM": 0, "distanceM": 0, "rupeesPaise": 0,
        "extraPlans": 0, "extraStops": 0,
    }  # fmt: skip
    assert (days["2026-11-10"]["routes"], days["2026-11-10"]["plannedDistanceM"]) == (2, 40_000)
    assert days["2026-11-10"]["savings"]["distanceM"] == 10_000
    assert (days["2026-11-11"]["routes"], days["2026-11-11"]["plannedDistanceM"]) == (1, 5_000)


def test_per_driver(env, data, ops) -> None:
    drivers = get(env, ops).json()["drivers"]
    assert [(d["driver"]["name"], d["routes"], d["plannedDistanceM"]) for d in drivers] == [
        ("Ravi", 2, 25_000),
        ("Amit", 1, 20_000),
    ]
    ravi, amit = drivers
    assert (ravi["delivered"], ravi["failed"], ravi["onTimeEligible"], ravi["onTime"]) == (
        3, 1, 3, 2,
    )  # fmt: skip
    assert ravi["actualDistanceM"] == four_legs(env)
    assert (amit["delivered"], amit["notAttempted"], amit["trackedRoutes"]) == (1, 1, 0)


def test_filters(env, data, ops) -> None:
    by_driver = get(env, ops, driverId=data.amit).json()
    assert by_driver["totals"]["routes"] == 1
    assert by_driver["totals"]["plannedDistanceM"] == 20_000
    # Km saved is per plan: not given for one driver's or one van's routes.
    assert by_driver["savings"] is None
    assert all(d["savings"] is None for d in by_driver["daily"])

    by_van = get(env, ops, vehicleId=data.van1).json()
    assert (by_van["totals"]["routes"], by_van["totals"]["delivered"]) == (1, 3)

    by_depot = get(env, ops, depotId=data.other_depot).json()
    assert (by_depot["totals"]["routes"], by_depot["totals"]["plannedDistanceM"]) == (1, 5_000)
    assert by_depot["savings"]["plans"] == 0

    one_day = get(env, ops, start=D2, end=D2).json()
    assert one_day["totals"]["routes"] == 1
    assert [d["date"] for d in one_day["daily"]] == ["2026-11-11"]


def test_an_empty_range(env, people, ops) -> None:
    body = get(env, ops, start="2020-01-01", end="2020-01-02").json()
    assert body["totals"]["routes"] == 0
    assert body["drivers"] == [] and body["failureReasons"] == []
    assert len(body["daily"]) == 2


def test_bad_ranges(env, people, ops) -> None:
    res = get(env, ops, start=D2, end=D1)
    assert (res.status_code, error_code(res)) == (422, "invalid_range")
    res = get(env, ops, start="2025-01-01", end="2026-01-02")
    assert (res.status_code, error_code(res)) == (422, "invalid_range")
    assert get(env, ops, start="2025-01-01", end="2025-12-31").status_code == 200  # 365 days


def test_drivers_cannot_see_analytics(env, people) -> None:
    driver = env.driver_tokens(people.driver_phone)["accessToken"]
    assert get(env, driver).status_code == 403
