"""Plans and optimization (#12), end to end: create a plan from imported orders, optimize it
(the worker job runs in-process), read routes back. OSRM is faked; no network."""

import itertools
import math
import threading
import time
import uuid
from urllib.parse import urlsplit

import psycopg
import pytest
import redis
from routewise_optimizer.vrptw import STARTS

from app.jobs import InlineQueue
from app.plans import polyline, runner
from tests.apienv import Env, People, error_code, seed
from tests.conftest import sync_url
from tests.test_orders_api import DATE, Api

pytestmark = pytest.mark.integration

H = 3600


def _km(a, b) -> float:
    dx = (b[0] - a[0]) * 111.32 * math.cos(math.radians(a[1]))
    dy = (b[1] - a[1]) * 110.57
    return math.hypot(dx, dy)


def fake_osrm(url: str, timeout: float) -> dict:
    """/table: road distance = 1.3 x straight line, at 25 km/h, 40 m snaps. /route: a path
    through the waypoints with a bend between each pair, and legs that match /table."""
    coords = urlsplit(url).path.split("/driving/")[1].split(";")
    pts = [tuple(map(float, c.split(","))) for c in coords]  # (lng, lat)
    if "/route/" in url:
        line, legs = [], []
        for (x1, y1), (x2, y2) in itertools.pairwise(pts):
            line += [[x1, y1], [(x1 + x2) / 2, (y1 + y2) / 2 + 0.0005]]
            d = _km((x1, y1), (x2, y2)) * 1300
            legs.append({"distance": d, "duration": d / (25_000 / 3600)})
        line.append(list(pts[-1]))
        geometry = {"type": "LineString", "coordinates": line}
        return {"code": "Ok", "routes": [{"geometry": geometry, "legs": legs}]}

    dist = [[_km(a, b) * 1300 for b in pts] for a in pts]
    return {
        "code": "Ok",
        "distances": dist,
        "durations": [[d / (25_000 / 3600) for d in row] for row in dist],
        "sources": [{"distance": 40.0} for _ in pts],
        "destinations": [{"distance": 40.0} for _ in pts],
    }


def osrm_down(url: str, timeout: float) -> dict:
    raise OSError("connection refused")


def routes_down(url: str, timeout: float) -> dict:
    """Distances work, route paths don't."""
    if "/route/" in url:
        raise OSError("connection refused")
    return fake_osrm(url, timeout)


class RecordingQueue(InlineQueue):
    """Records jobs without running them (a worker that hasn't picked them up yet)."""

    async def enqueue(self, name, *, defer_s=None, **kwargs):
        self.ran.append((name, kwargs))


def plans_env(make_env) -> Env:
    e = make_env(geocoder="fake")
    e.jobs.ctx["osrm_fetch"] = fake_osrm
    e.client.app.state.osrm_fetch = fake_osrm  # edits recalculate routes in the request (#14)
    return e


def plans_env_with(make_env, **settings) -> Env:
    e = make_env(geocoder="fake", **settings)
    e.jobs.ctx["osrm_fetch"] = fake_osrm
    e.client.app.state.osrm_fetch = fake_osrm
    return e


@pytest.fixture
def env(make_env) -> Env:
    return plans_env(make_env)


@pytest.fixture
def org(env):
    return plans_org(env)


def plans_org(env: Env):
    """An org with a depot, three vans (one with a default driver) and 12 imported orders."""
    people = seed(env.db)
    depot = env.db.execute(
        "INSERT INTO depots (org_id, name, location) VALUES (%s, 'Okhla Hub', "
        "'SRID=4326;POINT(77.2910 28.5355)') RETURNING id",
        (people.org_id,),
    ).fetchone()[0]
    vans = [
        add_van(env, people.org_id, depot, f"DL-1LA-{1000 + i}", cap)
        for i, cap in enumerate((8, 8, 6))
    ]
    env.db.execute(
        "UPDATE drivers SET default_vehicle_id = %s WHERE user_id = %s",
        (vans[0], people.driver_user_id),
    )
    env.db.commit()
    api = Api(env, people.dispatcher)
    import_orders(api, ORDERS)
    return people, depot, vans, api


def add_van(env: Env, org, depot, reg: str, capacity: int, shift=(8 * H, 20 * H)) -> uuid.UUID:
    return env.db.execute(
        "INSERT INTO vehicles (org_id, registration_number, capacity, depot_id, shift_start_s, "
        "shift_end_s) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
        (org, reg, capacity, depot, *shift),
    ).fetchone()[0]


PINS = ["110017", "110024", "110019", "110048", "110029", "110070", "110091", "201301"]
ORDERS = [
    (f"P-{i}", f"House {i}, Block {chr(65 + i)}, Delhi", PINS[i % len(PINS)], str(1 + i % 2),
     "10:00-13:00" if i % 3 == 0 else "")
    for i in range(12)
]  # fmt: skip


def import_orders(api: Api, rows) -> dict:
    tag = uuid.uuid4().hex[:5]
    lines = ["Order,Address,Pincode,Units,Slot"] + [
        f'{r}-{tag},"{a}",{p},{u},{w}' for r, a, p, u, w in rows
    ]
    return api.commit(api.staged("\n".join(lines).encode()))


def create_plan(api: Api, depot, **body) -> dict:
    res = api.post("/v1/plans", {"date": DATE, "depotId": str(depot), **body})
    assert res.status_code == 201, res.text
    return res.json()


def optimize(api: Api, plan_id: str, **body):
    """Optimize with a 1 s solver limit (the default, 10 s, is checked once)."""
    return api.post(f"/v1/plans/{plan_id}/optimize", {"timeLimitS": 1, **body})


def stop_sequences(api: Api, plan_id: str) -> dict[str, list[str]]:
    routes = api.get(f"/v1/plans/{plan_id}").json()["routesDetail"]
    return {rt["vehicle"]["id"]: [s["orderId"] for s in rt["stops"]] for rt in routes}


# ------------------------------------------------------------------ the happy path


def test_create_optimize_and_read_routes(env, org) -> None:
    _people, depot, vans, api = org
    plan = create_plan(api, depot, name="Morning")
    assert (plan["status"], plan["orders"], plan["routes"]) == ("draft", 12, 0)

    res = api.post(f"/v1/plans/{plan['id']}/optimize", {})  # the default time limit
    assert res.status_code == 202, res.text
    job = api.get(f"/v1/jobs/{res.json()['id']}").json()
    assert job["status"] == "done", job
    assert job["stage"] == "done" and job["progress"] == 1.0
    r = job["result"]
    assert (r["ordersAdded"], r["orders"], r["planned"], r["unserved"]) == (0, 12, 12, 0)
    assert r["matrixSource"] == "osrm" and r["timeLimitS"] == 10.0
    # The cheapest of the starts; the solution limit, not the clock, ended the search.
    assert r["solverStart"] in STARTS and r["hitTimeLimit"] is False

    p = api.get(f"/v1/plans/{plan['id']}").json()
    assert p["status"] == "ready" and p["matrixSource"] == "osrm"
    assert p["warnings"] == []
    assert p["latestJob"]["id"] == job["id"]
    routes = p["routesDetail"]
    assert 1 <= len(routes) <= 3 and p["routes"] == len(routes)
    assert sum(len(rt["stops"]) for rt in routes) == 12
    assert p["totalDistanceM"] == sum(rt["plannedDistanceM"] for rt in routes) > 0
    for rt in routes:
        assert [s["sequence"] for s in rt["stops"]] == list(range(1, len(rt["stops"]) + 1))
        assert (
            rt["load"]
            <= {str(v): c for v, c in zip(vans, (8, 8, 6), strict=True)}[rt["vehicle"]["id"]]
        )
        for s in rt["stops"]:
            assert rt["plannedStartS"] <= s["plannedArrivalS"] <= rt["plannedEndS"]
            if s["timeWindowStartS"] is not None:
                assert s["timeWindowStartS"] <= s["plannedArrivalS"] <= s["timeWindowEndS"]
            assert s["plannedDepartureS"] - s["plannedArrivalS"] == 300  # default service
    driven = {rt["vehicle"]["id"]: rt["driver"] for rt in routes}
    if str(vans[0]) in driven:
        assert driven[str(vans[0])]["id"]  # the van's default driver
    statuses = {o["status"] for o in api.get("/v1/orders", date=DATE, pageSize=50).json()["items"]}
    assert statuses == {"planned"}

    # Road paths: depot -> stops -> depot, as encoded polylines.
    depot_at = (p["depotLocation"]["lat"], p["depotLocation"]["lng"])
    for rt in routes:
        assert rt["pathSource"] == "osrm"
        pts = polyline.decode(rt["path"])
        assert pts[0] == pytest.approx(depot_at, abs=1e-5) and pts[-1] == pytest.approx(
            depot_at, abs=1e-5
        )
        assert len(pts) == 2 * (len(rt["stops"]) + 2) - 1  # waypoints + a bend between each
        assert rt["capacity"] in (6, 8)

    # Km and Rs saved vs the nearest-neighbour baseline (default Rs 8/km).
    assert p["baselineDistanceM"] > 0 and p["served"] == 12 >= p["baselineServed"]
    assert p["baselineVehicles"] >= 1
    sv = p["savings"]
    assert sv["baselineDistanceM"] == p["baselineDistanceM"]
    assert sv["distanceM"] == p["baselineDistanceM"] - p["totalDistanceM"]
    assert sv["percent"] == round(100 * sv["distanceM"] / sv["baselineDistanceM"], 1)
    # Km saved at Rs 8/km, plus vans saved at Rs 1,800 per van-day (the defaults).
    assert sv["rupeesPaise"] == round(sv["distanceM"] / 1000 * 800) + sv["vansSaved"] * 180_000
    assert p["costPerVehicleDayPaise"] == 180_000
    assert sv["extraStops"] == 12 - p["baselineServed"]
    assert sv["vansSaved"] == p["baselineVehicles"] - p["routes"]
    assert (
        p["costPerKmPaise"] == 800 and job["result"]["baselineDistanceM"] == p["baselineDistanceM"]
    )


def test_straight_line_fallback_is_flagged(env, org) -> None:
    _, depot, _, api = org
    env.jobs.ctx["osrm_fetch"] = osrm_down
    plan = create_plan(api, depot)
    assert optimize(api, plan["id"]).status_code == 202
    p = api.get(f"/v1/plans/{plan['id']}").json()
    assert p["status"] == "ready" and p["matrixSource"] == "haversine"
    assert p["warnings"][0] == {
        "code": "straight_line",
        "level": "high",
        "message": "Road distances unavailable — routes are approximate",
    }


def test_route_lines_fall_back_to_straight_and_say_so(env, org) -> None:
    _, depot, _, api = org
    env.jobs.ctx["osrm_fetch"] = routes_down
    plan = create_plan(api, depot)
    optimize(api, plan["id"])
    p = api.get(f"/v1/plans/{plan['id']}").json()
    assert p["matrixSource"] == "osrm"
    assert {rt["pathSource"] for rt in p["routesDetail"]} == {"straight"}
    assert p["warnings"][0] == {
        "code": "approximate_lines",
        "level": "high",
        "message": "Approximate route lines (road data unavailable)",
    }
    rt = p["routesDetail"][0]
    assert len(polyline.decode(rt["path"])) == len(rt["stops"]) + 2  # straight: just the stops


def set_baseline(env: Env, plan_id: str, *, served: int, vehicles: int | None) -> None:
    env.db.execute(
        "UPDATE plans SET baseline_served = %s, baseline_vehicles = %s WHERE id = %s",
        (served, vehicles, uuid.UUID(plan_id)),
    )
    env.db.commit()


def test_savings_count_extra_stops_and_vans_when_the_plan_served_more(env, org) -> None:
    people, depot, _, api = org
    plan = create_plan(api, depot)
    optimize(api, plan["id"])
    env.db.execute(
        "UPDATE orgs SET cost_per_km_paise = 1200, cost_per_vehicle_day_paise = 200000 "
        "WHERE id = %s",
        (people.org_id,),
    )
    p = api.get(f"/v1/plans/{plan['id']}").json()
    set_baseline(env, plan["id"], served=p["served"] - 2, vehicles=p["routes"] + 1)
    p = api.get(f"/v1/plans/{plan['id']}").json()
    sv = p["savings"]
    assert sv["extraStops"] == 2 and sv["vansSaved"] == 1
    # "1 van fewer" adds a van-day to the Rs saved.
    assert sv["rupeesPaise"] == round(sv["distanceM"] / 1000 * 1200) + 200_000
    assert p["costPerKmPaise"] == 1200

    # Plans optimized before baseline vans were stored: no van comparison.
    set_baseline(env, plan["id"], served=p["served"], vehicles=None)
    sv = api.get(f"/v1/plans/{plan['id']}").json()["savings"]
    assert sv["extraStops"] == 0 and sv["vansSaved"] == 0


def test_savings_are_hidden_when_the_plan_served_fewer_stops(env, org) -> None:
    _people, depot, _, api = org
    plan = create_plan(api, depot)
    optimize(api, plan["id"])
    served = api.get(f"/v1/plans/{plan['id']}").json()["served"]
    set_baseline(env, plan["id"], served=served + 1, vehicles=1)
    p = api.get(f"/v1/plans/{plan['id']}").json()
    assert p["savings"] is None and p["baselineServed"] == served + 1


def test_unserved_orders_and_reasons(env, org) -> None:
    people, depot, _vans, api = org
    small = add_van(env, people.org_id, depot, "DL-1LA-9999", 3)
    env.db.commit()
    import_orders(api, [
        ("NOPIN", "Nowhere at all [fail]", "999999", "1", ""),
        ("HUGE", "Warehouse 1, Okhla", "110020", "50", ""),
        ("NIGHT", "Night shop, Saket", "110017", "1", "22:00-23:00"),
    ])  # fmt: skip
    plan = create_plan(api, depot, vehicleIds=[str(small)])
    optimize(api, plan["id"])
    p = api.get(f"/v1/plans/{plan['id']}").json()
    reasons = {u["externalRef"].split("-")[0]: u["reason"] for u in p["unservedOrders"]}
    assert reasons["NOPIN"] == "no_location"
    assert reasons["HUGE"] == "too_large"
    assert reasons["NIGHT"] == "outside_shifts"
    assert "no_room" in reasons.values()  # 12 orders don't fit in one 3-unit van
    assert p["unserved"] == len(p["unservedOrders"])
    assert any(w["code"] == "unserved" for w in p["warnings"])
    planned = sum(len(rt["stops"]) for rt in p["routesDetail"])
    assert planned + p["unserved"] == p["orders"] == 15
    left = api.get("/v1/orders", date=DATE, pageSize=50).json()["items"]
    assert {o["status"] for o in left if o["externalRef"].startswith("HUGE")} == {"pending"}


def test_orders_added_after_the_plan_are_picked_up(env, org) -> None:
    _, depot, _, api = org
    plan = create_plan(api, depot)
    import_orders(api, [("LATE1", "Shop 4, Lajpat Nagar", "110024", "1", ""),
                        ("LATE2", "Shop 5, Lajpat Nagar", "110024", "1", "")])  # fmt: skip
    job = optimize(api, plan["id"]).json()
    assert api.get(f"/v1/jobs/{job['id']}").json()["result"]["ordersAdded"] == 2
    assert api.get(f"/v1/plans/{plan['id']}").json()["orders"] == 14


def test_rerun_replaces_the_draft_routes(env, org) -> None:
    _, depot, _, api = org
    plan = create_plan(api, depot)
    optimize(api, plan["id"])
    first = {rt["id"] for rt in api.get(f"/v1/plans/{plan['id']}").json()["routesDetail"]}
    optimize(api, plan["id"])
    p = api.get(f"/v1/plans/{plan['id']}").json()
    assert first.isdisjoint({rt["id"] for rt in p["routesDetail"]})
    assert sum(len(rt["stops"]) for rt in p["routesDetail"]) == 12
    n = env.db.execute(
        "SELECT count(*) FROM route_stops s JOIN routes r ON r.id = s.route_id WHERE r.plan_id = %s",
        (uuid.UUID(plan["id"]),),
    ).fetchone()[0]
    assert n == 12


def test_a_failed_run_keeps_the_error_and_the_previous_routes(env, org, monkeypatch) -> None:
    _, depot, _, api = org
    plan = create_plan(api, depot)
    optimize(api, plan["id"])
    before = api.get(f"/v1/plans/{plan['id']}").json()["routesDetail"]

    def broken(problem):
        raise RuntimeError("solver crashed")

    monkeypatch.setattr(runner, "solve", broken)
    job = optimize(api, plan["id"]).json()
    j = api.get(f"/v1/jobs/{job['id']}").json()
    assert j["status"] == "failed" and "Previous routes were kept" in j["error"]
    p = api.get(f"/v1/plans/{plan['id']}").json()
    assert p["status"] == "ready" and p["error"] == j["error"]
    assert [rt["id"] for rt in p["routesDetail"]] == [rt["id"] for rt in before]


# ------------------------------------------------------------------ one active job, stale jobs


def test_two_concurrent_requests_one_wins(make_env, org) -> None:
    people, depot, _, _ = org
    env = make_env(geocoder="fake", job_queue=RecordingQueue())
    api = Api(env, people.dispatcher)
    plan = create_plan(api, depot)
    results: list[int] = []
    barrier = threading.Barrier(2)

    def go() -> None:
        barrier.wait()
        results.append(optimize(api, plan["id"]).status_code)

    threads = [threading.Thread(target=go) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [202, 409]
    assert optimize(api, plan["id"]).status_code == 409
    active = env.db.execute(
        "SELECT count(*) FROM jobs WHERE plan_id = %s AND status IN ('queued', 'running')",
        (uuid.UUID(plan["id"]),),
    ).fetchone()[0]
    assert active == 1


def test_optimize_is_limited_per_org_per_hour(make_env, org) -> None:
    """#120: past the hourly limit, 429 with Retry-After and the wait in words; other orgs
    keep their own allowance."""
    people, depot, _, _ = org
    env = plans_env_with(make_env, optimize_per_org_per_hour=2)
    api = Api(env, people.dispatcher)
    plan = create_plan(api, depot)
    assert [optimize(api, plan["id"]).status_code for _ in range(2)] == [202, 202]
    res = optimize(api, plan["id"])
    assert res.status_code == 429 and error_code(res) == "too_many_requests"
    retry = int(res.headers["retry-after"])
    assert 0 < retry <= 3600
    assert res.json()["error"]["message"] == (
        f"Optimize can run 2 times an hour per company. Try again in {-(-retry // 60)} min."
    )
    _, other_depot, _, other_api = plans_org(env)
    assert optimize(other_api, create_plan(other_api, other_depot)["id"]).status_code == 202


def test_stale_jobs_are_failed_before_the_conflict_check(make_env, org) -> None:
    people, depot, _, _ = org
    env = make_env(geocoder="fake", job_queue=RecordingQueue())
    api = Api(env, people.dispatcher)
    plan = create_plan(api, depot)
    first = optimize(api, plan["id"]).json()
    assert optimize(api, plan["id"]).status_code == 409  # still fresh

    # The worker died: no heartbeat for 3 minutes.
    env.db.execute(
        "UPDATE jobs SET status = 'running', heartbeat_at = now() - interval '3 minutes' "
        "WHERE id = %s",
        (uuid.UUID(first["id"]),),
    )
    env.db.commit()
    assert optimize(api, plan["id"]).status_code == 202
    old = api.get(f"/v1/jobs/{first['id']}").json()
    assert (old["status"], old["error"]) == ("failed", "worker stopped")


def worker_heartbeat(env: Env, *, age_s: float | None) -> None:
    """Pretend a worker heartbeated `age_s` seconds ago (None: no worker ever ran)."""
    r = redis.Redis.from_url(str(env.settings.redis_url))
    key = f"{env.settings.redis_key_prefix}{runner.WORKER_HEARTBEAT_KEY}"
    if age_s is None:
        r.delete(key)
    else:
        r.set(key, f"{time.time() - age_s:.3f}", ex=600)
    r.close()


def age_job(env: Env, job_id: str, *, status: str, minutes: int) -> None:
    env.db.execute(
        f"UPDATE jobs SET status = %s, created_at = now() - interval '{minutes} minutes', "
        f"heartbeat_at = CASE WHEN %s = 'running' THEN now() - interval '{minutes} minutes' END "
        "WHERE id = %s",
        (status, status, uuid.UUID(job_id)),
    )
    env.db.commit()


def test_queued_jobs_wait_while_a_worker_is_alive(make_env, org) -> None:
    people, depot, _, _ = org
    env = make_env(geocoder="fake", job_queue=RecordingQueue())
    api = Api(env, people.dispatcher)
    plan = create_plan(api, depot)
    first = optimize(api, plan["id"]).json()
    age_job(env, first["id"], status="queued", minutes=5)  # waiting behind a busy worker

    worker_heartbeat(env, age_s=5)  # a worker is alive: the queued job is kept
    assert optimize(api, plan["id"]).status_code == 409
    assert api.get(f"/v1/jobs/{first['id']}").json()["status"] == "queued"

    worker_heartbeat(env, age_s=None)  # no worker at all: the queued job is stuck
    assert optimize(api, plan["id"]).status_code == 202
    old = api.get(f"/v1/jobs/{first['id']}").json()
    assert (old["status"], old["error"]) == ("failed", "worker stopped")


def test_a_silent_running_job_fails_even_with_a_live_worker(make_env, org) -> None:
    people, depot, _, _ = org
    env = make_env(geocoder="fake", job_queue=RecordingQueue())
    api = Api(env, people.dispatcher)
    plan = create_plan(api, depot)
    first = optimize(api, plan["id"]).json()
    age_job(env, first["id"], status="running", minutes=3)
    worker_heartbeat(env, age_s=1)
    assert optimize(api, plan["id"]).status_code == 202
    assert api.get(f"/v1/jobs/{first['id']}").json()["status"] == "failed"


def test_worker_startup_sweep(migrated_db, env, org) -> None:
    """Like the worker at startup: the app role with no org set; queued jobs are kept (this
    worker will run them), stale running jobs in every org are failed."""
    people, depot, _, api = org
    queued_plan, running_plan = create_plan(api, depot), create_plan(api, depot)
    for plan, status in ((queued_plan, "queued"), (running_plan, "running")):
        env.db.execute(
            "INSERT INTO jobs (org_id, kind, plan_id, status, created_at, heartbeat_at) VALUES "
            "(%s, 'optimize_plan', %s, %s, now() - interval '5 minutes', "
            "now() - interval '5 minutes')",
            (people.org_id, uuid.UUID(plan["id"]), status),
        )
        env.db.execute("UPDATE plans SET status = 'optimizing' WHERE id = %s",
                       (uuid.UUID(plan["id"]),))  # fmt: skip
    env.db.commit()
    with psycopg.connect(sync_url(migrated_db.app)) as conn:
        n = conn.execute("SELECT fail_stale_jobs(120, false)").fetchone()[0]
        conn.commit()
    assert n >= 1
    running = api.get(f"/v1/plans/{running_plan['id']}").json()
    assert running["status"] == "failed" and "worker stopped" in running["error"]
    assert api.get(f"/v1/plans/{queued_plan['id']}").json()["latestJob"]["status"] == "queued"


def test_worker_heartbeat_helpers(env) -> None:
    import asyncio

    from redis.asyncio import Redis

    async def go() -> tuple[bool, bool, bool]:
        r = Redis.from_url(str(env.settings.redis_url))
        prefix = env.settings.redis_key_prefix
        try:
            await r.delete(f"{prefix}{runner.WORKER_HEARTBEAT_KEY}")
            before = await runner.workers_alive(r, prefix, 120)
            await runner.write_worker_heartbeat(r, prefix, 600)
            after = await runner.workers_alive(r, prefix, 120)
            await r.set(f"{prefix}{runner.WORKER_HEARTBEAT_KEY}", f"{time.time() - 300:.3f}")
            stale = await runner.workers_alive(r, prefix, 120)
            return before, after, stale
        finally:
            await r.aclose()

    assert asyncio.run(go()) == (False, True, False)


# ------------------------------------------------------------------ rules


def test_optimize_rules(env, org) -> None:
    people, depot, _vans, api = org
    plan = create_plan(api, depot)
    env.db.execute("UPDATE plans SET status = 'published' WHERE id = %s", (uuid.UUID(plan["id"]),))
    env.db.commit()
    assert optimize(api, plan["id"]).status_code == 409

    empty = create_plan(api, depot)  # the first plan took the orders
    env.db.execute("UPDATE orders SET status = 'delivered' WHERE org_id = %s", (people.org_id,))
    env.db.commit()
    res = optimize(api, empty["id"])
    assert res.status_code == 422 and res.json()["error"]["code"] == "no_orders"

    other_depot = env.db.execute(
        "INSERT INTO depots (org_id, name, location) VALUES (%s, 'Noida', "
        "'SRID=4326;POINT(77.32 28.57)') RETURNING id",
        (people.org_id,),
    ).fetchone()[0]
    env.db.commit()
    res = optimize(api, create_plan(api, other_depot)["id"])
    assert res.status_code == 422 and res.json()["error"]["code"] == "no_vehicles"


def test_delete_releases_orders(env, org) -> None:
    _, depot, _, api = org
    plan = create_plan(api, depot)
    optimize(api, plan["id"])
    assert api.env.client.delete(f"/v1/plans/{plan['id']}", headers=api.h).status_code == 204
    orders = api.get("/v1/orders", date=DATE, pageSize=50).json()["items"]
    assert {o["status"] for o in orders} == {"pending"}
    assert {o["planId"] for o in orders} == {None}


def test_roles_and_tenancy(env, org) -> None:
    people, depot, _, api = org
    plan = create_plan(api, depot)
    job = optimize(api, plan["id"]).json()
    driver = Api(env, access=env.driver_tokens(people.driver_phone)["accessToken"])
    assert driver.get(f"/v1/plans/{plan['id']}").status_code == 403
    assert optimize(driver, plan["id"]).status_code == 403
    other = Api(env, seed(env.db).admin)
    assert other.get(f"/v1/plans/{plan['id']}").status_code == 404
    assert other.get(f"/v1/jobs/{job['id']}").status_code == 404
    assert optimize(other, plan["id"]).status_code == 404
    assert other.get("/v1/plans", date=DATE).json() == []


def test_people_fixture_shape(org) -> None:
    people, *_ = org
    assert isinstance(people, People)


def test_two_runs_on_the_same_plan_give_identical_routes(env, org) -> None:
    """Same input, same plan (#49): the starts are fixed and each stops at the solution limit,
    so re-optimizing doesn't reshuffle the routes."""
    _people, depot, _vans, api = org
    plan = create_plan(api, depot, name="Twice")
    runs = []
    for _ in range(2):
        res = api.post(f"/v1/plans/{plan['id']}/optimize", {})
        job = api.get(f"/v1/jobs/{res.json()['id']}").json()
        assert job["status"] == "done" and job["result"]["hitTimeLimit"] is False, job
        runs.append(stop_sequences(api, plan["id"]))
    assert runs[0] == runs[1]
    assert sum(len(v) for v in runs[0].values()) == 12
