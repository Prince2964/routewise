"""The customer's tracking link (#18): texted when the route starts and again when the stop is
next; the public page shows status, ETA and (only while next) the van, never another
customer's details; it expires 24 h after it's made, or an hour after the stop's outcome; one
IP can't hammer it."""

import hashlib
import uuid
from datetime import datetime, timedelta
from functools import partial

import pytest

from app import tracking_link
from app.config import load_settings
from app.jobs import JOBS
from tests import test_driver_actions as actions
from tests.apienv import Env, error_code
from tests.test_driver_actions import complete, deliver, iso, one, photo, set_cod, start
from tests.test_driver_end_route import end as end_route
from tests.test_driver_today import build, driver_of

driver = actions.driver

NOON = 12 * 3600


# ------------------------------------------------------------------ units (no database)


def test_tokens_are_unguessable_stable_and_bound_to_the_stop() -> None:
    settings = load_settings(app_env="test")
    org, stop = uuid.uuid4(), uuid.uuid4()
    t = tracking_link.token_for(settings, org, stop)
    assert tracking_link.TOKEN_RE.match(t) and len(t) == 22  # 128 bits, URL-safe
    assert t == tracking_link.token_for(settings, org, stop)
    assert t != tracking_link.token_for(settings, org, uuid.uuid4())
    assert t != tracking_link.token_for(settings, uuid.uuid4(), stop)
    other = load_settings(app_env="test", jwt_secret="another-secret-" + "x" * 32)
    assert t != tracking_link.token_for(other, org, stop)
    assert tracking_link.link_url(settings, t) == f"http://localhost:3000/t/{t}"


@pytest.mark.parametrize(
    ("planned", "window", "delay", "now", "expected"),
    [
        (45_000, None, 600, 40_000, 45_600),  # running 10 min late
        (45_000, None, -900, 40_000, 44_100),  # early
        (45_000, 46_800, -900, 40_000, 46_800),  # early, but the window isn't open: it waits
        (45_000, None, 0, 50_000, 50_000),  # never in the past
        (45_000, None, 0, None, 45_000),  # a later day: no "now" to clamp to
        (None, None, 0, 40_000, None),
    ],
)
def test_eta(planned, window, delay, now, expected) -> None:
    got = tracking_link.eta_s(planned_arrival_s=planned, window_start_s=window, delay_s=delay,
                              now_s=now)  # fmt: skip
    assert got == expected


# ------------------------------------------------------------------ with the API

pytestmark = pytest.mark.integration


@pytest.fixture
def route(env, people, driver):
    """Today's route planned from 12:00 IST (stops at 12:20, 12:40, 13:00; windows 10-12...)
    with the clock at 12:10, started then: 10 minutes late."""
    day = actions.at_noon(env)
    built = build(env, people.org_id, driver_of(env, people), day=day, start_s=NOON)
    env.clock.advance(600)
    return built


@pytest.fixture
def started(env, driver, route):
    assert start(env, driver, route.route, startedAt=iso(env)).status_code == 200
    return route


def sent(env: Env, kind: str) -> list[tuple[str, str, str, str]]:
    return [t for t in env.sms.tracking_links if t[3] == kind]


def token_of(env: Env, stop: uuid.UUID) -> str:
    (ref,) = one(
        env,
        "SELECT o.external_ref FROM orders o JOIN route_stops s ON s.order_id = o.id "
        "WHERE s.id = %s",
        stop,
    )
    url = next(u for _, u, r, k in env.sms.tracking_links if r == ref and k == "started")
    return url.rsplit("/", 1)[1]


def view(env: Env, token: str):
    return env.client.get(f"/v1/track/{token}")  # no login


def test_starting_the_route_texts_each_customer_a_link(env, people, driver, started) -> None:
    texts = sent(env, "started")
    assert len(texts) == 3
    for phone, url, _ref, _ in texts:
        assert phone.startswith("+91") and url.startswith("http://localhost:3000/t/")
    rows = env.db.execute(
        "SELECT route_stop_id, token_hash, sent_at, expires_at FROM tracking_links "
        "WHERE org_id = %s",
        (people.org_id,),
    ).fetchall()
    env.db.commit()
    assert {r[0] for r in rows} == set(started.stops)
    for stop, h, sent_at, expires in rows:
        token = token_of(env, stop)
        assert h == hashlib.sha256(token.encode()).digest()  # only the hash is kept
        assert sent_at == env.clock()
        assert expires == env.clock() + timedelta(hours=24)  # 24 h after the route started

    # Starting again (a resend from the outbox) texts nobody twice.
    assert start(env, driver, started.route, startedAt=iso(env)).status_code in (200, 409)
    assert len(sent(env, "started")) == 3


def test_the_page_shows_status_eta_and_only_this_customer(env, people, started) -> None:
    first, _, last = started.stops
    res = view(env, token_of(env, first))
    assert res.status_code == 200, res.text
    assert res.headers["cache-control"] == "no-store"
    body = res.json()
    assert body["status"] == "next" and body["stopsBefore"] == 0
    assert body["orgName"].startswith("Org ") and body["orderRef"].endswith("-1")
    assert body["timezone"] == "Asia/Kolkata"
    assert body["timeWindow"] == {"startS": 36_000, "endS": 43_200}
    # Planned 12:20, started 10 minutes late: 12:30.
    assert body["etaS"] == 12 * 3600 + 30 * 60
    assert body["destination"] == {"lat": 28.52, "lng": 77.22}  # their own pin
    assert body["van"] is None  # no GPS yet
    text = res.text
    for n in (2, 3):  # nothing about the other customers
        assert f"Customer {n}" not in text and f'-{n}"' not in text
    assert "Customer 1" not in text  # not even their own name

    later = view(env, token_of(env, last)).json()
    assert (later["status"], later["stopsBefore"]) == ("on_the_way", 2)
    assert later["etaS"] == 13 * 3600 + 10 * 60  # planned 13:00 + 10 min
    assert later["van"] is None  # never while the van is on its way to others


def test_the_van_shows_only_while_this_stop_is_next(env, people, driver, started) -> None:
    first, second, _ = started.stops
    van = one(env, "SELECT vehicle_id FROM routes WHERE id = %s", started.route)[0]
    env.db.execute(
        "INSERT INTO gps_pings (org_id, device_id, time, driver_id, vehicle_id, route_id, "
        "location) VALUES (%s, %s, %s, %s, %s, %s, 'SRID=4326;POINT(77.25 28.53)')",
        (people.org_id, f"dev-{uuid.uuid4().hex[:8]}", env.clock() - timedelta(seconds=30),
         driver_of(env, people), van, started.route),
    )  # fmt: skip
    env.db.commit()
    body = view(env, token_of(env, first)).json()
    assert body["van"]["location"] == {"lat": 28.53, "lng": 77.25}
    assert view(env, token_of(env, second)).json()["van"] is None

    env.clock.advance(11 * 60)  # an old position isn't shown
    assert view(env, token_of(env, first)).json()["van"] is None


def test_finishing_a_stop_texts_the_next_customer_once(env, people, driver, started) -> None:
    first, second, third = started.stops
    env.clock.advance(30 * 60)  # 12:40: stop 1 was planned to leave at 12:25
    cid = str(uuid.uuid4())
    res = complete(env, driver, first, clientActionId=cid, failureReason="refused",
                   capturedAt=iso(env))  # fmt: skip
    assert res.status_code == 200, res.text
    nxt = sent(env, "next")
    assert len(nxt) == 1 and nxt[0][2].endswith("-2")
    assert nxt[0][1].endswith(token_of(env, second))  # the same link as before

    # A resend of the same action, or another look, doesn't text again.
    assert complete(env, driver, first, clientActionId=cid, failureReason="refused",
                    capturedAt=iso(env)).status_code == 200  # fmt: skip
    assert len(sent(env, "next")) == 1

    done = view(env, token_of(env, first)).json()
    assert done["status"] == "failed" and done["etaS"] is None and done["van"] is None
    assert done["completedAt"] is not None and done["stopsBefore"] is None
    body = view(env, token_of(env, second)).json()
    assert body["status"] == "next"
    # Planned 12:40; stop 1 left 15 min after its planned 12:25: 12:55.
    assert body["etaS"] == 12 * 3600 + 55 * 60

    set_cod(env, second, 0)
    res = deliver(env, driver, second, photoKey=photo(env, driver, second))
    assert res.status_code == 200, res.text
    assert [t[2][-2:] for t in sent(env, "next")] == ["-2", "-3"]
    assert view(env, token_of(env, second)).json()["status"] == "delivered"
    assert view(env, token_of(env, third)).json()["status"] == "next"


def test_unknown_and_expired_links(env, started) -> None:
    for bad in ("x" * 22, "short", "a" * 21 + "!"):
        res = view(env, bad)
        assert (res.status_code, error_code(res)) == (404, "not_found")
    token = token_of(env, started.stops[0])
    env.clock.advance(24 * 3600 - 1)
    assert view(env, token).status_code == 200
    env.clock.advance(1)  # 24 h after the route started
    res = view(env, token)
    assert (res.status_code, error_code(res)) == (410, "link_expired")


def test_a_link_expires_an_hour_after_the_stop_s_outcome(env, people, driver, started) -> None:
    first, second, third = started.stops
    set_cod(env, first, 0)
    res = deliver(env, driver, first, photoKey=photo(env, driver, first), capturedAt=iso(env))
    assert res.status_code == 200, res.text
    token = token_of(env, first)
    body = view(env, token).json()
    assert body["status"] == "delivered"
    assert datetime.fromisoformat(body["expiresAt"]) == env.clock() + timedelta(hours=1)
    assert view(env, token_of(env, second)).json()["status"] == "next"  # others unchanged

    env.clock.advance(3600)
    res = view(env, token)
    assert (res.status_code, error_code(res)) == (410, "link_expired")
    assert view(env, token_of(env, second)).status_code == 200

    # Ending the route: the stops left (not attempted) expire an hour after the end.
    res = end_route(env, driver, started.route, completedAt=iso(env))
    assert res.status_code == 200, res.text
    for stop in (second, third):
        assert view(env, token_of(env, stop)).json()["status"] == "not_delivered"
    env.clock.advance(3600)
    for stop in (second, third):
        assert view(env, token_of(env, stop)).status_code == 410


def test_one_ip_can_t_hammer_the_page(make_env, people) -> None:
    env = make_env(track_views_per_ip_per_minute=2)
    statuses = [env.client.get(f"/v1/track/{'a' * 22}").status_code for _ in range(3)]
    assert statuses == [404, 404, 429]


def test_a_failed_text_can_be_sent_again(env, people, driver, route) -> None:
    env.sms.fail_tracking_links = True
    assert start(env, driver, route.route, startedAt=iso(env)).status_code == 200
    (unsent,) = one(
        env, "SELECT count(*) FROM tracking_links WHERE org_id = %s AND sent_at IS NULL",
        people.org_id,
    )  # fmt: skip
    assert unsent == 3
    env.sms.fail_tracking_links = False
    job = partial(JOBS["send_tracking_links"], env.jobs.ctx, org_id=str(people.org_id),
                  route_id=str(route.route))  # fmt: skip
    env.client.portal.call(job)  # on the app's event loop
    assert len(sent(env, "started")) == 3


def test_demo_orgs_never_use_the_real_sender(env, people, driver, route) -> None:
    env.db.execute("UPDATE orgs SET is_demo = true WHERE id = %s", (people.org_id,))
    env.db.commit()
    assert start(env, driver, route.route, startedAt=iso(env)).status_code == 200
    assert env.sms.tracking_links == []
    assert len(env.demo_sms.tracking_links) == 3


def test_route_links_for_the_demo_tools(env, people, started) -> None:
    job = partial(tracking_link.route_links, env.client.app.state.resources.sessions,
                  env.settings, people.org_id, started.route)  # fmt: skip
    links = env.client.portal.call(job)
    assert [url for _, url in links] == [u for _, u, _, _ in sent(env, "started")]
