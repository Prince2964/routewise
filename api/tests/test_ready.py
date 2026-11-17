"""GET /ready with fake checks: all up, one down, timeouts, concurrency."""

import asyncio
import time

from app.config import load_settings


async def ok() -> None:
    return None


async def refused() -> None:
    raise ConnectionRefusedError("connect to secret-host:5432 refused")


async def slow() -> None:
    await asyncio.sleep(5)


def test_all_up(make_client) -> None:
    res = make_client(ready_checks={"database": ok, "redis": ok}).get("/ready")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert set(body["checks"]) == {"database", "redis"}
    for check in body["checks"].values():
        assert check["status"] == "ok"
        assert check["durationMs"] >= 0
        assert "error" not in check


def test_one_down_is_503_and_names_only_the_error_type(make_client) -> None:
    res = make_client(ready_checks={"database": refused, "redis": ok}).get("/ready")
    assert res.status_code == 503
    body = res.json()
    assert body["status"] == "unavailable"
    assert body["checks"]["database"] == {
        "status": "error",
        "durationMs": body["checks"]["database"]["durationMs"],
        "error": "ConnectionRefusedError",
    }
    assert body["checks"]["redis"]["status"] == "ok"
    assert "secret-host" not in res.text


def test_timeout(make_client) -> None:
    settings = load_settings(app_env="test", ready_timeout_s=0.1)
    started = time.perf_counter()
    res = make_client(settings, ready_checks={"database": slow, "redis": ok}).get("/ready")
    assert time.perf_counter() - started < 2
    assert res.status_code == 503
    assert res.json()["checks"]["database"]["error"] == "timeout"


def test_checks_run_concurrently(make_client) -> None:
    async def nap() -> None:
        await asyncio.sleep(0.3)

    c = make_client(ready_checks={"database": nap, "redis": nap, "osrm": nap})
    started = time.perf_counter()
    assert c.get("/ready").status_code == 200
    assert time.perf_counter() - started < 0.8
