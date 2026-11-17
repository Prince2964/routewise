"""Every error has the same JSON shape (app.errors)."""

import pytest
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.api import v1
from app.errors import AppError, code_for


class Body(BaseModel):
    name: str
    count: int


@pytest.fixture
def errors_client(make_client, monkeypatch):
    router = APIRouter()

    @router.get("/app-error")
    async def app_error() -> None:
        raise AppError("vehicle is busy", code="vehicle_busy", status_code=409)

    @router.get("/http-error")
    async def http_error() -> None:
        raise HTTPException(403, "not your org", headers={"WWW-Authenticate": "Bearer"})

    @router.post("/validate")
    async def validate(body: Body) -> Body:
        return body

    @router.get("/boom")
    async def boom() -> None:
        raise RuntimeError("password=hunter2 leaked?")

    monkeypatch.setattr(v1, "ROUTERS", [router])
    return make_client(raise_server_exceptions=False)


def assert_shape(res, status: int, code: str) -> dict:
    assert res.status_code == status
    body = res.json()
    assert set(body) == {"error"}
    err = body["error"]
    assert err["code"] == code
    assert isinstance(err["message"], str) and err["message"]
    assert err["requestId"] == res.headers["x-request-id"]
    return err


def test_app_error(errors_client) -> None:
    err = assert_shape(errors_client.get("/v1/app-error"), 409, "vehicle_busy")
    assert err["message"] == "vehicle is busy"
    assert "details" not in err


def test_http_exception_keeps_message_and_headers(errors_client) -> None:
    res = errors_client.get("/v1/http-error")
    err = assert_shape(res, 403, "forbidden")
    assert err["message"] == "not your org"
    assert res.headers["www-authenticate"] == "Bearer"


def test_unknown_route(errors_client) -> None:
    assert_shape(errors_client.get("/v1/nope"), 404, "not_found")


def test_wrong_method(errors_client) -> None:
    assert_shape(errors_client.delete("/v1/app-error"), 405, "method_not_allowed")


def test_validation_error_lists_each_field(errors_client) -> None:
    res = errors_client.post("/v1/validate", json={"count": "many"})
    err = assert_shape(res, 422, "validation_error")
    by_loc = {tuple(d["loc"]): d for d in err["details"]}
    assert set(by_loc) == {("body", "name"), ("body", "count")}
    for d in err["details"]:
        assert set(d) == {"loc", "message", "type"}
    assert by_loc[("body", "name")]["type"] == "missing"


def test_malformed_json_is_a_validation_error(errors_client) -> None:
    res = errors_client.post(
        "/v1/validate", content=b"{not json", headers={"content-type": "application/json"}
    )
    assert_shape(res, 422, "validation_error")


def test_unhandled_error_is_500_without_leaking(errors_client, capsys) -> None:
    res = errors_client.get("/v1/boom", headers={"X-Request-ID": "boom-1"})
    err = assert_shape(res, 500, "internal_error")
    assert err["requestId"] == "boom-1"
    assert "hunter2" not in res.text
    line = next(x for x in capsys.readouterr().out.splitlines() if "unhandled error" in x)
    assert '"request_id": "boom-1"' in line
    assert "RuntimeError" in line and "Traceback" in line  # the full trace goes to the log


def test_codes() -> None:
    assert code_for(404) == "not_found"
    assert code_for(418) == "http_418"
