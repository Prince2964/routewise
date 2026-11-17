"""Against real Postgres (PostGIS) and Redis. Skipped when they're down, except in CI
(REQUIRE_INTEGRATION=1)."""

import psycopg
import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api import v1
from app.config import load_settings
from app.deps import DbSession
from app.main import create_app

pytestmark = pytest.mark.integration


@pytest.fixture
def live_client(live_settings, monkeypatch):
    router = APIRouter()

    @router.get("/org")
    async def org(session: DbSession) -> dict:
        # What #9 will do for RLS: a transaction-local setting.
        await session.execute(text("SELECT set_config('app.org_id', '42', true)"))
        return {"org": await session.scalar(text("SELECT current_setting('app.org_id', true)"))}

    @router.get("/org-unset")
    async def org_unset(session: DbSession) -> dict:
        value = await session.scalar(text("SELECT current_setting('app.org_id', true)"))
        return {"org": value or None}

    @router.post("/write")
    async def write(session: DbSession) -> dict:
        await session.execute(text("INSERT INTO _api_skeleton_test (v) VALUES ('kept')"))
        return {}

    @router.post("/write-then-fail")
    async def write_then_fail(session: DbSession) -> None:
        await session.execute(text("INSERT INTO _api_skeleton_test (v) VALUES ('rolled back')"))
        raise RuntimeError("fail after write")

    @router.get("/values")
    async def values(session: DbSession) -> dict:
        rows = await session.execute(text("SELECT v FROM _api_skeleton_test ORDER BY v"))
        return {"values": [r[0] for r in rows]}

    @router.get("/postgis")
    async def postgis(session: DbSession) -> dict:
        return {"version": await session.scalar(text("SELECT postgis_version()"))}

    monkeypatch.setattr(v1, "ROUTERS", [router])
    with TestClient(create_app(live_settings), raise_server_exceptions=False) as c:
        yield c


@pytest.fixture
def scratch_table(live_settings):
    url = str(live_settings.database_url).replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS _api_skeleton_test")
        conn.execute("CREATE TABLE _api_skeleton_test (v text)")
        yield
        conn.execute("DROP TABLE IF EXISTS _api_skeleton_test")


def test_ready_with_real_services(live_client) -> None:
    res = live_client.get("/ready")
    assert res.status_code == 200, res.text
    checks = res.json()["checks"]
    assert {k: v["status"] for k, v in checks.items()} == {"database": "ok", "redis": "ok"}


def test_database_is_postgis(live_client) -> None:
    assert live_client.get("/v1/postgis").json()["version"]


def test_ready_reports_an_unreachable_database(live_settings) -> None:
    bad = load_settings(
        app_env="test",
        database_url="postgresql+psycopg://routewise:x@127.0.0.1:1/none",
        redis_url=str(live_settings.redis_url),
        ready_timeout_s=1,
    )
    with TestClient(create_app(bad)) as c:
        res = c.get("/ready")
    assert res.status_code == 503
    checks = res.json()["checks"]
    assert checks["database"]["status"] == "error"
    assert checks["redis"]["status"] == "ok"


def test_set_local_lasts_one_request(live_client) -> None:
    """Each request gets its own transaction, so a transaction-local setting (what #9 uses for
    RLS) can't carry over to the next request on the same pooled connection."""
    assert live_client.get("/v1/org").json() == {"org": "42"}
    for _ in range(3):
        assert live_client.get("/v1/org-unset").json() == {"org": None}


def test_session_commits_on_success_and_rolls_back_on_error(live_client, scratch_table) -> None:
    assert live_client.post("/v1/write").status_code == 200
    assert live_client.post("/v1/write-then-fail").status_code == 500
    assert live_client.get("/v1/values").json() == {"values": ["kept"]}
