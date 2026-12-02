"""The live map's WebSocket (#17, ADR 0003): single-use tickets bound to the user's org, the
Origin check, a snapshot then each new position, never another org's, and the 15-minute cap."""

import time
import uuid

import pytest
import redis
from starlette.websockets import WebSocketDisconnect

from app import live
from tests.apienv import Env, error_code, seed
from tests.test_driver_actions import at_noon, signed_in
from tests.test_driver_today import build, driver_of
from tests.test_tracking_pings import ping, started

pytestmark = pytest.mark.integration

ORIGIN = "http://localhost:3000"


def ticket(env: Env, access: str):
    return env.client.post("/v1/live/tickets", headers={"Authorization": f"Bearer {access}"})


def connect(env: Env, t: str | None, origin: str | None = ORIGIN):
    headers = {"origin": origin} if origin else {}
    url = "/v1/live" if t is None else f"/v1/live?ticket={t}"
    return env.client.websocket_connect(url, headers=headers)


def send_pings(env: Env, access: str, route_id, *pings, device: str | None = None):
    res = env.client.post(
        "/v1/tracking/pings",
        json={"deviceId": device or f"install-{uuid.uuid4().hex[:12]}", "routeId": str(route_id),
              "pings": list(pings)},
        headers={"Authorization": f"Bearer {access}"},
    )  # fmt: skip
    assert res.status_code == 200, res.text


@pytest.fixture
def dispatcher(env, people) -> str:
    return signed_in(env, lambda: env.tokens(people.dispatcher))


@pytest.fixture
def driver(env, people) -> str:
    return env.driver_tokens(people.driver_phone)["accessToken"]


@pytest.fixture
def route(env, people, driver):
    return started(env, build(env, people.org_id, driver_of(env, people), day=at_noon(env)))


def test_snapshot_then_each_new_position(env, people, dispatcher, driver, route) -> None:
    send_pings(env, driver, route.route, ping(env, -30, lat=28.50))
    res = ticket(env, dispatcher)
    assert res.status_code == 201, res.text
    body = res.json()
    assert len(body["ticket"]) >= 40 and "expiresAt" in body

    with connect(env, body["ticket"]) as ws:
        snap = ws.receive_json()
        assert snap["type"] == "snapshot"
        (pos,) = snap["positions"]
        assert pos["driverId"] == str(driver_of(env, people))
        assert pos["routeId"] == str(route.route)
        assert pos["location"] == {"lat": 28.50, "lng": 77.27}

        send_pings(env, driver, route.route, ping(env, -10, lat=28.51), ping(env, lat=28.52))
        msg = ws.receive_json()
        assert msg["type"] == "position"
        assert msg["position"]["location"]["lat"] == 28.52  # the newest of the batch only


def test_a_ticket_works_once(env, dispatcher) -> None:
    t = ticket(env, dispatcher).json()["ticket"]
    with connect(env, t) as ws:
        assert ws.receive_json()["type"] == "snapshot"
    for bad in (t, "made-up-ticket", None):
        with connect(env, bad) as ws, pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == live.CLOSE_TICKET_INVALID


def test_an_expired_ticket_is_refused(make_env, people) -> None:
    env = make_env(live_ticket_ttl_s=1)
    access = signed_in(env, lambda: env.tokens(seed(env.db).dispatcher))
    t = ticket(env, access).json()["ticket"]
    time.sleep(1.5)
    with connect(env, t) as ws, pytest.raises(WebSocketDisconnect) as closed:
        ws.receive_json()
    assert closed.value.code == live.CLOSE_TICKET_INVALID


def test_another_site_can_t_open_it(env, dispatcher) -> None:
    for origin in ("https://evil.example", None):
        t = ticket(env, dispatcher).json()["ticket"]
        with pytest.raises(WebSocketDisconnect) as refused, connect(env, t, origin=origin):
            pass
        assert refused.value.code == 1008
        # Refused before the ticket was looked at: the console's next try still has it.
        with connect(env, t) as ws:
            assert ws.receive_json()["type"] == "snapshot"


def test_another_org_never_sees_our_vans(env, people, driver, route) -> None:
    send_pings(env, driver, route.route, ping(env, -30))
    other = seed(env.db)
    t = ticket(env, signed_in(env, lambda: env.tokens(other.dispatcher))).json()["ticket"]
    with connect(env, t) as ws:
        assert ws.receive_json() == {"type": "snapshot", "positions": []}
        send_pings(env, driver, route.route, ping(env))
        # A position of their own arrives; ours never did.
        other_driver = signed_in(env, lambda: env.driver_tokens(other.driver_phone))
        theirs = started(env, build(env, other.org_id, driver_of(env, other), day=at_noon(env)))
        send_pings(env, other_driver, theirs.route, ping(env, lat=19.07, lng=72.87))
        msg = ws.receive_json()
        assert msg["position"]["routeId"] == str(theirs.route)


def test_the_connection_ends_with_the_session(make_env) -> None:
    env = make_env(live_session_max_s=0.5)
    access = signed_in(env, lambda: env.tokens(seed(env.db).dispatcher))
    with connect(env, ticket(env, access).json()["ticket"]) as ws:
        assert ws.receive_json()["type"] == "snapshot"
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == live.CLOSE_SESSION_ENDED


def test_tickets_are_for_the_console_only(env, driver) -> None:
    res = ticket(env, driver)
    assert res.status_code == 403 and error_code(res) == "forbidden"
    assert env.client.post("/v1/live/tickets").status_code == 401


def test_only_a_hash_of_the_ticket_is_kept(env, dispatcher) -> None:
    t = ticket(env, dispatcher).json()["ticket"]
    r = redis.Redis.from_url(str(env.settings.redis_url))
    try:
        keys = [k.decode() for k in r.scan_iter(f"{env.settings.redis_key_prefix}live:ticket:*")]
        assert keys and all(t not in k for k in keys)
        assert all(r.ttl(k) <= env.settings.live_ticket_ttl_s for k in keys)
    finally:
        r.close()


def test_redis_failing_closes_with_1011(env, dispatcher, monkeypatch) -> None:
    from app import tracking

    async def broken(*a, **kw):
        raise redis.ConnectionError("down")

    t = ticket(env, dispatcher).json()["ticket"]
    monkeypatch.setattr(tracking, "last_positions", broken)
    with connect(env, t) as ws, pytest.raises(WebSocketDisconnect) as closed:
        ws.receive_json()
    assert closed.value.code == live.CLOSE_UNAVAILABLE
