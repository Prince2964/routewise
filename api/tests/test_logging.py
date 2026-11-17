"""Request IDs and structured JSON logs."""

import json
import logging
import re

import pytest
from fastapi import APIRouter

from app.api import v1
from app.config import load_settings
from app.log import get_logger


def log_lines(out: str) -> list[dict]:
    return [json.loads(line) for line in out.splitlines() if line.startswith("{")]


def test_generates_a_request_id(client) -> None:
    rid = client.get("/health").headers["x-request-id"]
    assert re.fullmatch(r"[0-9a-f]{32}", rid)
    assert client.get("/health").headers["x-request-id"] != rid


def test_echoes_a_valid_incoming_request_id(client) -> None:
    res = client.get("/health", headers={"X-Request-ID": "lb-trace.42:abc-DEF_1"})
    assert res.headers["x-request-id"] == "lb-trace.42:abc-DEF_1"


@pytest.mark.parametrize("bad", ["x" * 129, "has space", "semi;colon", "<script>", ""])
def test_replaces_an_unsafe_incoming_request_id(client, bad) -> None:
    rid = client.get("/health", headers={"X-Request-ID": bad}).headers["x-request-id"]
    assert re.fullmatch(r"[0-9a-f]{32}", rid)


def test_every_log_line_in_a_request_carries_its_id(make_client, monkeypatch, capsys) -> None:
    router = APIRouter()

    @router.get("/work")
    async def work() -> dict:
        get_logger("app.test").info("doing work", item=7)
        return {}

    monkeypatch.setattr(v1, "ROUTERS", [router])
    c = make_client()
    capsys.readouterr()
    c.get("/v1/work", headers={"X-Request-ID": "req-1"})
    lines = log_lines(capsys.readouterr().out)

    work_line = next(x for x in lines if x["event"] == "doing work")
    assert work_line["request_id"] == "req-1"
    assert work_line["item"] == 7
    assert work_line["level"] == "info"
    assert work_line["logger"] == "app.test"
    assert "timestamp" in work_line

    access = next(x for x in lines if x["event"] == "request")
    assert access["request_id"] == "req-1"
    assert (access["method"], access["path"], access["status"]) == ("GET", "/v1/work", 200)
    assert access["duration_ms"] >= 0


def test_request_ids_do_not_leak_between_requests(client, capsys) -> None:
    client.get("/health", headers={"X-Request-ID": "first"})
    client.get("/health", headers={"X-Request-ID": "second"})
    access = [x for x in log_lines(capsys.readouterr().out) if x["event"] == "request"]
    assert [x["request_id"] for x in access][-2:] == ["first", "second"]


def test_stdlib_loggers_are_json_too(client, capsys) -> None:
    logging.getLogger("sqlalchemy.engine").warning("from stdlib")
    line = next(x for x in log_lines(capsys.readouterr().out) if x["event"] == "from stdlib")
    assert line["level"] == "warning"
    assert line["logger"] == "sqlalchemy.engine"


def test_console_format(make_client, capsys) -> None:
    c = make_client(load_settings(app_env="test", log_format="console"))
    c.get("/health")
    out = capsys.readouterr().out
    assert "request" in out and not out.lstrip().startswith("{")
