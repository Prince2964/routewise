"""Visitor sessions, "Try the driver app" (#146): demo only, capped, invented customers whose
codes the app shows, cash to collect, no GPS stored, and kept out of the demo's operations."""

import asyncio
import io
import re
import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app import cli, demo, simulate
from app.config import SettingsError, load_settings
from app.deps import create_resources
from app.driver import visitor
from tests.apienv import Env, error_code
from tests.test_config import PROD_DB, PROD_OWNER_DB, PROD_SECRET
from tests.test_plans_api import fake_osrm

pytestmark = pytest.mark.integration

IST = ZoneInfo("Asia/Kolkata")
URL = "/v1/auth/demo-driver"
PASSWORD = "demo-password-123"


@pytest.fixture
def seeded(make_env, migrated_db, monkeypatch):
    """The demo org, seeded and published for today (IST); visitor rows removed afterwards."""
    monkeypatch.setenv("DATABASE_URL", migrated_db.app)
    monkeypatch.setenv("MIGRATION_DATABASE_URL", migrated_db.owner)
    base = make_env(geocoder="fake")
    base.jobs.ctx["osrm_fetch"] = fake_osrm
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    today = datetime.now(IST).date().isoformat()
    assert cli.main(["seed-demo", "--date", today, "--password-stdin"]) == 0
    yield base
    db = base.db
    org = db.execute("SELECT id FROM orgs WHERE slug = %s", (demo.SLUG,)).fetchone()[0]
    stops = (
        "SELECT s.id FROM route_stops s JOIN routes r ON r.id = s.route_id "
        "JOIN plans p ON p.id = r.plan_id WHERE p.org_id = %s AND p.demo_kind = 'visitor'"
    )
    for table in ("pod", "delivery_codes", "tracking_links", "driver_actions"):
        db.execute(f"DELETE FROM {table} WHERE route_stop_id IN ({stops})", (org,))
    routes = (
        "SELECT r.id FROM routes r JOIN plans p ON p.id = r.plan_id "
        "WHERE p.org_id = %s AND p.demo_kind = 'visitor'"
    )
    db.execute(f"DELETE FROM driver_actions WHERE route_id IN ({routes})", (org,))
    db.execute(f"DELETE FROM route_stops WHERE route_id IN ({routes})", (org,))
    db.execute(f"DELETE FROM routes WHERE id IN ({routes})", (org,))
    db.execute("DELETE FROM orders WHERE org_id = %s AND external_ref LIKE 'VISIT-%%'", (org,))
    db.execute("DELETE FROM plans WHERE org_id = %s AND demo_kind = 'visitor'", (org,))
    visitors = "SELECT id FROM users WHERE org_id = %s AND name LIKE 'Visitor %%'"
    db.execute("DELETE FROM drivers WHERE org_id = %s AND name LIKE 'Visitor %%'", (org,))
    db.execute(f"DELETE FROM refresh_tokens WHERE user_id IN ({visitors})", (org,))
    db.execute(f"DELETE FROM users WHERE id IN ({visitors})", (org,))
    db.execute(
        "DELETE FROM vehicles WHERE org_id = %s AND registration_number LIKE 'VISIT-%%'", (org,)
    )
    db.execute("DELETE FROM depots WHERE org_id = %s AND name = %s", (org, visitor.DEPOT_NAME))
    db.commit()


def visitor_env(make_env, **over) -> Env:
    return make_env(geocoder="fake", driver_demo_enabled=True, **over)


def start_session(env: Env) -> str:
    res = env.client.post(URL)
    assert res.status_code == 200, res.text
    assert res.json()["user"]["role"] == "driver"
    return res.json()["accessToken"]


def today(env: Env, access: str) -> dict:
    res = env.get("/v1/driver/today", access)
    assert res.status_code == 200, res.text
    return res.json()["route"]


def post(env: Env, access: str, path: str, body: dict):
    return env.client.post(path, json=body, headers={"Authorization": f"Bearer {access}"})


def test_off_unless_enabled(make_env, seeded) -> None:
    env = make_env()
    assert env.client.get(URL).json() == {"available": False}
    res = env.client.post(URL)
    assert res.status_code == 404 and error_code(res) == "not_found"


def test_prod_refuses_it() -> None:
    with pytest.raises(SettingsError, match="driver_demo_enabled"):
        load_settings(
            app_env="prod", database_url=PROD_DB, migration_database_url=PROD_OWNER_DB,
            api_cors_origins="https://app.example", jwt_secret=PROD_SECRET,
            driver_demo_enabled=True,
        )  # fmt: skip


def test_a_visitor_gets_six_invented_stops_with_demo_codes_and_cash(make_env, seeded) -> None:
    env = visitor_env(make_env)
    assert env.client.get(URL).json() == {"available": True}
    route = today(env, start_session(env))
    assert route["visitor"] is True and route["demo"] is True
    stops = route["stops"]
    assert len(stops) == visitor.STOPS
    assert sorted(s["codAmountPaise"] for s in stops if s["codAmountPaise"]) == [45_000, 120_000]
    for s in stops:
        assert s["customerPhone"] is None  # nobody is ever texted
        assert s["codeSent"] is True and re.fullmatch(r"\d{4}", s["demoCode"])
        assert s["externalRef"].startswith(visitor.REF_PREFIX)
        assert s["plannedArrivalS"] is not None


def test_the_demo_code_works_and_three_wrong_tries_lock_it(make_env, seeded) -> None:
    env = visitor_env(make_env)
    access = start_session(env)
    route = today(env, access)
    first, second = route["stops"][0], route["stops"][1]
    check = "/v1/driver/stops/{}/check-code"
    res = post(env, access, check.format(first["id"]), {"code": first["demoCode"]})
    assert res.json()["result"] == "matched", res.text
    wrong = "0000" if second["demoCode"] != "0000" else "1111"
    results = [
        post(env, access, check.format(second["id"]), {"code": wrong}).json()["result"]
        for _ in range(3)
    ]
    assert results == ["wrong", "wrong", "locked"]


def test_delivering_stores_the_sample_photo_and_no_location(make_env, seeded) -> None:
    env = visitor_env(make_env)
    access = start_session(env)
    route = today(env, access)
    now = datetime.now(UTC)
    started = post(env, access, f"/v1/driver/routes/{route['id']}/start",
                   {"clientActionId": str(uuid.uuid4()), "startedAt": now.isoformat()})  # fmt: skip
    assert started.status_code == 200, started.text
    cod = next(s for s in route["stops"] if s["codAmountPaise"])
    res = post(env, access, f"/v1/driver/stops/{cod['id']}/complete", {
        "clientActionId": str(uuid.uuid4()), "outcome": "delivered",
        "capturedAt": (now + timedelta(seconds=5)).isoformat(),
        "location": {"lat": 28.53, "lng": 77.22}, "customerCode": cod["demoCode"],
        "codCollectedPaise": cod["codAmountPaise"],
    })  # fmt: skip
    assert res.status_code == 200, res.text
    key, located, code_status, cash = env.db.execute(
        "SELECT photo_key, location IS NOT NULL, code_status, cod_collected_paise FROM pod "
        "WHERE route_stop_id = %s",
        (cod["id"],),
    ).fetchone()
    env.db.commit()
    assert key in env.photos.objects and not located
    assert (code_status, cash) == ("verified", cod["codAmountPaise"])
    # The code is gone from the stop once it has an outcome.
    done = next(s for s in today(env, access)["stops"] if s["id"] == cod["id"])
    assert done["demoCode"] is None


def test_pings_from_a_demo_driver_are_never_stored(make_env, seeded) -> None:
    env = visitor_env(make_env)
    access = start_session(env)
    now = datetime.now(UTC).isoformat()
    res = post(env, access, "/v1/tracking/pings", {
        "deviceId": "install-visitor-1",
        "pings": [{"time": now, "lat": 28.55, "lng": 77.27, "accuracyM": 8.0}],
    })  # fmt: skip
    assert res.status_code == 200, res.text
    assert res.json() == {"received": 1, "stored": 0, "duplicates": 0, "ignored": 1}
    (n,) = env.db.execute(
        "SELECT count(*) FROM gps_pings WHERE device_id = 'install-visitor-1'"
    ).fetchone()
    env.db.commit()
    assert n == 0


def test_sessions_are_capped_per_ip(make_env, seeded) -> None:
    per_ip = visitor_env(make_env, driver_demo_per_ip_per_hour=1)
    start_session(per_ip)
    res = per_ip.client.post(URL)
    assert res.status_code == 429 and error_code(res) == "too_many_requests"


def test_sessions_are_capped_at_once(make_env, seeded) -> None:
    at_once = visitor_env(make_env, driver_demo_max_active=1)
    start_session(at_once)
    res = at_once.client.post(URL)
    assert res.status_code == 429 and error_code(res) == "demo_busy"


def test_visitor_routes_stay_out_of_the_demos_operations(make_env, seeded) -> None:
    """One published visitor plan for the day, view only for Try the demo, never taken for
    the day's plan, and never in Analytics."""
    env = visitor_env(make_env)
    org = env.db.execute("SELECT id FROM orgs WHERE slug = %s", (demo.SLUG,)).fetchone()[0]
    env.db.commit()
    day = datetime.now(IST).date()
    res = env.login("demo-admin@demo-logistics.test", PASSWORD)
    assert res.status_code == 200, res.text
    admin = res.json()["accessToken"]
    url = f"/v1/analytics?start={day}&end={day}"
    before = env.get(url, admin).json()["totals"]

    for _ in range(2):
        start_session(env)
    plans = env.db.execute(
        "SELECT p.id, status, name, (SELECT count(*) FROM routes r WHERE r.plan_id = p.id) "
        "FROM plans p WHERE org_id = %s AND demo_kind = 'visitor'",
        (org,),
    ).fetchall()
    env.db.commit()
    assert [p[1:] for p in plans] == [("published", visitor.PLAN_NAME, 2)]

    assert env.get(url, admin).json()["totals"] == before
    dispatcher = env.client.get(  # Try the demo is a dispatcher: view only here
        f"/v1/plans/{plans[0][0]}", headers={"Authorization": f"Bearer {admin}"}
    ).json()
    assert dispatcher["demoKind"] == "visitor"


def visitor_round(env: Env, now: datetime) -> tuple[list, list[str]]:
    """The simulator's visitor round (#146), as the API role."""
    published: list = []
    lines: list[str] = []

    async def go() -> None:
        resources = create_resources(env.settings)

        async def publish(org_id, pos) -> None:
            published.append(pos)

        try:
            await simulate.visitor_round(resources.sessions, publish, env.settings, now,
                                         lines.append)  # fmt: skip
        finally:
            await resources.aclose()

    asyncio.run(go())
    return published, lines


def test_the_van_is_at_its_last_stop_and_the_session_ends_on_time(make_env, seeded) -> None:
    env = visitor_env(make_env)
    tokens = env.client.post(URL).json()
    access = tokens["accessToken"]
    route = today(env, access)
    now = datetime.now(UTC)
    assert visitor_round(env, now)[0] == []  # not on the road yet: not on the map

    post(env, access, f"/v1/driver/routes/{route['id']}/start",
         {"clientActionId": str(uuid.uuid4()), "startedAt": now.isoformat()})  # fmt: skip
    (van,), _ = visitor_round(env, now)
    depot = route["depot"]["location"]
    assert (van.location.lat, van.location.lng) == pytest.approx((depot["lat"], depot["lng"]))
    first = route["stops"][0]
    res = post(env, access, f"/v1/driver/stops/{first['id']}/complete", {
        "clientActionId": str(uuid.uuid4()), "outcome": "failed",
        "failureReason": "customer_not_available", "capturedAt": now.isoformat(),
    })  # fmt: skip
    assert res.status_code == 200, res.text
    (van,), _ = visitor_round(env, now)
    at = first["location"]
    assert (van.location.lat, van.location.lng) == pytest.approx((at["lat"], at["lng"]))

    later = now + timedelta(seconds=env.settings.driver_demo_session_s + 60)
    published, lines = visitor_round(env, later)
    assert published == [] and any("session(s) ended" in line for line in lines), lines
    status, open_orders = env.db.execute(
        "SELECT r.status, (SELECT count(*) FROM route_stops s JOIN orders o ON o.id = s.order_id "
        "WHERE s.route_id = r.id AND o.status NOT IN ('cancelled', 'failed')) "
        "FROM routes r WHERE r.id = %s",
        (route["id"],),
    ).fetchone()
    env.db.commit()
    assert (status, open_orders) == ("completed", 0)  # cancelled, never "needs replanning"
    assert env.refresh(tokens["refreshToken"]).status_code == 401
