"""POST /v1/tracking/pings (#17): the phone's GPS pings are stored in gps_pings (a resend is
ignored by device and time) and each driver's newest position is published to their org's live
channel in Redis, never to another org's, and never replacing a newer one."""

import json
import uuid
from datetime import datetime, timedelta

import pytest
import redis

from app import tracking
from tests.apienv import Env, error_code, seed
from tests.test_driver_actions import at_noon, one, signed_in
from tests.test_driver_today import build, driver_of
from tests.test_plan_publish import add_driver

pytestmark = pytest.mark.integration

PINGS = "/v1/tracking/pings"


def iso(env: Env, delta_s: float = 0) -> str:
    return (env.clock() + timedelta(seconds=delta_s)).isoformat()


def ping(env: Env, delta_s: float = 0, **over) -> dict:
    return {"time": iso(env, delta_s), "lat": 28.55, "lng": 77.27, "accuracyM": 8.5,
            "speedMps": 6.2, "headingDeg": 90.0, "batteryPct": 71, **over}  # fmt: skip


DEVICE = "install-1234abcd"


def send(env: Env, access: str, pings: list[dict], **body):
    body.setdefault("deviceId", env.device)
    body["pings"] = pings
    return env.client.post(PINGS, json=body, headers={"Authorization": f"Bearer {access}"})


@pytest.fixture(autouse=True)
def device(env) -> str:
    """Each test its own phone: tests share one database and all send pings at noon today."""
    env.device = f"install-{uuid.uuid4().hex[:12]}"
    return env.device


@pytest.fixture
def driver(env, people) -> str:
    return env.driver_tokens(people.driver_phone)["accessToken"]


def started(env: Env, built):
    """The route on the road (pings are linked to a route only once it has started)."""
    env.db.execute(
        "UPDATE routes SET status = 'in_progress', started_at = %s WHERE id = %s",
        (env.clock() - timedelta(hours=1), built.route),
    )
    env.db.commit()
    return built


@pytest.fixture
def route(env, people, driver):
    return started(env, build(env, people.org_id, driver_of(env, people), day=at_noon(env)))


@pytest.fixture
def live(env, people):
    """A subscriber on the driver's org's live channel."""
    r = redis.Redis.from_url(str(env.settings.redis_url))
    sub = r.pubsub(ignore_subscribe_messages=True)
    sub.subscribe(tracking.channel(env.settings.redis_key_prefix, people.org_id))
    sub.get_message(timeout=1)  # the subscribe confirmation
    yield sub
    sub.close()
    r.close()


def messages(sub) -> list[dict]:
    out = []
    while (m := sub.get_message(timeout=0.5)) is not None:
        out.append(json.loads(m["data"]))
    return out


def rows(env: Env, device: str | None = None) -> list[tuple]:
    found = env.db.execute(
        "SELECT time, driver_id, vehicle_id, route_id, ST_Y(location::geometry), "
        "ST_X(location::geometry), accuracy_m, speed_mps, heading_deg, battery_pct "
        "FROM gps_pings WHERE device_id = %s ORDER BY time",
        (device or env.device,),
    ).fetchall()
    env.db.commit()
    return found


def test_a_batch_is_stored_with_the_driver_route_and_van(env, people, driver, route, live) -> None:
    res = send(env, driver, [ping(env, -20), ping(env, -10, lat=28.56), ping(env)],
               routeId=str(route.route))  # fmt: skip
    assert res.status_code == 200, res.text
    assert res.json() == {"received": 3, "stored": 3, "duplicates": 0, "ignored": 0}

    stored = rows(env)
    assert len(stored) == 3
    (van,) = one(env, "SELECT vehicle_id FROM routes WHERE id = %s", route.route)
    me = driver_of(env, people)
    time, driver_id, vehicle_id, route_id, lat, lng, acc, speed, heading, battery = stored[1]
    assert (driver_id, vehicle_id, route_id) == (me, van, route.route)
    assert (lat, lng, acc, speed, heading, battery) == (28.56, 77.27, 8.5, 6.2, 90.0, 71)
    assert time == env.clock() - timedelta(seconds=10)

    # Only the newest ping of the batch goes to the live map.
    (pos,) = messages(live)
    assert pos == {
        "driverId": str(me), "routeId": str(route.route), "vehicleId": str(van),
        "time": pos["time"], "location": {"lat": 28.55, "lng": 77.27}, "accuracyM": 8.5,
        "speedMps": 6.2, "headingDeg": 90.0, "batteryPct": 71, "stillSince": pos["stillSince"],
    }  # fmt: skip
    # Back where it was 20 s ago, but it was 1 km away 10 s ago: still since this ping.
    assert datetime.fromisoformat(pos["stillSince"]) == datetime.fromisoformat(pos["time"])
    assert datetime.fromisoformat(pos["time"]) == env.clock()


def test_still_since_is_when_the_van_last_moved_away(env, driver, route, live) -> None:
    """#87 (long idle): since when every ping has been within 100 m of the newest."""
    near = 28.55 + 0.0005  # ~55 m north
    send(env, driver, [ping(env, -40 * 60, lat=28.60),  # far away 40 min ago
                       ping(env, -30 * 60), ping(env, -20 * 60, lat=near),
                       ping(env, -10 * 60, lat=28.60, accuracyM=500.0),  # a bad fix: ignored
                       ping(env)])  # fmt: skip
    (pos,) = messages(live)
    assert datetime.fromisoformat(pos["stillSince"]) == env.clock() - timedelta(minutes=30)

    env.clock.advance(60)  # moves 1 km: still since now
    send(env, driver, [ping(env, lat=28.56)])
    (pos,) = messages(live)
    assert datetime.fromisoformat(pos["stillSince"]) == env.clock()


def test_a_resend_is_ignored_and_not_published_again(env, driver, route, live) -> None:
    batch = [ping(env, -10), ping(env)]
    assert send(env, driver, batch, routeId=str(route.route)).json()["stored"] == 2
    assert len(messages(live)) == 1
    again = send(env, driver, batch + [ping(env, -5)], routeId=str(route.route))
    assert again.json() == {"received": 3, "stored": 1, "duplicates": 2, "ignored": 0}
    assert len(rows(env)) == 3
    assert messages(live) == []  # nothing newer than what the map has


def test_an_offline_backlog_is_stored_but_never_moves_the_van_back(env, driver, route, live):
    send(env, driver, [ping(env, lat=28.60)], routeId=str(route.route))
    assert [m["location"]["lat"] for m in messages(live)] == [28.60]
    late = send(env, driver, [ping(env, -3600, lat=28.40), ping(env, -1800, lat=28.45)])
    assert late.json()["stored"] == 2
    assert messages(live) == []
    prefix = env.settings.redis_key_prefix
    r = redis.Redis.from_url(str(env.settings.redis_url))
    try:
        (last,) = r.hvals(tracking.last_key(prefix, route_org(env, route)))
    finally:
        r.close()
    assert json.loads(last)["location"]["lat"] == 28.60


def route_org(env: Env, route) -> uuid.UUID:
    return one(env, "SELECT org_id FROM routes WHERE id = %s", route.route)[0]


def test_times_from_a_wrong_clock_are_ignored(env, driver, route) -> None:
    res = send(env, driver, [ping(env, 600), ping(env, -3 * 86400), ping(env, -30)])
    assert res.json() == {"received": 3, "stored": 1, "duplicates": 0, "ignored": 2}
    # Within the allowed skew, and two fixes with the same time are one ping.
    res = send(env, driver, [ping(env, 60), ping(env, 60, lat=28.7)], deviceId=f"{env.device}-2")
    assert res.json() == {"received": 2, "stored": 1, "duplicates": 0, "ignored": 1}


def test_a_route_that_is_not_mine_or_not_started_is_left_out(env, people, driver, route) -> None:
    other = started(env, build(env, people.org_id, uuid.UUID(add_driver(env, people.org_id, "Karan")),
                               day=at_noon(env)))  # fmt: skip
    # Mine, but not started: a route that can still be deleted (re-optimized, unpublished).
    planned = build(env, people.org_id, driver_of(env, people), day=at_noon(env))
    for route_id in (other.route, uuid.uuid4(), planned.route):
        res = send(env, driver, [ping(env, -len(rows(env)))], routeId=str(route_id))
        assert res.status_code == 200 and res.json()["stored"] == 1
    assert {(r[1], r[2], r[3]) for r in rows(env)} == {(driver_of(env, people), None, None)}


def test_another_org_never_hears_it(env, driver, route) -> None:
    other = seed(env.db)
    r = redis.Redis.from_url(str(env.settings.redis_url))
    sub = r.pubsub(ignore_subscribe_messages=True)
    sub.subscribe(tracking.channel(env.settings.redis_key_prefix, other.org_id))
    sub.get_message(timeout=1)
    try:
        assert send(env, driver, [ping(env)], routeId=str(route.route)).status_code == 200
        assert messages(sub) == []
        assert r.hlen(tracking.last_key(env.settings.redis_key_prefix, other.org_id)) == 0
    finally:
        sub.close()
        r.close()


def test_redis_down_still_stores_the_pings(env, driver, route, monkeypatch) -> None:
    async def broken(*a, **kw):
        raise redis.ConnectionError("down")

    monkeypatch.setattr(tracking, "publish", broken)
    res = send(env, driver, [ping(env)], routeId=str(route.route))
    assert res.status_code == 200 and res.json()["stored"] == 1


def test_drivers_only_and_bad_batches_are_refused(env, people, driver) -> None:
    at_noon(env)
    console = signed_in(env, lambda: env.tokens(people.dispatcher))
    assert send(env, console, [ping(env)]).status_code == 403
    assert env.client.post(PINGS, json={"deviceId": "install-1234abcd", "pings": []}).status_code \
        == 401  # fmt: skip
    for bad in (
        {"pings": []},
        {"pings": [ping(env)] * 501},
        {"pings": [ping(env, lat=91)]},
        {"pings": [ping(env, headingDeg=360)]},
        {"pings": [ping(env, batteryPct=101)]},
        {"pings": [ping(env)], "deviceId": "short"},
        {"pings": [ping(env)], "deviceId": "has spaces in it"},
    ):
        res = send(env, driver, **bad)
        assert res.status_code == 422, bad
        assert error_code(res) == "validation_error"
