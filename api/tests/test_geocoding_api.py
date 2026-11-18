"""Geocoding in the import (#11b): the shared cache across orgs, the area check, manual pins,
provider outages and usage counts. Uses an in-process fake provider; no network."""

import uuid

import psycopg
import pytest
from psycopg import errors

from app.geocode import FakeGeocoder, GeocodeResult, LatLng
from app.geocode.http import GeocoderUnavailable
from tests.apienv import Env, seed
from tests.conftest import sync_url
from tests.test_orders_api import DATE, Api

pytestmark = pytest.mark.integration


class Counting(FakeGeocoder):
    """The fake provider, counting calls, with no centroid lookup (pins near Connaught Place
    unless the test says otherwise)."""

    def __init__(self) -> None:
        async def no_centroid(_: str):
            return None

        super().__init__(no_centroid)


class Down:
    name = "down"

    async def geocode(self, address, pincode):
        raise GeocoderUnavailable("down: HTTP 401")


@pytest.fixture
def env(make_env) -> Env:
    e = make_env(geocoder="fake")
    e.jobs.ctx["geocoder"] = Counting()
    return e


def csv_bytes(rows: list[tuple[str, str, str]]) -> bytes:
    lines = ["Order,Address,Pincode"] + [f'{r},"{a}",{p}' for r, a, p in rows]
    return "\n".join(lines).encode()


def unique_rows(n: int, pincode: str = "110017", marker: str = "") -> list[tuple[str, str, str]]:
    tag = uuid.uuid4().hex[:6]
    return [(f"G{tag}-{i}", f"Flat {i}, Block {tag}, Saket{marker}", pincode) for i in range(n)]


def import_rows(api: Api, rows) -> dict:
    return api.commit(api.staged(csv_bytes(rows)))


def test_shared_cache_saves_the_next_org_a_call_and_stores_no_text(env) -> None:
    rows = unique_rows(3)
    a = Api(env, seed(env.db).dispatcher)
    first = import_rows(a, rows)
    assert (first["geocode"]["new"], env.jobs.ctx["geocoder"].calls) == (3, 3)

    b = Api(env, seed(env.db).dispatcher)
    second = import_rows(b, [(f"B-{r}", addr, pin) for r, addr, pin in rows])
    assert env.jobs.ctx["geocoder"].calls == 3  # no new calls
    assert (second["geocode"]["cached"], second["geocode"]["new"]) == (3, 0)

    cached = env.db.execute(
        "SELECT * FROM geocode_cache WHERE provider = 'fake' ORDER BY fetched_at DESC LIMIT 3"
    ).fetchall()
    cols = [d.name for d in env.db.execute("SELECT * FROM geocode_cache LIMIT 0").description]
    assert cols == ["address_key", "provider", "fetched_at", "found", "lat", "lng", "confidence",
                    "pincode", "expires_at"]  # fmt: skip
    assert all(len(r[0]) == 64 for r in cached)  # hashes only: no address text anywhere


def test_expired_cache_entries_are_looked_up_again(env) -> None:
    rows = unique_rows(2)
    api = Api(env, seed(env.db).dispatcher)
    import_rows(api, rows)
    # 30 days later (owner connection: the app role can't change cache rows).
    env.db.execute(
        "UPDATE geocode_cache SET expires_at = now() - interval '1 day' WHERE provider = 'fake'"
    )
    env.db.commit()
    other = Api(env, seed(env.db).dispatcher)
    import_rows(other, [(f"E-{r}", addr, pin) for r, addr, pin in rows])
    assert env.jobs.ctx["geocoder"].calls == 4


def test_app_role_can_only_read_and_insert_the_shared_cache(migrated_db) -> None:
    with psycopg.connect(sync_url(migrated_db.app)) as conn:
        conn.execute("SELECT count(*) FROM geocode_cache")
        conn.execute(
            "INSERT INTO geocode_cache (address_key, provider, found, expires_at) "
            "VALUES (%s, 'test', false, now())",
            ("a" * 64,),
        )
        for sql in ("UPDATE geocode_cache SET found = true", "DELETE FROM geocode_cache",
                    "UPDATE pincodes SET district = 'x'", "DELETE FROM pincodes"):  # fmt: skip
            with pytest.raises(errors.InsufficientPrivilege), conn.transaction():
                conn.execute(sql)
        conn.rollback()


def test_area_check_flags_a_pin_in_another_pincode(env) -> None:
    env.jobs.ctx["geocoder"] = FakeGeocoder(_no_centroid)
    api = Api(env, seed(env.db).dispatcher)
    done = import_rows(api, unique_rows(1, marker=" [elsewhere]"))
    assert done["geocode"]["low"] == 1
    order = api.get("/v1/orders", date=DATE, tab="needs_review").json()["items"][0]
    assert order["address"]["geocodeStatus"] == "low_confidence"
    assert order["address"]["geocodeReason"] == "pincode_mismatch"
    assert order["address"]["geocodeConfidence"] == 0.3


def test_distance_hint_applies_to_trusted_centroids_only(make_env) -> None:
    env = make_env(geocoder="fake", geocode_centroid_hint_km=0.01)  # 10 m: everything is "far"
    api = Api(env, seed(env.db).dispatcher)
    import_rows(api, unique_rows(1))  # 110017 in the test fixture: source "test" (trusted)
    order = api.get("/v1/orders", date=DATE).json()["items"][0]
    assert order["address"]["geocodeReason"] == "far_from_pincode"


def test_provider_outage_falls_back_and_says_so(env) -> None:
    env.jobs.ctx["geocoder"] = Down()
    api = Api(env, seed(env.db).dispatcher)
    done = import_rows(api, unique_rows(2))
    assert done["status"] == "done"
    assert done["geocode"]["approx"] == 2
    assert "unavailable" in done["error"]
    orders = api.get("/v1/orders", date=DATE).json()["items"]
    assert {o["address"]["geocodeReason"] for o in orders} == {"pincode_fallback"}


def test_a_dispatcher_fixes_a_pin_and_the_fix_is_reused(env) -> None:
    people = seed(env.db)
    api = Api(env, people.dispatcher)
    rows = unique_rows(1, marker=" [low]")
    import_rows(api, rows)
    order = api.get("/v1/orders", date=DATE, tab="needs_review").json()["items"][0]
    address_id = order["address"]["id"]

    res = api.patch(
        f"/v1/addresses/{address_id}/pin", {"location": {"lat": 28.5291, "lng": 77.2190}}
    )
    assert res.status_code == 200, res.text
    pin = res.json()
    assert (pin["geocodeStatus"], pin["geocodeReason"], pin["geocodeProvider"]) == (
        "manual",
        None,
        "manual",
    )
    assert pin["location"] == {"lat": 28.5291, "lng": 77.219}
    assert api.get("/v1/orders", date=DATE, tab="needs_review").json()["total"] == 0

    # The next import of the same address reuses the corrected pin, without a lookup.
    calls = env.jobs.ctx["geocoder"].calls
    again = import_rows(api, [(f"R-{r}", a, p) for r, a, p in rows])
    assert env.jobs.ctx["geocoder"].calls == calls and again["geocode"]["cached"] == 1
    # ...and the correction stays in this org: nothing manual in the shared cache.
    assert env.db.execute(
        "SELECT count(*) FROM geocode_cache WHERE provider = 'manual'"
    ).fetchone() == (0,)


def test_pin_corrections_are_checked(env) -> None:
    people = seed(env.db)
    api = Api(env, people.dispatcher)
    import_rows(api, unique_rows(1))
    address_id = api.get("/v1/orders", date=DATE).json()["items"][0]["address"]["id"]
    swapped = api.patch(
        f"/v1/addresses/{address_id}/pin", {"location": {"lat": 77.21, "lng": 28.52}}
    )
    assert swapped.status_code == 422 and "outside India" in swapped.json()["error"]["message"]
    other = Api(env, seed(env.db).admin)
    ok = {"location": {"lat": 28.53, "lng": 77.22}}
    assert other.patch(f"/v1/addresses/{address_id}/pin", ok).status_code == 404
    driver = Api(env, access=env.driver_tokens(people.driver_phone)["accessToken"])
    assert driver.patch(f"/v1/addresses/{address_id}/pin", ok).status_code == 403


def test_usage_is_counted_per_org_and_provider(env) -> None:
    people = seed(env.db)
    api = Api(env, people.dispatcher)
    rows = unique_rows(3)
    import_rows(api, rows)
    import_rows(api, [(f"U-{r}", a, p) for r, a, p in rows])  # all known now
    usage = env.db.execute(
        "SELECT provider, calls, cache_hits, known, fallbacks FROM geocode_usage WHERE org_id = %s",
        (people.org_id,),
    ).fetchall()
    assert usage == [("fake", 3, 0, 3, 0)]


def test_pincode_lookup(env) -> None:
    api = Api(env, seed(env.db).dispatcher)
    p = api.get("/v1/pincodes/110017").json()
    assert (p["pincode"], p["source"], p["district"]) == ("110017", "test", "South Delhi")
    assert api.get("/v1/pincodes/999999").status_code == 404


async def _no_centroid(_: str):
    return None


def test_fake_markers() -> None:
    import asyncio

    g = FakeGeocoder(_no_centroid)
    r = asyncio.run(g.geocode("x [elsewhere]", "110017"))
    assert isinstance(r, GeocodeResult) and r.pincode == "110001"
    assert isinstance(r.location, LatLng)
