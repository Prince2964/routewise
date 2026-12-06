"""`python -m app.cli simulate-trip` (#17): dev only, plays a demo route along its road path."""

import asyncio
import io
import itertools
import uuid

import pytest
import redis

from app import cli, demo
from app.deps import create_resources
from app.schemas import LatLng
from app.simulate import (
    SIM_FAILURE_REASONS,
    along,
    between,
    distance_m,
    heading_deg,
    in_gurugram,
    outcome_of,
    run_demo,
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


def _demo(e, *, routes: int, max_pings: int | None = None) -> tuple[int, list[str], FakePhotoStore]:
    """run_demo for one round, as fast as it goes (no sleeping), as the owner role like the CLI."""
    lines: list[str] = []
    photos = FakePhotoStore()
    published: list = []
    settings = e.settings.model_copy(update={"database_url": e.settings.migration_database_url})

    async def go() -> int:
        resources = create_resources(settings)

        async def no_sleep(_s: float) -> None:
            await asyncio.sleep(0)

        async def publish(org_id, pos) -> None:
            published.append((org_id, pos))

        try:
            return await run_demo(
                resources.sessions, publish, photos, e.settings,
                featured_phone=demo.FEATURED_DRIVER_PHONE, routes=routes, every_s=1,
                speedup=100, rounds=1, max_pings=max_pings, sleep=no_sleep, report=lines.append,
            )  # fmt: skip
        finally:
            await resources.aclose()

    started = asyncio.run(go())
    assert published, "positions went to the live map"
    return started, lines, photos


def _routes(e) -> dict:
    org = e.db.execute("SELECT id FROM orgs WHERE slug = %s", (demo.SLUG,)).fetchone()[0]
    rows = e.db.execute(
        """SELECT r.id, r.status, d.phone,
                  count(rs.id) FILTER (WHERE rs.status = 'delivered'),
                  count(rs.id) FILTER (WHERE rs.status = 'failed'),
                  count(rs.id)
           FROM routes r JOIN drivers d ON d.id = r.driver_id
           JOIN route_stops rs ON rs.route_id = r.id
           WHERE r.org_id = %s GROUP BY r.id, r.status, d.phone""",
        (org,),
    ).fetchall()
    e.db.commit()
    return {r[0]: r[1:] for r in rows}


@pytest.mark.integration
def test_demo_vans_deliver_and_end_routes(env, monkeypatch, capsys, quick_solver) -> None:  # noqa: F811
    """#121: two vans drive their whole routes: they stand at each stop, record an outcome
    through the app's action (photo and cash as due), and end the route at the depot."""
    _seed_published(monkeypatch, capsys)
    started, lines, photos = _demo(env, routes=2)
    assert started == 2
    done = {rid: r for rid, r in _routes(env).items() if r[0] == "completed"}
    assert len(done) == 2
    assert all(phone != demo.FEATURED_DRIVER_PHONE for _, phone, *_ in done.values())
    delivered = sum(r[2] for r in done.values())
    failed = sum(r[3] for r in done.values())
    assert delivered + failed == sum(r[4] for r in done.values())  # every stop has an outcome
    assert delivered > failed
    assert len(photos.objects) == delivered  # each delivery's photo is in the store
    assert not any("skipped" in line or "stopped:" in line for line in lines), lines

    ids = tuple(done)
    pods = env.db.execute(
        """SELECT count(*), count(*) FILTER (WHERE p.photo_key IS NULL),
                  count(*) FILTER (WHERE p.cod_collected_paise IS DISTINCT FROM
                                         NULLIF(o.cod_amount_paise, 0))
           FROM route_stops rs JOIN pod p ON p.route_stop_id = rs.id
           JOIN orders o ON o.id = rs.order_id
           WHERE rs.route_id = ANY(%s) AND rs.status = 'delivered'""",
        (list(ids),),
    ).fetchone()
    # Standing at a stop: pings with no speed (so a van at a door never looks idle elsewhere).
    standing = env.db.execute(
        "SELECT count(*) FROM gps_pings WHERE route_id = ANY(%s) AND speed_mps = 0", (list(ids),)
    ).fetchone()[0]
    env.db.commit()
    assert pods == (delivered, 0, 0)  # a photo each, and the cash due collected
    assert standing > 0

    # The next round takes other routes: ended ones are never driven again.
    started, _, _ = _demo(env, routes=2)
    assert started == 2
    assert sum(r[0] == "completed" for r in _routes(env).values()) == 4


@pytest.mark.integration
def test_demo_resumes_a_route_on_the_road(env, monkeypatch, capsys, quick_solver) -> None:  # noqa: F811
    """A restarted simulator (a deploy, the box rebooting) drives on from the last stop done."""
    _seed_published(monkeypatch, capsys)
    _demo(env, routes=1, max_pings=40)  # stopped part-way
    on_road = {rid: r for rid, r in _routes(env).items() if r[0] == "in_progress"}
    assert len(on_road) == 1
    ((rid, (_, _, delivered, failed, total)),) = on_road.items()
    assert 0 < delivered + failed < total

    _, lines, _ = _demo(env, routes=1)
    assert _routes(env)[rid][0] == "completed"  # the same route, first
    assert not any("skipped" in line for line in lines), lines  # no stop recorded twice
