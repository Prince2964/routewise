"""`python -m app.cli seed-demo` (#13): a ready-to-plan demo org, idempotent, and plannable."""

import io
import uuid

import pytest

from app import cli, demo
from tests.apienv import Env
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
    out["orders"] = env.db.execute(
        "SELECT count(*) FROM orders WHERE org_id = %s AND delivery_date = %s", (org, DAY)
    ).fetchone()[0]
    env.db.commit()
    return out


def test_seed_demo_is_idempotent_and_plannable(env, monkeypatch, capsys) -> None:
    assert seed(monkeypatch, "--password-stdin") == 0
    assert "200 orders for 2026-11-19" in capsys.readouterr().out
    first = counts(env)
    assert first == {
        "depots": 1, "vehicles": 10, "drivers": 10, "users": 11, "addresses": 200, "orders": 200,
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
    assert by_day == {"2026-11-20": 200}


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
    assert pinged.status_code == 200 and pinged.json()["stored"] == 1

    # Again (the next day, or after a messy demo): a fresh published plan, the old one gone
    # (with its pings, which would otherwise block deleting its routes).
    assert cli.main(["seed-demo", "--publish"]) == 0
    capsys.readouterr()
    again = suresh_today(env, access)["route"]
    assert again is not None and again["id"] != route["id"]
    org = env.db.execute("SELECT id FROM orgs WHERE slug = %s", (demo.SLUG,)).fetchone()[0]
    plans = env.db.execute(
        "SELECT status, count(*) FROM plans WHERE org_id = %s GROUP BY 1", (org,)
    ).fetchall()
    orders = env.db.execute("SELECT count(*) FROM orders WHERE org_id = %s", (org,)).fetchone()[0]
    env.db.commit()
    assert plans == [("published", 1)]
    assert orders == 200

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
