"""App factory: health, /v1 mounting, OpenAPI docs, CORS."""

from fastapi import APIRouter

from app import __version__
from app.api import v1
from app.build_info import COMMIT, COMMIT_TIME
from app.config import load_settings


def test_health(client) -> None:
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {
        "status": "ok",
        "version": __version__,
        "commit": COMMIT,
        "commitTime": COMMIT_TIME,
    }
    assert COMMIT  # this checkout's commit, or "unknown" without git


def test_health_touches_no_dependencies(make_client) -> None:
    async def broken() -> None:
        raise ConnectionError("down")

    c = make_client(ready_checks={"database": broken})
    assert c.get("/health").status_code == 200
    assert c.get("/ready").status_code == 503


def test_feature_routers_are_mounted_under_v1(make_client, monkeypatch) -> None:
    router = APIRouter(prefix="/things")

    @router.get("")
    async def things() -> list[str]:
        return ["a"]

    monkeypatch.setattr(v1, "ROUTERS", [router])
    c = make_client()
    assert c.get("/v1/things").json() == ["a"]
    assert c.get("/things").status_code == 404


def test_openapi_docs(client) -> None:
    assert client.get("/docs").status_code == 200
    spec = client.get("/openapi.json").json()
    assert spec["info"] == {
        "title": "RouteWise API",
        "version": __version__,
        "description": "Route optimization and fleet management for India.",
    }
    assert {"/health", "/ready"} <= set(spec["paths"])
    assert "ErrorResponse" in spec["components"]["schemas"]
    ready = spec["paths"]["/ready"]["get"]["responses"]
    assert {"200", "503", "4XX", "5XX"} <= set(ready)


def test_docs_can_be_disabled(make_client) -> None:
    c = make_client(load_settings(app_env="test", docs_enabled=False))
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert c.get(path).status_code == 404


def test_cors_allows_configured_origin_and_exposes_request_id(make_client) -> None:
    c = make_client(load_settings(app_env="test", api_cors_origins="https://app.example"))
    ok = c.get("/health", headers={"Origin": "https://app.example"})
    assert ok.headers["access-control-allow-origin"] == "https://app.example"
    assert "x-request-id" in ok.headers["access-control-expose-headers"].lower()
    other = c.get("/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in other.headers
