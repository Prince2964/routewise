"""`python -m app.cli seed-demo` (#13): a ready-to-plan demo org, idempotent, and plannable."""

import io
import uuid

import pytest
import redis

from app import cli, demo
from tests.apienv import Env
from tests.apienv import seed as seed_org
from tests.test_orders_api import Api
from tests.test_plans_api import fake_osrm

pytestmark = pytest.mark.integration

DAY = "2026-11-19"
EMAIL = "demo-admin@demo-logistics.test"
PASSWORD = "demo-password-123"


@pytest.fixture
def env(make_env, migrated_db, monkeypatch) -> Env:
    # The CLI connects as the owner role from MIGRATION_DATABASE_URL: point it at the test DB.
    monkeypatch.setenv("DATABASE_URL", migrated_db.app)
    monkeypatch.setenv("MIGRATION_DATABASE_URL", migrated_db.owner)
    e = make_env(geocoder="fake")
    e.jobs.ctx["osrm_fetch"] = fake_osrm
    return e


def seed(monkeypatch, *args: str) -> int:
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    return cli.main(["seed-demo", "--date", DAY, *args])


def counts(env: Env) -> dict[str, int]:
    org = env.db.execute("SELECT id FROM orgs WHERE slug = %s", (demo.SLUG,)).fetchone()[0]
    out = {}
    for table in ("depots", "vehicles", "drivers", "users", "addresses"):
        out[table] = env.db.execute(
            f"SELECT count(*) FROM {table} WHERE org_id = %s", (org,)
        ).fetchone()[0]
    for key, prefix in (("orders", demo.REF_PREFIX), ("practice", demo.PRACTICE_PREFIX)):
        out[key] = env.db.execute(
            "SELECT count(*) FROM orders WHERE org_id = %s AND delivery_date = %s"
            " AND external_ref LIKE %s",
            (org, DAY, f"{prefix}%"),
        ).fetchone()[0]
    env.db.commit()
    return out


def test_seed_demo_is_idempotent_and_plannable(env, monkeypatch, capsys) -> None:
    assert seed(monkeypatch, "--password-stdin") == 0
    assert "200 orders for 2026-11-19" in capsys.readouterr().out
    first = counts(env)
    assert first == {
        "depots": 1, "vehicles": 10, "drivers": 10, "users": 11, "addresses": 200, "orders": 200,
        "practice": 200,
    }  # fmt: skip

    api = Api(env, EMAIL, access=env.login(EMAIL, PASSWORD).json()["accessToken"])
    depot = api.get("/v1/depots").json()[0]
    res = api.post("/v1/plans", {"date": DAY, "depotId": depot["id"]})
    assert res.status_code == 201, res.text
    plan = res.json()
    assert plan["orders"] == 200

    # Run again (no password: the admin exists): same rows, the draft plan replaced.
    assert seed(monkeypatch) == 0
    assert "refreshed demo-logistics" in capsys.readouterr().out
    assert counts(env) == first
    assert api.get(f"/v1/plans/{plan['id']}").status_code == 404
    # Demo login (#15) works only in a demo org.
    assert env.db.execute("SELECT is_demo FROM orgs WHERE slug = %s", (demo.SLUG,)).fetchone()[0]
    env.db.commit()
    # The console's demo badge (#120) comes from /v1/me.
    assert api.get("/v1/me").json()["org"]["isDemo"] is True


def test_seed_demo_next_morning_moves_the_orders_to_the_new_day(env, monkeypatch, capsys) -> None:
    """Refs are unique per org: yesterday's demo orders (on a draft plan) make way for today's."""
    assert seed(monkeypatch, "--password-stdin") == 0
    api = Api(env, EMAIL, access=env.login(EMAIL, PASSWORD).json()["accessToken"])
    depot = api.get("/v1/depots").json()[0]
    old = api.post("/v1/plans", {"date": DAY, "depotId": depot["id"]}).json()
    assert old["orders"] == 200
    capsys.readouterr()

    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert cli.main(["seed-demo", "--date", "2026-11-20"]) == 0
    assert "200 orders for 2026-11-20" in capsys.readouterr().out
    assert api.get(f"/v1/plans/{old['id']}").status_code == 404
    org = env.db.execute("SELECT id FROM orgs WHERE slug = %s", (demo.SLUG,)).fetchone()[0]
    by_day = dict(
        env.db.execute(
            "SELECT delivery_date::text, count(*) FROM orders WHERE org_id = %s GROUP BY 1", (org,)
        ).fetchall()
    )
    env.db.commit()
    assert by_day == {"2026-11-20": 400}  # the day's orders and the practice plan's copies


def test_set_cost_per_km(env, monkeypatch, capsys) -> None:
    assert seed(monkeypatch, "--password-stdin") == 0
    assert cli.main(["set-cost-per-km", "--org", demo.SLUG, "--rupees", "9.5"]) == 0
    assert "Rs 9.50" in capsys.readouterr().out
    cost = env.db.execute(
        "SELECT cost_per_km_paise FROM orgs WHERE slug = %s", (demo.SLUG,)
    ).fetchone()[0]
    assert cost == 950
    assert cli.main(["set-cost-per-km", "--org", "no-such-org", "--rupees", "8"]) == 1


def test_set_cost_per_van_day(env, monkeypatch, capsys) -> None:
    assert seed(monkeypatch, "--password-stdin") == 0
    assert cli.main(["set-cost-per-van-day", "--org", demo.SLUG, "--rupees", "2100"]) == 0
    assert "Rs 2,100.00" in capsys.readouterr().out
    cost = env.db.execute(
        "SELECT cost_per_vehicle_day_paise FROM orgs WHERE slug = %s", (demo.SLUG,)
    ).fetchone()[0]
    env.db.commit()
    assert cost == 210_000
    assert cli.main(["set-cost-per-van-day", "--org", demo.SLUG, "--rupees", "-1"]) == 1
    assert cli.main(["set-cost-per-van-day", "--org", demo.SLUG, "--rupees", "1800"]) == 0


# ------------------------------------------------------------------ --publish (#15)


@pytest.fixture
def quick_solver(monkeypatch) -> None:
    """The CLI's real optimize run, made quick: one start, a short cap, and no OSRM (a closed
    port: the matrix falls back to straight lines)."""
    monkeypatch.setenv("OPTIMIZE_STARTS", "1")
    monkeypatch.setenv("OPTIMIZE_MAX_TIME_S", "5")
    monkeypatch.setenv("OSRM_URL", "http://127.0.0.1:9")


def suresh_today(env: Env, access: str) -> dict:
    res = env.client.get("/v1/driver/today", headers={"Authorization": f"Bearer {access}"})
    assert res.status_code == 200, res.text
    return res.json()


def test_publish_gives_suresh_a_published_route_for_today(
    env, monkeypatch, capsys, quick_solver
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    assert cli.main(["seed-demo", "--password-stdin", "--publish"]) == 0
    out = capsys.readouterr().out
    assert "published:" in out and "Suresh Yadav (+919000021002) has" in out

    # One sign-in (a second code within the cooldown would be refused).
    access = env.driver_tokens(demo.FEATURED_DRIVER_PHONE)["accessToken"]
    today = suresh_today(env, access)
    route = today["route"]
    assert route is not None and route["stops"]
    assert [s["sequence"] for s in route["stops"]] == list(range(1, len(route["stops"]) + 1))
    stop = route["stops"][0]
    # Stop details have something to show: invented phones, the address and its pin.
    assert stop["customerPhone"].startswith("+91900003")
    assert stop["address"].startswith("House ") and stop["location"]
    assert route["vehicle"]["registrationNumber"].startswith("DL-1DM-")

    # A demo in progress: Suresh started and his phone sent pings (#17) on that route.
    auth = {"Authorization": f"Bearer {access}"}
    started = env.client.post(
        f"/v1/driver/routes/{route['id']}/start", json={"clientActionId": str(uuid.uuid4())},
        headers=auth,
    )  # fmt: skip
    assert started.status_code == 200, started.text
    pinged = env.client.post(
        "/v1/tracking/pings",
        json={"deviceId": f"demo-{uuid.uuid4().hex[:10]}", "routeId": route["id"],
              "pings": [{"time": env.clock().isoformat(), "lat": 28.55, "lng": 77.27}]},
        headers=auth,
    )  # fmt: skip
    # A demo org's phones never store GPS (#146), so the ping is ignored...
    assert pinged.status_code == 200 and pinged.json()["stored"] == 0
    # ...but the simulator's pings on the route are stored (`tracking.ingest`).
    env.db.execute(
        "INSERT INTO gps_pings (org_id, device_id, time, driver_id, route_id, location) "
        "SELECT r.org_id, 'sim-test', now(), r.driver_id, r.id, 'SRID=4326;POINT(77.27 28.55)' "
        "FROM routes r WHERE r.id = %s",
        (route["id"],),
    )
    env.db.commit()

    # Again (the next day, or after a messy demo): a fresh published plan, the old one gone
    # (with its pings, which would otherwise block deleting its routes).
    assert cli.main(["seed-demo", "--publish"]) == 0
    capsys.readouterr()
    again = suresh_today(env, access)["route"]
    assert again is not None and again["id"] != route["id"]
    org = env.db.execute("SELECT id FROM orgs WHERE slug = %s", (demo.SLUG,)).fetchone()[0]
    plans = env.db.execute(
        "SELECT status, demo_kind, count(*) FROM plans WHERE org_id = %s GROUP BY 1, 2 ORDER BY 1",
        (org,),
    ).fetchall()
    orders = env.db.execute("SELECT count(*) FROM orders WHERE org_id = %s", (org,)).fetchone()[0]
    env.db.commit()
    assert plans == [("draft", "practice", 1), ("published", "live", 1)]
    assert orders == 400  # with the practice plan's copies

    # --if-no-plan (pnpm dev:up): today is published, so it's left alone, started routes too.
    assert cli.main(["seed-demo", "--publish", "--if-no-plan"]) == 0
    assert "already has a published plan" in capsys.readouterr().out
    assert suresh_today(env, access)["route"]["id"] == again["id"]


def test_if_no_plan_seeds_a_day_without_one(env, monkeypatch, capsys) -> None:
    assert seed(monkeypatch, "--password-stdin", "--if-no-plan") == 0
    out = capsys.readouterr().out
    # Seeded (how many orders depends on what other tests left published today).
    assert "orders for 2026-11-19" in out and "already" not in out


def test_publish_needs_today(env, monkeypatch, capsys, quick_solver) -> None:
    assert seed(monkeypatch, "--password-stdin", "--publish") == 1  # DAY is in the past
    assert "--publish needs today's date" in capsys.readouterr().err


TRY_EMAIL = "try@demo-logistics.test"
TRY_PASSWORD = "try-the-demo-password-123"


def test_seed_demo_keeps_the_try_the_demo_dispatcher(env, monkeypatch, capsys) -> None:
    """#119: with DEMO_CONSOLE_* set, seed-demo keeps a dispatcher the console signs visitors in
    as. A dispatcher can plan, but not change the org's settings (retention) or its users."""
    monkeypatch.setenv("DEMO_CONSOLE_EMAIL", TRY_EMAIL)
    monkeypatch.setenv("DEMO_CONSOLE_PASSWORD", TRY_PASSWORD)
    assert seed(monkeypatch, "--password-stdin") == 0
    assert f"Try the demo: {TRY_EMAIL}" in capsys.readouterr().out
    assert counts(env)["users"] == 12  # the admin, 10 drivers and the demo dispatcher

    res = env.login(TRY_EMAIL, TRY_PASSWORD)
    assert res.status_code == 200, res.text
    assert res.json()["user"]["role"] == "dispatcher"
    api = Api(env, TRY_EMAIL, access=res.json()["accessToken"])
    assert api.get("/v1/depots").status_code == 200
    assert api.get("/v1/org/settings").status_code == 200
    admin_id = env.db.execute("SELECT id FROM users WHERE email = %s", (EMAIL,)).fetchone()[0]
    env.db.commit()
    refused = [
        api.patch("/v1/org/settings", {"podPhotoRetentionDays": 1}),
        api.patch("/v1/org/settings", {"gpsRetentionDays": 1}),
        api.get("/v1/users"),
        api.patch(f"/v1/users/{admin_id}", {"isActive": False}),
    ]
    assert [r.status_code for r in refused] == [403, 403, 403, 403]

    # A visitor can't keep the account: the next seed puts it back (role, active, password).
    env.db.execute(
        "UPDATE users SET role = 'org_admin', is_active = false, password_hash = 'x' "
        "WHERE email = %s",
        (TRY_EMAIL,),
    )
    env.db.commit()
    assert seed(monkeypatch) == 0
    again = env.login(TRY_EMAIL, TRY_PASSWORD)
    assert again.status_code == 200 and again.json()["user"]["role"] == "dispatcher"


def _org_rows(env: Env, org_id) -> dict[str, int]:
    out = {}
    for t in ("users", "drivers", "vehicles", "depots", "orders", "plans", "refresh_tokens"):
        out[t] = env.db.execute(
            f"SELECT count(*) FROM {t} WHERE org_id = %s", (org_id,)
        ).fetchone()[0]
    env.db.commit()
    return out


def test_reset_puts_the_demo_back_as_it_was_and_nothing_else(
    env, monkeypatch, capsys, quick_solver
) -> None:
    """#122: the nightly reset deletes what visitors did (their drivers, vans, users, orders,
    settings, photos, sessions, live positions) and reseeds; other orgs are untouched."""
    from app.storage import FakePhotoStore

    photos = FakePhotoStore()
    monkeypatch.setattr(cli, "_photo_store", lambda _settings: photos)
    monkeypatch.setenv("REDIS_KEY_PREFIX", env.settings.redis_key_prefix)  # the CLI's Redis keys
    monkeypatch.setenv("DEMO_CONSOLE_EMAIL", TRY_EMAIL)
    monkeypatch.setenv("DEMO_CONSOLE_PASSWORD", TRY_PASSWORD)
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    assert cli.main(["seed-demo", "--password-stdin", "--publish"]) == 0
    capsys.readouterr()
    org = env.db.execute("SELECT id FROM orgs WHERE slug = %s", (demo.SLUG,)).fetchone()[0]
    env.db.commit()
    fresh = _org_rows(env, org)
    other = seed_org(env.db)
    env.db.commit()
    other_before = _org_rows(env, other.org_id)

    # A visitor's day: a van, a driver, a user, an order, new settings, a photo, a session.
    try_access = env.login(TRY_EMAIL, TRY_PASSWORD).json()
    api = Api(env, TRY_EMAIL, access=try_access["accessToken"])
    depot = api.get("/v1/depots").json()[0]["id"]
    assert (
        api.post(
            "/v1/vehicles", {"registrationNumber": "DL-9ZZ-0001", "capacity": 5, "depotId": depot}
        ).status_code
        == 201
    )
    res = api.post("/v1/drivers", {"name": "Visitor Driver", "phone": "+919000099999"})
    assert res.status_code == 201, res.text
    env.db.execute(
        "INSERT INTO users (org_id, name, role, email) VALUES (%s, 'Someone', 'dispatcher', 'someone@visitor.test')",
        (org,),
    )
    env.db.execute(
        "UPDATE orgs SET gps_retention_days = 1, cost_per_km_paise = 1, late_grace_minutes = 60 WHERE id = %s",
        (org,),
    )
    env.db.commit()
    photos.put(f"pod/{org}/{uuid.uuid4()}/a.jpg")
    photos.put(f"pod/{other.org_id}/{uuid.uuid4()}/b.jpg")
    r = redis.Redis.from_url(str(env.settings.redis_url))
    live = f"{env.settings.redis_key_prefix}live:last:{org}"
    r.hset(live, "driver", "{}")
    assert _org_rows(env, org)["vehicles"] == fresh["vehicles"] + 1

    assert cli.main(["seed-demo", "--reset", "--publish"]) == 0
    out = capsys.readouterr().out
    assert (
        "reset demo-logistics" in out and "2 visitors' users" in out and "1 photos deleted" in out
    )

    after = _org_rows(env, org)
    assert after == {**fresh, "refresh_tokens": 0}  # the same rows, and everyone signed out
    settings = env.db.execute(
        "SELECT gps_retention_days, pod_photo_retention_days, cost_per_km_paise, late_grace_minutes, is_demo "
        "FROM orgs WHERE id = %s",
        (org,),
    ).fetchone()
    env.db.commit()
    assert settings == (90, 90, 800, 5, True)
    assert env.refresh(try_access["refreshToken"]).status_code == 401
    assert [k for k in photos.objects] == [
        k for k in photos.objects if k.startswith(f"pod/{other.org_id}/")
    ]
    assert len(photos.objects) == 1
    assert not r.exists(live)
    r.close()
    # Both accounts still sign in; today's plan is published again with all 200 orders.
    assert env.login(EMAIL, PASSWORD).status_code == 200
    assert env.login(TRY_EMAIL, TRY_PASSWORD).status_code == 200
    assert (
        env.db.execute(
            "SELECT count(*) FROM orders WHERE org_id = %s AND plan_id IS NOT NULL"
            " AND external_ref LIKE 'DEMO-%%'",
            (org,),
        ).fetchone()[0]
        == 200
    )
    env.db.commit()
    assert _org_rows(env, other.org_id) == other_before


def test_reset_refuses_an_org_that_is_not_a_demo(env, monkeypatch, capsys) -> None:
    assert seed(monkeypatch, "--password-stdin") == 0
    env.db.execute("UPDATE orgs SET is_demo = false WHERE slug = %s", (demo.SLUG,))
    env.db.commit()
    org = env.db.execute("SELECT id FROM orgs WHERE slug = %s", (demo.SLUG,)).fetchone()[0]
    env.db.commit()
    before = _org_rows(env, org)
    try:
        assert cli.main(["seed-demo", "--date", DAY, "--reset"]) == 1
        assert "isn't a demo org" in capsys.readouterr().err
        assert _org_rows(env, org) == before
    finally:
        env.db.execute("UPDATE orgs SET is_demo = true WHERE slug = %s", (demo.SLUG,))
        env.db.commit()


@pytest.mark.integration
def test_around_the_clock_adds_night_vans_and_splits_the_orders(env, monkeypatch, capsys) -> None:
    """#20: staggered day shifts, 4 night vans and drivers, the orders split between the day and
    the next date's night; a classic seed afterwards takes the night vans out of planning."""
    assert seed(monkeypatch, "--password-stdin", "--reset", "--around-the-clock") == 0
    assert "14 vans, 14 drivers, 200 orders" in capsys.readouterr().out  # after the reset
    org = env.db.execute("SELECT id FROM orgs WHERE slug = %s", (demo.SLUG,)).fetchone()[0]
    by_date = dict(
        env.db.execute(
            "SELECT delivery_date::text, count(*) FROM orders WHERE org_id = %s"
            " AND external_ref LIKE 'DEMO-%%' GROUP BY 1",
            (org,),
        ).fetchall()
    )
    assert by_date == {DAY: 160, "2026-11-20": 40}
    # The practice plan (#20): its own copy of the day's 160 stops, same windows, day vans only.
    practice = env.db.execute(
        "SELECT p.name, p.status, jsonb_array_length(p.vehicle_ids), count(o.id),"
        " count(*) FILTER (WHERE o.time_window_start_s = d.time_window_start_s)"
        " FROM plans p JOIN orders o ON o.plan_id = p.id"
        " JOIN orders d ON d.org_id = o.org_id"
        "  AND d.external_ref = 'DEMO-' || substr(o.external_ref, length('PRACTICE-') + 1)"
        " WHERE p.org_id = %s AND p.demo_kind = 'practice' GROUP BY 1, 2, 3",
        (org,),
    ).fetchall()
    assert practice == [(demo.PRACTICE_NAME, "draft", 10, 160, 160)]
    shifts = env.db.execute(
        "SELECT registration_number, shift_start_s, is_active FROM vehicles WHERE org_id = %s "
        "ORDER BY registration_number",
        (org,),
    ).fetchall()
    assert [s[1] for s in shifts] == [*demo.DAY_STARTS_S, *demo.NIGHT_STARTS_S]
    assert all(s[2] for s in shifts)
    env.db.commit()

    assert seed(monkeypatch) == 0
    assert "10 vans, 10 drivers, 200 orders" in capsys.readouterr().out
    active = env.db.execute(
        "SELECT registration_number, shift_start_s FROM vehicles WHERE org_id = %s AND is_active",
        (org,),
    ).fetchall()
    env.db.commit()
    assert len(active) == 10 and {s for _r, s in active} == {9 * 3600}


# ------------------------------------------------------------------ live and practice plans (#20)


def test_live_plans_are_view_only_for_visitors_and_the_practice_plan_is_theirs(
    env, monkeypatch, capsys, quick_solver
) -> None:
    """Try the demo (a dispatcher) can look at the plans the simulator drives but not change
    them; it optimizes, edits and publishes the practice plan, which never reaches a driver's
    app or Analytics. The admin can still change a live plan."""
    monkeypatch.setenv("DEMO_CONSOLE_EMAIL", TRY_EMAIL)
    monkeypatch.setenv("DEMO_CONSOLE_PASSWORD", TRY_PASSWORD)
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    assert cli.main(["seed-demo", "--password-stdin", "--publish"]) == 0
    assert "practice plan: 200 orders" in capsys.readouterr().out
    driver = env.driver_tokens(demo.FEATURED_DRIVER_PHONE)["accessToken"]
    live_route = suresh_today(env, driver)["route"]["id"]

    visitor = Api(env, TRY_EMAIL, access=env.login(TRY_EMAIL, TRY_PASSWORD).json()["accessToken"])
    admin = Api(env, EMAIL, access=env.login(EMAIL, PASSWORD).json()["accessToken"])
    day = suresh_today(env, driver)["date"]
    plans = {p["demoKind"]: p for p in visitor.get("/v1/plans", date=day).json()}
    live, practice = plans["live"], plans["practice"]
    assert (live["status"], live["viewOnly"]) == ("published", True)
    assert (practice["name"], practice["status"], practice["viewOnly"]) == (
        demo.PRACTICE_NAME, "draft", False,
    )  # fmt: skip
    assert admin.get(f"/v1/plans/{live['id']}").json()["viewOnly"] is False

    # Every change to the live plan is refused, with the note the planner shows.
    detail = visitor.get(f"/v1/plans/{live['id']}").json()
    route = detail["routesDetail"][0]
    v = {"version": detail["version"]}
    pid = live["id"]
    refused = [
        visitor.post(f"/v1/plans/{pid}/unpublish", v),
        visitor.post(f"/v1/plans/{pid}/optimize", v),
        visitor.post(f"/v1/plans/{pid}/publish", {**v, "acceptViolations": True}),
        visitor.post(f"/v1/plans/{pid}/undo", v),
        visitor.post(
            f"/v1/plans/{pid}/edits",
            {**v, "orderId": route["stops"][0]["orderId"], "toRouteId": None},
        ),
        visitor.put(f"/v1/plans/{pid}/routes/{route['id']}/driver", {**v, "driverId": None}),
        env.client.delete(f"/v1/plans/{pid}", headers=visitor.h),
    ]
    assert [r.status_code for r in refused] == [403] * 7
    assert {r.json()["error"]["code"] for r in refused} == {"demo_view_only"}
    assert refused[0].json()["error"]["message"].startswith("Live demo plan, view only.")
    assert visitor.get(f"/v1/plans/{pid}").json()["version"] == detail["version"]

    # The practice plan: optimize, take a stop off a route, publish.
    job = visitor.post(f"/v1/plans/{practice['id']}/optimize", {"timeLimitS": 2})
    assert job.status_code == 202, job.text
    mine = visitor.get(f"/v1/plans/{practice['id']}").json()
    assert mine["status"] == "ready" and mine["routesDetail"], mine["status"]
    order = next(r for r in mine["routesDetail"] if r["stops"])["stops"][0]["orderId"]
    moved = visitor.post(f"/v1/plans/{practice['id']}/edits",
                         {"version": mine["version"], "orderId": order, "toRouteId": None})  # fmt: skip
    assert moved.status_code == 200, moved.text
    published = visitor.post(f"/v1/plans/{practice['id']}/publish",
                             {"version": moved.json()["version"], "acceptViolations": True})  # fmt: skip
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "published"

    # ...and nothing reached the drivers: Suresh still has his live route, Analytics only the
    # live plan's routes.
    assert suresh_today(env, driver)["route"]["id"] == live_route
    stats = admin.get("/v1/analytics", start=day, end=day).json()
    assert stats["totals"]["routes"] == live["routes"], stats["totals"]

    # A plan a visitor creates is a practice plan too; the admin's is an ordinary one.
    depot = live["depot"]["id"]
    assert visitor.post("/v1/plans", {"date": day, "depotId": depot}).json()["demoKind"] == (
        "practice"
    )
    assert admin.post("/v1/plans", {"date": day, "depotId": depot}).json()["demoKind"] is None

    # The owner can still change a live plan (here: unpublish it, nothing has started).
    v = {"version": admin.get(f"/v1/plans/{pid}").json()["version"]}
    assert admin.post(f"/v1/plans/{pid}/unpublish", v).status_code == 200
