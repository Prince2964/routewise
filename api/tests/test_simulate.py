"""`python -m app.cli simulate-trip` (#17): dev only, plays a demo route along its road path."""

import asyncio
import io
import itertools
import uuid
from collections import Counter
from datetime import date, datetime, time, timedelta

import pytest
import redis

from app import cli, demo
from app.deps import create_resources
from app.schemas import LatLng
from app.simulate import (
    IST,
    SIM_FAILURE_REASONS,
    Knot,
    PlannedStop,
    along,
    between,
    clock,
    cumulative,
    day_plan,
    distance_m,
    heading_deg,
    in_gurugram,
    outcome_of,
    position_at,
    run_demo,
    seconds_of,
    walk,
)
from app.storage import FakePhotoStore
from tests.test_demo_seed import PASSWORD, env, quick_solver  # noqa: F401 (fixtures)

A = LatLng(lat=28.45, lng=77.02)
B = LatLng(lat=28.46, lng=77.02)  # about 1.11 km north of A
C = LatLng(lat=28.46, lng=77.03)  # then about 0.98 km east


# --------------------------------------------------------------------------- pure


def test_distance_and_heading() -> None:
    assert distance_m(A, B) == pytest.approx(1112, abs=2)
    assert heading_deg(A, B) == pytest.approx(0, abs=0.01)
    assert heading_deg(B, C) == pytest.approx(90, abs=0.1)
    assert heading_deg(C, B) == pytest.approx(270, abs=0.1)


def test_walk_steps_evenly_along_the_path_and_ends_at_its_end() -> None:
    steps = list(walk([A, B, C], 100))
    total = distance_m(A, B) + distance_m(B, C)
    assert steps[0].at == A and steps[-1].at == C
    assert steps[-1].done_m == pytest.approx(total)
    gaps = [distance_m(x.at, y.at) for x, y in itertools.pairwise(steps[:-1])]
    # Every step 100 m along the path (the corner step cuts it a little).
    assert all(g == pytest.approx(100, abs=15) for g in gaps)
    assert len(steps) == int(total // 100) + 2  # the start, one per 100 m, and the end
    assert steps[1].heading == pytest.approx(0, abs=0.01)
    assert steps[-2].heading == pytest.approx(90, abs=0.1)


def test_walk_edge_cases() -> None:
    assert list(walk([], 10)) == []
    assert [s.at for s in walk([A], 10)] == [A]
    assert [s.at for s in walk([A, A, B], 5000)] == [A, B]  # repeats skipped; a long step
    with pytest.raises(ValueError):
        list(walk([A, B], 0))


def test_between_keeps_the_stops_part_of_a_depot_round_trip() -> None:
    depot = LatLng(lat=28.53, lng=77.27)
    first, mid, last = A, B, C
    near_first = LatLng(lat=28.4501, lng=77.0201)
    path = [
        depot,
        LatLng(lat=28.5, lng=77.1),
        near_first,
        mid,
        last,
        LatLng(lat=28.5, lng=77.2),
        depot,
    ]
    assert between(path, first, last) == [near_first, mid, last]
    assert between([], first, last) == []
    # The depot is the nearest point to "last" too, but only what comes after the first counts.
    assert between([depot, first, mid, depot], first, depot) == [first, mid, depot]


def test_gurugram_box() -> None:
    assert in_gurugram(LatLng(lat=28.459, lng=77.026))  # Cyber Hub
    assert not in_gurugram(LatLng(lat=28.531, lng=77.274))  # Okhla
    assert not in_gurugram(LatLng(lat=28.632, lng=77.219))  # Connaught Place


@pytest.mark.parametrize("command", ["simulate-trip", "simulate-demo"])
@pytest.mark.parametrize("app_env", ["test", "prod"])
def test_refused_outside_dev_and_staging(monkeypatch, capsys, app_env, command) -> None:
    """Invented positions never reach a real org: dev and staging (the public demo) only."""
    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setattr(cli, "create_resources", lambda *_: pytest.fail("connected"))
    try:
        code = cli.main([command])
    except Exception:  # noqa: BLE001 - prod settings may refuse to load first: refused too
        return
    assert code == 1
    assert f"{command} runs only in dev and staging" in capsys.readouterr().err


def test_along_finds_each_stop_in_order_on_the_path() -> None:
    depot = LatLng(lat=28.44, lng=77.02)
    path = [depot, A, B, C, B, A, depot]  # out and back the same way
    near_b = LatLng(lat=28.4601, lng=77.0201)
    at = along(path, [B, C, near_b])
    leg = distance_m(depot, A)
    # B on the way out, C, then B again on the way back (searching on from C, not the first B).
    assert at[0] == pytest.approx(leg + distance_m(A, B))
    assert at[1] == pytest.approx(at[0] + distance_m(B, C))
    assert at[2] == pytest.approx(at[1] + distance_m(C, B))
    assert along([], [A]) == [0.0]


def test_outcomes_are_fixed_per_stop_and_mostly_delivered() -> None:
    ids = [uuid.UUID(int=i * 7919) for i in range(2000)]
    outcomes = [outcome_of(i) for i in ids]
    assert outcomes == [outcome_of(i) for i in ids]  # the same stop, the same outcome
    failed = [o for o in outcomes if o is not None]
    assert 0.05 < len(failed) / len(ids) < 0.11
    assert set(failed) == set(SIM_FAILURE_REASONS)


def test_day_plan_follows_the_plan_and_waits_at_the_door() -> None:
    """#133: the van leaves at the planned start, drives (at the speed, never late), waits for
    the planned arrival at the stop, stands until the planned departure, and is back at the
    end. The outcome is recorded by the window's end."""
    path = [A, B, A]
    cum = cumulative(path)
    ab = distance_m(A, B)
    stop = PlannedStop(
        along_m=ab, at=B, arrival_s=1000, departure_s=1300, service_s=300, window_end_s=1200
    )
    knots, timed = day_plan(cum[-1], [stop], start_s=0, end_s=3000, speed_mps=10.0)
    drive = ab / 10
    assert [(k.t_s, k.along_m) for k in knots] == [
        (0.0, 0.0),
        (pytest.approx(drive), ab),
        (1000.0, ab),
        (1300.0, ab),
        (pytest.approx(1300 + drive), pytest.approx(cum[-1])),
        (3000.0, pytest.approx(cum[-1])),
    ]
    assert (timed[0].arrive_s, timed[0].record_s) == (1000.0, 1200.0)  # recorded by window end

    at, heading, mps, m = position_at(path, cum, knots, drive / 2)  # on the way
    assert mps == pytest.approx(10.0) and m == pytest.approx(ab / 2)
    assert heading == pytest.approx(0.0, abs=0.5)  # north, A -> B
    assert distance_m(at, A) == pytest.approx(ab / 2, rel=1e-3)
    at, _, mps, _ = position_at(path, cum, knots, 1100)  # at the door
    assert (at, mps) == (B, 0.0)
    at, _, mps, m = position_at(path, cum, knots, 5000)  # after the end: at the depot
    assert mps == 0.0 and m == pytest.approx(cum[-1]) and distance_m(at, A) < 1
    at, _, _, m = position_at(path, cum, knots, -50)  # before the start: at the depot
    assert m == 0.0 and at == A


def test_day_plan_times_what_the_plan_doesnt() -> None:
    """A stop with no planned times follows the previous point at the speed; a planned
    arrival before the van can leave the last stop is pushed back, never travelled back to."""
    ab, bc = distance_m(A, B), distance_m(B, C)
    stops = [
        PlannedStop(
            along_m=ab, at=B, arrival_s=None, departure_s=None, service_s=60, window_end_s=None
        ),
        PlannedStop(
            along_m=ab + bc, at=C, arrival_s=10, departure_s=None, service_s=0, window_end_s=None
        ),
    ]
    knots, timed = day_plan(ab + bc, stops, start_s=100, end_s=None, speed_mps=5.0)
    assert timed[0].arrive_s == pytest.approx(100 + ab / 5)
    assert timed[0].record_s == pytest.approx(100 + ab / 5 + 60)  # departure: + service
    assert timed[1].arrive_s == pytest.approx(timed[0].record_s)  # 10 is long gone
    assert all(a.t_s <= b.t_s for a, b in itertools.pairwise(knots))
    assert knots[-1].t_s == pytest.approx(timed[1].arrive_s)  # nothing left to drive
    assert isinstance(knots[0], Knot)


def test_clock_is_ist() -> None:
    day = date(2026, 12, 7)
    at = clock(day, 9 * 3600 + 30)
    assert at.astimezone(IST).hour == 9 and at.utcoffset() == timedelta(hours=5, minutes=30)
    assert seconds_of(day, at) == 9 * 3600 + 30


# --------------------------------------------------------------------------- the demo org


def _seed_published(monkeypatch, capsys) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    assert cli.main(["seed-demo", "--password-stdin", "--publish"]) == 0
    capsys.readouterr()


@pytest.mark.integration
def test_plays_the_gurugram_route_with_real_pings(env, monkeypatch, capsys, quick_solver) -> None:  # noqa: F811
    _seed_published(monkeypatch, capsys)
    prefix = f"sim{uuid.uuid4().hex[:8]}:"
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("REDIS_KEY_PREFIX", prefix)

    args = ["simulate-trip", "--every-s", "1", "--speedup", "20", "--max-pings", "3"]
    assert cli.main(args) == 0
    out = capsys.readouterr().out
    assert "started and drove" in out and "3 pings" in out

    org = env.db.execute("SELECT id FROM orgs WHERE slug = %s", (demo.SLUG,)).fetchone()[0]
    route = env.db.execute(
        """SELECT r.id, r.status, d.name, d.phone,
                  (SELECT count(*) FROM gps_pings g WHERE g.route_id = r.id
                     AND g.device_id LIKE 'simulator-%%') AS pings
           FROM routes r JOIN drivers d ON d.id = r.driver_id
           WHERE r.org_id = %s AND r.status = 'in_progress'""",
        (org,),
    ).fetchall()
    # Stops per route in the Gurugram box: the simulated one has the most.
    gurugram = dict(
        env.db.execute(
            """SELECT rs.route_id, count(*) FILTER (WHERE ST_Y(a.location::geometry) < 28.55
                                                     AND ST_X(a.location::geometry) < 77.12)
               FROM route_stops rs JOIN orders o ON o.id = rs.order_id
               JOIN addresses a ON a.id = o.address_id
               JOIN drivers d ON d.org_id = rs.org_id
               JOIN routes r ON r.id = rs.route_id AND r.driver_id = d.id
               WHERE rs.org_id = %s AND d.phone <> %s GROUP BY 1""",
            (org, demo.FEATURED_DRIVER_PHONE),
        ).fetchall()
    )
    env.db.commit()
    assert len(route) == 1, "one route started"
    route_id, _status, name, phone, pings = route[0]
    assert pings == 3
    assert phone != demo.FEATURED_DRIVER_PHONE  # never the real test phone's route by default
    assert gurugram[route_id] == max(gurugram.values()) > 0

    # The newest position went to the live map, like the app's.
    r = redis.Redis.from_url(str(env.settings.redis_url))
    try:
        last = r.hgetall(f"{prefix}live:last:{org}")
    finally:
        r.close()
    assert len(last) == 1 and str(route_id).encode() in next(iter(last.values()))

    # Again: the route is already started, so it just drives (no second start).
    assert cli.main(args) == 0
    out = capsys.readouterr().out
    assert "started" not in out.split("drove")[0] and "3 pings" in out
    assert name in out


@pytest.mark.integration
def test_names_a_driver_or_says_who_there_is(env, monkeypatch, capsys, quick_solver) -> None:  # noqa: F811
    _seed_published(monkeypatch, capsys)
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("REDIS_KEY_PREFIX", f"sim{uuid.uuid4().hex[:8]}:")
    assert cli.main(["simulate-trip", "--driver", "Nobody Here", "--max-pings", "1"]) == 1
    err = capsys.readouterr().err
    assert "no demo route today for 'Nobody Here'" in err and "Suresh Yadav" in err

    # Named, even the featured driver's route can be played.
    assert cli.main(["simulate-trip", "--driver", "suresh yadav", "--max-pings", "1"]) == 0
    assert "Suresh Yadav" in capsys.readouterr().out


class _Clock:
    """A fake clock that moves only when someone sleeps (every task shares it)."""

    def __init__(self, at: datetime) -> None:
        self.at = at

    def now(self) -> datetime:
        return self.at

    async def sleep(self, s: float) -> None:
        self.at += timedelta(seconds=s)
        await asyncio.sleep(0)


def _plan_day(e) -> date:
    day = e.db.execute(
        "SELECT p.plan_date FROM plans p JOIN orgs o ON o.id = p.org_id "
        "WHERE o.slug = %s AND p.status = 'published'",
        (demo.SLUG,),
    ).fetchone()[0]
    e.db.commit()
    return day


def _demo(
    e, day: date, clk: _Clock, *, rounds: int, poll_s: float = 900, max_pings: int | None = None
) -> tuple[int, list[str], FakePhotoStore]:
    """run_demo on a fake clock, as the owner role like the CLI."""
    lines: list[str] = []
    photos = FakePhotoStore()
    published: list = []
    settings = e.settings.model_copy(update={"database_url": e.settings.migration_database_url})

    async def go() -> int:
        resources = create_resources(settings)

        async def publish(org_id, pos) -> None:
            published.append((org_id, pos))

        try:
            return await run_demo(
                resources.sessions, publish, photos, e.settings,
                featured_phone=demo.FEATURED_DRIVER_PHONE, every_s=300, poll_s=poll_s,
                rounds=rounds, max_pings=max_pings, today=lambda: day, now=clk.now,
                sleep=clk.sleep, report=lines.append,
            )  # fmt: skip
        finally:
            await resources.aclose()

    started = asyncio.run(go())
    assert not any("skipped" in line or "stopped:" in line for line in lines), lines
    return started, lines, photos


def _routes(e) -> dict:
    """route id -> (status, phone, started_at, completed_at, planned_start_s, planned_end_s)."""
    org = e.db.execute("SELECT id FROM orgs WHERE slug = %s", (demo.SLUG,)).fetchone()[0]
    rows = e.db.execute(
        """SELECT r.id, r.status, d.phone, r.started_at, r.completed_at,
                  r.planned_start_s, r.planned_end_s
           FROM routes r JOIN drivers d ON d.id = r.driver_id
           WHERE r.org_id = %s AND EXISTS (SELECT 1 FROM route_stops rs WHERE rs.route_id = r.id)""",
        (org,),
    ).fetchall()
    e.db.commit()
    return {r[0]: r[1:] for r in rows}


def _stops(e, route_ids: list) -> list:
    """(status, arrived_at, completed_at, planned_arrival_s, window_end_s) per stop."""
    rows = e.db.execute(
        """SELECT rs.status, rs.arrived_at, rs.completed_at, rs.planned_arrival_s,
                  o.time_window_end_s
           FROM route_stops rs JOIN orders o ON o.id = rs.order_id
           WHERE rs.route_id = ANY(%s)""",
        (route_ids,),
    ).fetchall()
    e.db.commit()
    return rows


@pytest.mark.integration
def test_demo_vans_follow_the_plan(env, monkeypatch, capsys, quick_solver) -> None:  # noqa: F811
    """#133: from before the first start to the night, every route starts at its planned
    start, arrives at each stop at the planned time, records the outcome by the window's end
    (photo and cash as due) and ends at the planned end. The featured driver's too: no phone
    started it, so it's taken over 30 minutes late and catches up."""
    _seed_published(monkeypatch, capsys)
    day = _plan_day(env)
    clk = _Clock(clock(day, 6 * 3600))
    started, lines, photos = _demo(env, day, clk, rounds=80)
    routes = _routes(env)
    driven = routes
    assert started == len(driven) > 1
    assert any(r[1] == demo.FEATURED_DRIVER_PHONE for r in driven.values())
    for status, _, started_at, completed_at, start_s, end_s in driven.values():
        assert status == "completed"
        assert started_at == clock(day, start_s)
        assert completed_at == clock(day, end_s)

    stops = _stops(env, list(driven))
    delivered = sum(s[0] == "delivered" for s in stops)
    assert all(s[0] in ("delivered", "failed") for s in stops)  # every stop has an outcome
    assert delivered > len(stops) - delivered
    for _, arrived_at, completed_at, arrival_s, window_end_s in stops:
        assert arrived_at == clock(day, arrival_s)
        assert arrived_at <= completed_at
        if window_end_s is not None:
            assert completed_at <= clock(day, window_end_s)  # never open past its window
    assert len(photos.objects) == delivered  # each delivery's photo is in the store

    pods = env.db.execute(
        """SELECT count(*), count(*) FILTER (WHERE p.photo_key IS NULL),
                  count(*) FILTER (WHERE p.cod_collected_paise IS DISTINCT FROM
                                         NULLIF(o.cod_amount_paise, 0))
           FROM route_stops rs JOIN pod p ON p.route_stop_id = rs.id
           JOIN orders o ON o.id = rs.order_id
           WHERE rs.route_id = ANY(%s) AND rs.status = 'delivered'""",
        (list(driven),),
    ).fetchone()
    # Standing at a stop: pings with no speed (so a van at a door never looks idle elsewhere).
    standing = env.db.execute(
        "SELECT count(*) FROM gps_pings WHERE route_id = ANY(%s) AND speed_mps = 0",
        (list(driven),),
    ).fetchone()[0]
    env.db.commit()
    assert pods == (delivered, 0, 0)  # a photo each, and the cash due collected
    assert standing > 0
    assert any("planned start" in line for line in lines)


@pytest.mark.integration
def test_demo_catches_up_when_started_late(env, monkeypatch, capsys, quick_solver) -> None:  # noqa: F811
    """Started mid-day (the first deploy, a restart), the simulator records what the plan has
    done by now with the plan's times, leaves the rest open, and later drives on from there."""
    _seed_published(monkeypatch, capsys)
    day = _plan_day(env)
    noon = 13 * 3600
    clk = _Clock(clock(day, noon))
    _demo(env, day, clk, rounds=1, max_pings=1)

    routes = _routes(env)
    due = {rid: r for rid, r in routes.items() if r[1] != demo.FEATURED_DRIVER_PHONE}
    assert all(r[4] <= noon for r in due.values()), "the demo's routes start in the morning"
    assert all(r[0] == "in_progress" and r[2] == clock(day, r[4]) for r in due.values())
    stops = _stops(env, list(due))
    done = [s for s in stops if s[0] in ("delivered", "failed")]
    open_ = [s for s in stops if s[0] == "pending"]
    assert done and open_
    assert all(s[1] == clock(day, s[3]) and s[2] <= clock(day, noon) for s in done)
    # Nothing still open whose window has closed (the console's missed-window alert).
    assert not [s for s in open_ if s[4] is not None and s[4] < noon]

    # Later the same simulator (restarted) finishes the day; no stop is recorded twice.
    clk.at = clock(day, noon + 600)
    _demo(env, day, clk, rounds=60)
    assert all(r[0] == "completed" for rid, r in _routes(env).items() if rid in due)


def _featured(e) -> tuple:
    """The featured driver's route: (id, status, started_at, planned_start_s)."""
    [(rid, r)] = [(rid, r) for rid, r in _routes(e).items() if r[1] == demo.FEATURED_DRIVER_PHONE]
    return rid, r[0], r[2], r[4]


def _devices(e, route_id) -> set[str]:
    rows = e.db.execute(
        "SELECT DISTINCT device_id FROM gps_pings WHERE route_id = %s", (route_id,)
    ).fetchall()
    e.db.commit()
    return {r[0] for r in rows}


@pytest.mark.integration
def test_featured_route_waits_for_a_phone_then_is_driven(
    env,  # noqa: F811
    monkeypatch,
    capsys,
    quick_solver,  # noqa: F811
) -> None:
    """No phone started the featured route: left alone for 30 minutes after its planned start,
    then taken over as of the planned start; a restarted simulator picks it up again."""
    _seed_published(monkeypatch, capsys)
    day = _plan_day(env)
    rid, _, _, start_s = _featured(env)

    clk = _Clock(clock(day, start_s + 29 * 60))
    _demo(env, day, clk, rounds=1, max_pings=1)
    assert _featured(env)[1] == "planned"

    clk.at = clock(day, start_s + 31 * 60)
    _demo(env, day, clk, rounds=1, max_pings=1)
    _, status, started_at, _ = _featured(env)
    assert (status, started_at) == ("in_progress", clock(day, start_s))
    assert _devices(env, rid) == {f"simulator-{rid.hex[:12]}"}

    clk.at = clock(day, start_s + 40 * 60)  # restarted: it's still ours, so it drives on
    _demo(env, day, clk, rounds=60)
    assert _featured(env)[1] == "completed"


@pytest.mark.integration
@pytest.mark.parametrize("pings", [False, True])
def test_never_drives_a_route_a_phone_started(
    env,  # noqa: F811
    monkeypatch,
    capsys,
    quick_solver,  # noqa: F811
    pings,
) -> None:
    """A phone started the featured route (with or without a ping yet, even next to the
    simulator's own): the simulator never touches it."""
    _seed_published(monkeypatch, capsys)
    day = _plan_day(env)
    rid, _, _, start_s = _featured(env)
    env.db.execute(
        "UPDATE routes SET status = 'in_progress', started_at = %s WHERE id = %s",
        (clock(day, start_s), rid),
    )
    if pings:
        for device, minute in ((f"simulator-{rid.hex[:12]}", 1), ("phone-install-1", 2)):
            env.db.execute(
                """INSERT INTO gps_pings (org_id, device_id, time, driver_id, route_id, location)
                   SELECT r.org_id, %s, %s, r.driver_id, r.id,
                          ST_SetSRID(ST_MakePoint(77.02, 28.45), 4326)::geography
                   FROM routes r WHERE r.id = %s""",
                (device, clock(day, start_s + minute * 60), rid),
            )
    env.db.commit()
    before = _devices(env, rid)

    clk = _Clock(clock(day, start_s + 60 * 60))
    _demo(env, day, clk, rounds=3)
    _, status, started_at, _ = _featured(env)
    assert (status, started_at) == ("in_progress", clock(day, start_s))
    assert _devices(env, rid) == before
    stops = _stops(env, [rid])
    assert all(st[0] == "pending" for st in stops)


def _clock_day(e, d: date, t: int) -> tuple[Counter, int]:
    """On plan date `d` at `t`: routes by status, and open stops past their window's end (what
    Live Ops raises missed-window alerts for)."""
    rows = e.db.execute(
        """SELECT r.status FROM routes r JOIN plans p ON p.id = r.plan_id
           JOIN orgs o ON o.id = p.org_id
           WHERE o.slug = %s AND p.plan_date = %s AND p.status = 'published'
             AND EXISTS (SELECT 1 FROM route_stops rs WHERE rs.route_id = r.id)""",
        (demo.SLUG, d),
    ).fetchall()
    missed = e.db.execute(
        """SELECT count(*) FROM route_stops rs JOIN routes r ON r.id = rs.route_id
           JOIN plans p ON p.id = r.plan_id JOIN orders o ON o.id = rs.order_id
           JOIN orgs g ON g.id = p.org_id
           WHERE g.slug = %s AND p.plan_date = %s AND p.status = 'published'
             AND rs.status = 'pending' AND o.time_window_end_s < %s""",
        (demo.SLUG, d, t),
    ).fetchone()[0]
    e.db.commit()
    return Counter(r[0] for r in rows), missed


@pytest.mark.integration
def test_around_the_clock_keeps_vans_on_the_road(env, monkeypatch, capsys, quick_solver) -> None:  # noqa: F811
    """#20: with `--around-the-clock`, at any hour of the day and of the night that follows,
    vans are on the road, and no open stop is past its window (no missed-window alerts)."""
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    assert cli.main(["seed-demo", "--password-stdin", "--publish", "--around-the-clock"]) == 0
    out = capsys.readouterr().out
    day = datetime.now(IST).date()
    assert f"night of {day + timedelta(days=1)}: 4 routes" in out  # quick solver: some unserved

    seen = []
    for d, hh, mm in (
        (day, 6, 0), (day, 9, 30), (day, 13, 0), (day, 16, 0), (day, 19, 0), (day, 22, 30),
        (day + timedelta(days=1), 0, 45), (day + timedelta(days=1), 2, 30),
        (day + timedelta(days=1), 4, 0),
    ):  # fmt: skip
        t = hh * 3600 + mm * 60
        _demo(env, d, _Clock(clock(d, t)), rounds=1, max_pings=1)
        statuses, missed = _clock_day(env, d, t)
        seen.append((f"{hh:02d}:{mm:02d}", statuses))
        assert statuses["in_progress"] >= 1, seen
        assert missed == 0, (f"{hh:02d}:{mm:02d}", missed)
    # Mid-day, some routes are done and some haven't started yet.
    midday = dict(seen)["13:00"]
    assert midday["completed"] >= 1 and midday["planned"] >= 1, seen


def _unpublish(e) -> tuple[uuid.UUID, datetime]:
    """What a Try the demo visitor can do: unpublish today's demo plan. Its id and when."""
    from sqlalchemy import select

    from app.db.models import Org, Plan, PlanEvent, User
    from app.plans import publish

    settings = e.settings.model_copy(update={"database_url": e.settings.migration_database_url})

    async def go() -> tuple[uuid.UUID, datetime]:
        resources = create_resources(settings)
        try:
            async with resources.sessions() as s, s.begin():
                org = await s.scalar(select(Org).where(Org.slug == demo.SLUG))
                plan = await s.scalar(
                    select(Plan).where(
                        Plan.org_id == org.id,
                        Plan.status == "published",
                        Plan.demo_kind == "live",
                    )
                )
                user = await s.scalar(select(User).where(User.org_id == org.id))
                await publish.unpublish(s, plan, user.id)
                at = await s.scalar(
                    select(PlanEvent.created_at)
                    .where(PlanEvent.plan_id == plan.id)
                    .order_by(PlanEvent.created_at.desc())
                    .limit(1)
                )
                return plan.id, at
        finally:
            await resources.aclose()

    return asyncio.run(go())


def _plan_state(e, plan_id) -> tuple[str, object]:
    row = e.db.execute(
        "SELECT status, published_by FROM plans WHERE id = %s", (plan_id,)
    ).fetchone()
    e.db.commit()
    return row


@pytest.mark.integration
@pytest.mark.parametrize("driverless", [False, True])
def test_republishes_a_demo_plan_a_visitor_unpublished(
    env,  # noqa: F811
    monkeypatch,
    capsys,
    quick_solver,  # noqa: F811
    driverless,
) -> None:
    """#20: a visitor unpublished the demo's plan and left it: 30 minutes on, the simulator
    publishes it again (by the system), so the vans drive; one that can't be published stays
    as it is, for the nightly reset."""
    _seed_published(monkeypatch, capsys)
    day = _plan_day(env)
    plan_id, at = _unpublish(env)
    if driverless:
        env.db.execute(
            """UPDATE routes SET driver_id = NULL WHERE id = (
                 SELECT r.id FROM routes r WHERE r.plan_id = %s
                 AND EXISTS (SELECT 1 FROM route_stops rs WHERE rs.route_id = r.id) LIMIT 1)""",
            (plan_id,),
        )
        env.db.commit()
    else:
        # A visitor published the practice plan (#20) meanwhile: it doesn't count as the
        # day's published plan, so the live one is still published again.
        env.db.execute("UPDATE plans SET status = 'published' WHERE demo_kind = 'practice'")
        env.db.commit()

    _, lines, _ = _demo(env, day, _Clock(at + timedelta(minutes=29)), rounds=1, max_pings=1)
    assert _plan_state(env, plan_id) == ("ready", None)
    assert not any("published again" in line for line in lines), lines

    # 31 minutes on, but never before midday: the vans (09:00-19:00) are due to have started,
    # whatever the time of day the test runs.
    later = max(at + timedelta(minutes=31), datetime.combine(day, time(12), IST))
    started, lines, _ = _demo(env, day, _Clock(later), rounds=1, max_pings=1)
    assert not any("republish failed" in line for line in lines), lines
    if driverless:
        assert _plan_state(env, plan_id) == ("ready", None)
        assert any("left unpublished" in line for line in lines), lines
        return
    assert _plan_state(env, plan_id) == ("published", None)
    assert any("published again" in line for line in lines), lines
    kinds = env.db.execute(
        "SELECT kind, user_id FROM plan_events WHERE plan_id = %s ORDER BY created_at DESC LIMIT 1",
        (plan_id,),
    ).fetchone()
    env.db.commit()
    assert kinds == ("publish", None)
    assert started > 0
