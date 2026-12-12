"""GET /v1/driver/today (#15): the signed-in driver's route for today, with its stops in order.

The contract from #14: a route is in a driver's app when its plan is `published`, the plan's
date is today in the org's timezone and `routes.driver_id` is that driver.
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from tests.apienv import Env, People, error_code, random_phone, seed
from tests.test_orders_api import Api
from tests.test_plan_edits import two_routes
from tests.test_plan_publish import add_driver, publish, set_driver, staffed, todays
from tests.test_plans_api import plans_env, plans_org

pytestmark = pytest.mark.integration

IST = ZoneInfo("Asia/Kolkata")
TODAY = "/v1/driver/today"


@dataclass
class Built:
    plan: uuid.UUID
    route: uuid.UUID
    stops: list[uuid.UUID] = field(default_factory=list)  # in route order


def driver_of(env: Env, people: People) -> uuid.UUID:
    return env.db.execute(
        "SELECT id FROM drivers WHERE user_id = %s", (people.driver_user_id,)
    ).fetchone()[0]


def today(env: Env) -> date:
    return env.clock().astimezone(IST).date()


def build(
    env: Env,
    org: uuid.UUID,
    driver: uuid.UUID | None,
    *,
    day: date,
    plan_status: str = "published",
    route_status: str = "planned",
    start_s: int = 9 * 3600,
    stops: int = 3,
) -> Built:
    """A plan with one route (a van of its own) and `stops` stops, inserted out of order."""
    db, tag = env.db, uuid.uuid4().hex[:4].upper()

    def one(sql: str, *args: object) -> uuid.UUID:
        return db.execute(sql, args).fetchone()[0]

    depot = one(
        "INSERT INTO depots (org_id, name, address, location) VALUES "
        "(%s, 'Okhla Hub', 'Okhla Phase III', 'SRID=4326;POINT(77.2730 28.5450)') RETURNING id",
        org,
    )
    van = one(
        "INSERT INTO vehicles (org_id, name, registration_number, vehicle_type, capacity, "
        "depot_id) VALUES (%s, 'Van', %s, 'Tata Ace Gold', 100, %s) RETURNING id",
        org, f"DL-1LA-{tag}", depot,
    )  # fmt: skip
    plan = one(
        "INSERT INTO plans (org_id, depot_id, plan_date, status) VALUES (%s, %s, %s, %s) "
        "RETURNING id",
        org, depot, day, plan_status,
    )  # fmt: skip
    route = one(
        "INSERT INTO routes (org_id, plan_id, vehicle_id, driver_id, status, planned_start_s, "
        "planned_end_s, planned_distance_m, planned_duration_s) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, 18500, 7200) RETURNING id",
        org, plan, van, driver, route_status, start_s, start_s + 7200,
    )  # fmt: skip
    built = Built(plan, route)
    for seq in range(1, stops + 1):
        address = one(
            "INSERT INTO addresses (org_id, raw_text, pincode, landmark, location) VALUES "
            "(%s, %s, '110017', 'Near Saket metro', %s) RETURNING id",
            org, f"House {seq}, Saket", f"SRID=4326;POINT({77.21 + seq / 100} 28.52)",
        )  # fmt: skip
        order = one(
            "INSERT INTO orders (org_id, address_id, external_ref, customer_name, customer_phone, "
            "delivery_date, demand, time_window_start_s, time_window_end_s, cod_amount_paise, "
            "notes, status, plan_id) VALUES (%s, %s, %s, %s, %s, %s, 2, 36000, 43200, %s, %s, "
            "'assigned', %s) RETURNING id",
            org, address, f"ORD-{tag}-{seq}", f"Customer {seq}", random_phone(), day,
            49900 if seq == 1 else 0, "Ring twice" if seq == 1 else None, plan,
        )  # fmt: skip
        built.stops.append(order)
    # Insert the stops last-first, so ordering by insertion would be wrong.
    ids = {}
    for seq in range(stops, 0, -1):
        ids[seq] = one(
            "INSERT INTO route_stops (org_id, route_id, order_id, sequence, planned_arrival_s, "
            "planned_departure_s) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            org, route, built.stops[seq - 1], seq, start_s + seq * 1200, start_s + seq * 1200 + 300,
        )  # fmt: skip
    built.stops = [ids[s] for s in range(1, stops + 1)]
    db.commit()
    return built


@pytest.fixture
def driver(env, people) -> str:
    return env.driver_tokens(people.driver_phone)["accessToken"]


def get(env: Env, access: str, **headers: str):
    return env.client.get(TODAY, headers={"Authorization": f"Bearer {access}", **headers})


# ------------------------------------------------------------------ the route


def test_no_route_yet(env, people, driver) -> None:
    res = get(env, driver)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["route"] is None
    assert body["date"] == today(env).isoformat()
    assert body["timezone"] == "Asia/Kolkata"
    assert datetime.fromisoformat(body["serverTime"]) == env.clock()


def test_todays_published_route_with_stops_in_order(env, people, driver) -> None:
    built = build(env, people.org_id, driver_of(env, people), day=today(env))
    res = get(env, driver)
    assert res.status_code == 200, res.text
    route = res.json()["route"]
    assert route["id"] == str(built.route) and route["planId"] == str(built.plan)
    assert route["status"] == "planned" and route["startedAt"] is None
    assert route["vehicle"]["vehicleType"] == "Tata Ace Gold"
    assert route["depot"]["name"] == "Okhla Hub"
    assert route["depot"]["location"] == pytest.approx({"lat": 28.545, "lng": 77.273})
    assert (route["plannedStartS"], route["plannedDistanceM"]) == (32400, 18500)

    stops = route["stops"]
    assert [s["id"] for s in stops] == [str(i) for i in built.stops]
    assert [s["sequence"] for s in stops] == [1, 2, 3]
    first = stops[0]
    assert first["status"] == "pending"
    assert first["customerName"] == "Customer 1" and first["customerPhone"].startswith("+91")
    assert first["address"] == "House 1, Saket"
    assert (first["landmark"], first["pincode"]) == ("Near Saket metro", "110017")
    assert first["location"] == pytest.approx({"lat": 28.52, "lng": 77.22})
    assert (first["timeWindowStartS"], first["timeWindowEndS"]) == (36000, 43200)
    assert first["plannedArrivalS"] == 32400 + 1200  # the ETA
    assert (first["codAmountPaise"], first["notes"]) == (49900, "Ring twice")
    assert stops[1]["codAmountPaise"] == 0


def test_only_published_plans_for_today(env, people, driver) -> None:
    me = driver_of(env, people)
    day = today(env)
    for status in ("draft", "ready", "optimizing", "failed"):
        build(env, people.org_id, me, day=day, plan_status=status)
    build(env, people.org_id, me, day=day - timedelta(days=1))
    build(env, people.org_id, me, day=day + timedelta(days=1))
    assert get(env, driver).json()["route"] is None


def test_only_my_route(env, people, driver) -> None:
    other = add_driver(env, people.org_id, "Pooja Verma")
    build(env, people.org_id, uuid.UUID(other), day=today(env))
    build(env, people.org_id, None, day=today(env))  # no driver yet
    assert get(env, driver).json()["route"] is None


def test_another_orgs_routes_are_invisible(env, people, driver) -> None:
    """RLS: the token's org scopes every query, whatever the IDs."""
    them = seed(env.db)
    build(env, them.org_id, driver_of(env, them), day=today(env))
    assert get(env, driver).json()["route"] is None
    theirs = env.driver_tokens(them.driver_phone)["accessToken"]
    assert get(env, theirs).json()["route"] is not None


def test_today_is_in_the_org_timezone(env, people, driver) -> None:
    """01:30 IST on the 23rd is still the 22nd in UTC: the app shows the 23rd's route."""
    env.clock.t = datetime(2026, 11, 22, 20, 0, tzinfo=UTC)
    build(env, people.org_id, driver_of(env, people), day=date(2026, 11, 22))
    mine = build(env, people.org_id, driver_of(env, people), day=date(2026, 11, 23))
    body = get(env, driver).json()
    assert body["date"] == "2026-11-23"
    assert body["route"]["id"] == str(mine.route)


def test_route_in_progress_comes_first(env, people, driver) -> None:
    """Two published plans (two depots) can both use a driver; the started one wins."""
    me = driver_of(env, people)
    build(env, people.org_id, me, day=today(env), start_s=8 * 3600)
    going = build(env, people.org_id, me, day=today(env), route_status="in_progress",
                  start_s=13 * 3600)  # fmt: skip
    assert get(env, driver).json()["route"]["id"] == str(going.route)


def test_earliest_route_not_done_comes_next(env, people, driver) -> None:
    me = driver_of(env, people)
    build(env, people.org_id, me, day=today(env), route_status="completed", start_s=7 * 3600)
    later = build(env, people.org_id, me, day=today(env), start_s=14 * 3600)
    sooner = build(env, people.org_id, me, day=today(env), start_s=10 * 3600)
    assert get(env, driver).json()["route"]["id"] == str(sooner.route)
    env.db.execute("UPDATE routes SET status = 'completed' WHERE id = %s", (sooner.route,))
    env.db.commit()
    assert get(env, driver).json()["route"]["id"] == str(later.route)


def test_stop_progress_is_shown(env, people, driver) -> None:
    built = build(env, people.org_id, driver_of(env, people), day=today(env),
                  route_status="in_progress")  # fmt: skip
    env.db.execute(
        "UPDATE route_stops SET status = 'delivered', completed_at = now() WHERE id = %s",
        (built.stops[0],),
    )
    env.db.commit()
    stops = get(env, driver).json()["route"]["stops"]
    assert [s["status"] for s in stops] == ["delivered", "pending", "pending"]
    assert stops[0]["completedAt"] is not None and stops[1]["completedAt"] is None


def test_a_stop_without_a_pin_has_no_location(env, people, driver) -> None:
    built = build(env, people.org_id, driver_of(env, people), day=today(env), stops=1)
    env.db.execute(
        "UPDATE addresses SET location = NULL WHERE id = (SELECT address_id FROM orders WHERE "
        "id = (SELECT order_id FROM route_stops WHERE id = %s))",
        (built.stops[0],),
    )
    env.db.commit()
    assert get(env, driver).json()["route"]["stops"][0]["location"] is None


# ------------------------------------------------------------------ access


def test_console_roles_get_403(env, people) -> None:
    for email in (people.admin, people.dispatcher):
        res = get(env, env.tokens(email)["accessToken"])
        assert res.status_code == 403 and error_code(res) == "forbidden"
    assert env.client.get(TODAY).status_code == 401


def test_a_driver_without_a_profile_gets_404(env) -> None:
    people = seed(env.db, driver_profile=False)
    res = get(env, env.driver_tokens(people.driver_phone)["accessToken"])
    assert res.status_code == 404 and error_code(res) == "not_found"


# ------------------------------------------------------------------ ETag


def test_unchanged_route_gets_304(env, people, driver) -> None:
    built = build(env, people.org_id, driver_of(env, people), day=today(env))
    first = get(env, driver)
    etag = first.headers["etag"]
    assert first.headers["cache-control"] == "private, no-cache"

    env.clock.advance(60)  # serverTime changes, the route doesn't
    again = get(env, driver, **{"If-None-Match": etag})
    assert again.status_code == 304 and again.content == b""
    assert again.headers["etag"] == etag
    assert get(env, driver, **{"If-None-Match": f'W/{etag}, "other"'}).status_code == 304

    env.db.execute("UPDATE route_stops SET status = 'arrived' WHERE id = %s", (built.stops[1],))
    env.db.commit()
    changed = get(env, driver, **{"If-None-Match": etag})
    assert changed.status_code == 200 and changed.headers["etag"] != etag
    assert changed.json()["route"]["stops"][1]["status"] == "arrived"


def test_one_drivers_etag_never_gets_another_driver_a_304(env, people, driver) -> None:
    """Same body (no route, same day), different drivers: the ETags differ, so a stale tag
    from another login on the same phone gets the full response."""
    other_id = add_driver(env, people.org_id, "Karan Mehta")
    other = env.driver_tokens(phone_of(env, other_id))["accessToken"]
    mine, theirs = get(env, driver), get(env, other)
    assert mine.json()["route"] is None and theirs.json()["route"] is None
    assert mine.headers["etag"] != theirs.headers["etag"]
    assert theirs.headers["cache-control"] == "private, no-cache"

    res = get(env, other, **{"If-None-Match": mine.headers["etag"]})
    assert res.status_code == 200 and res.json()["route"] is None


def test_a_route_moved_to_another_driver_gets_a_new_etag(env, people, driver) -> None:
    built = build(env, people.org_id, driver_of(env, people), day=today(env))
    first = get(env, driver)
    assert first.json()["route"]["id"] == str(built.route)

    other_id = add_driver(env, people.org_id, "Karan Mehta")
    env.db.execute(
        "UPDATE routes SET driver_id = %s WHERE id = %s", (uuid.UUID(other_id), built.route)
    )
    env.db.commit()
    other = env.driver_tokens(phone_of(env, other_id))["accessToken"]
    res = get(env, other, **{"If-None-Match": first.headers["etag"]})
    assert res.status_code == 200 and res.json()["route"]["id"] == str(built.route)
    assert res.headers["etag"] != first.headers["etag"]


# ------------------------------------------------------------------ through the console (#14)


def phone_of(env: Env, driver_id: str) -> str:
    return env.db.execute(
        "SELECT phone FROM drivers WHERE id = %s", (uuid.UUID(driver_id),)
    ).fetchone()[0]


@pytest.fixture
def planner(make_env):
    e = plans_env(make_env)
    return e, plans_org(e)


def test_publish_driver_change_and_unpublish_move_the_route(planner) -> None:
    """End to end with the console API: publish puts the route in its driver's app, a driver
    change moves it, unpublishing takes it away (the app shows it as withdrawn)."""
    env, (people, depot, _vans, api) = planner
    p = todays(env, api, depot)
    a, _ = two_routes(p)
    ravi_id = add_driver(env, people.org_id, "Ravi Kumar")
    p = set_driver(api, p, a["id"], ravi_id).json()
    p = staffed(env, people, api, p)
    ravi = Api(env, access=env.driver_tokens(phone_of(env, ravi_id))["accessToken"])
    assert ravi.get(TODAY).json()["route"] is None  # not published yet

    res = publish(api, p, acceptViolations=True)
    assert res.status_code == 200, res.text
    p = res.json()
    route = ravi.get(TODAY).json()["route"]
    assert route["id"] == a["id"]
    assert [s["id"] for s in route["stops"]] == [s["id"] for s in a["stops"]]

    new = add_driver(env, people.org_id, "Karan Mehta")
    p = set_driver(api, p, a["id"], new).json()
    assert ravi.get(TODAY).json()["route"] is None  # moved to Karan's app
    karan = Api(env, access=env.driver_tokens(phone_of(env, new))["accessToken"])
    assert karan.get(TODAY).json()["route"]["id"] == a["id"]

    res = api.post(f"/v1/plans/{p['id']}/unpublish", {"version": p["version"]})
    assert res.status_code == 200, res.text
    assert karan.get(TODAY).json()["route"] is None  # withdrawn


def test_the_response_has_no_delivery_code_field(env, people, driver) -> None:
    """#16: the customer's delivery code never reaches the driver app."""
    build(env, people.org_id, driver_of(env, people), day=today(env))
    res = get(env, driver)
    stops = res.json()["route"]["stops"]
    assert all(type(s["codeSent"]) is bool for s in stops)  # yes/no only
    assert all(s["demoCode"] is None for s in stops)  # only a visitor's demo route has one (#146)
    text = res.text.lower()
    assert "code" not in (
        text.replace("pincode", "").replace('"codesent":', "").replace('"democode":null', "")
    )
    assert "otp" not in text
