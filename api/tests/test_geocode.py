"""Geocoding providers (recorded responses only: no network), the area check, rate limiting
and the bake-off maths."""

import asyncio
import json
import time
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from app.geocode import Centroid, GeocodeResult, LatLng
from app.geocode.assess import assess, haversine_km
from app.geocode.bakeoff import Outcome, Place, read_places, report, summarize, write_places
from app.geocode.http import GeocoderUnavailable, LocalRateLimiter, redact
from app.geocode.providers import GoogleGeocoder, MapplsGeocoder, NominatimGeocoder

KEY = "AIzaSy-secret-test-key"
SAKET = LatLng(28.5286, 77.2193)


def client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def no_sleep(_: float) -> None:
    return None


def run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------------ Google


def google_ok(location_type="ROOFTOP", partial=False, postal="110017") -> dict:
    return {
        "status": "OK",
        "results": [
            {
                "geometry": {
                    "location": {"lat": 28.5286, "lng": 77.2193},
                    "location_type": location_type,
                },
                "partial_match": partial,
                "address_components": [
                    {"long_name": "Saket", "types": ["sublocality"]},
                    {"long_name": postal, "types": ["postal_code"]},
                ],
            }
        ],
    }


def test_google_maps_the_answer_and_restricts_to_india_and_the_pincode() -> None:
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen.update(dict(req.url.params))
        return httpx.Response(200, json=google_ok())

    g = GoogleGeocoder(client(handler), SecretStr(KEY))
    r = run(g.geocode("A-12 Saket", "110017"))
    assert r == GeocodeResult(SAKET, 0.95, "google", "110017")
    assert seen["components"] == "country:IN|postal_code:110017"
    assert seen["region"] == "in" and seen["key"] == KEY


@pytest.mark.parametrize(
    ("location_type", "partial", "confidence"),
    [
        ("RANGE_INTERPOLATED", False, 0.8),
        ("GEOMETRIC_CENTER", True, 0.4),
        ("APPROXIMATE", True, 0.1),
    ],
)
def test_google_confidence(location_type, partial, confidence) -> None:
    g = GoogleGeocoder(
        client(lambda r: httpx.Response(200, json=google_ok(location_type, partial))),
        SecretStr(KEY),
    )
    assert run(g.geocode("x", None)).confidence == confidence


def test_google_not_found_and_errors_never_show_the_key() -> None:
    g = GoogleGeocoder(
        client(lambda r: httpx.Response(200, json={"status": "ZERO_RESULTS"})), SecretStr(KEY)
    )
    assert run(g.geocode("nowhere", None)) is None
    denied = {"status": "REQUEST_DENIED", "error_message": "The provided API key is invalid."}
    g = GoogleGeocoder(client(lambda r: httpx.Response(200, json=denied)), SecretStr(KEY))
    with pytest.raises(GeocoderUnavailable) as exc:
        run(g.geocode("x", None))
    assert KEY not in str(exc.value)


def test_google_retries_server_errors_then_gives_up() -> None:
    calls = []

    def flaky(req: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(503) if len(calls) < 3 else httpx.Response(200, json=google_ok())

    g = GoogleGeocoder(client(flaky), SecretStr(KEY), retry_sleep=no_sleep)
    assert run(g.geocode("x", None)) is not None and len(calls) == 3

    g = GoogleGeocoder(client(lambda r: httpx.Response(429)), SecretStr(KEY), retry_sleep=no_sleep)
    with pytest.raises(GeocoderUnavailable, match="gave up"):
        run(g.geocode("x", None))


def test_transport_errors_are_redacted() -> None:
    def boom(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot connect to {req.url}")

    g = GoogleGeocoder(client(boom), SecretStr(KEY), retry_sleep=no_sleep)
    with pytest.raises(GeocoderUnavailable) as exc:
        run(g.geocode("x", None))
    assert KEY not in str(exc.value)
    assert redact(f"https://x/geocode?address=a&key={KEY}&access_token=t1") == (
        "https://x/geocode?address=a&key=***&access_token=***"
    )


# ------------------------------------------------------------------ Mappls

MAPPLS = {
    "copResults": {
        "houseNumber": "A-12", "locality": "Saket", "pincode": "110017",
        "latitude": "28.5286", "longitude": "77.2193", "geocodeLevel": "houseNumber",
        "confidenceScore": 0.8, "eLoc": "ABC123",
    }
}  # fmt: skip


def mappls(handler, **creds) -> MapplsGeocoder:
    return MapplsGeocoder(
        client(handler), geocode_url="https://search.example/geocode",
        token_url="https://auth.example/token", retry_sleep=no_sleep, **creds,
    )  # fmt: skip


def test_mappls_with_a_rest_key() -> None:
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen.update(dict(req.url.params))
        return httpx.Response(200, json=MAPPLS)

    r = run(mappls(handler, rest_key=SecretStr("rest-1")).geocode("A-12 Saket", "110017"))
    assert r == GeocodeResult(SAKET, 0.8, "mappls", "110017")
    assert seen["access_token"] == "rest-1" and seen["address"] == "A-12 Saket, 110017"


def test_mappls_level_when_there_is_no_score_and_list_answers() -> None:
    body = {
        "copResults": [
            {**MAPPLS["copResults"], "confidenceScore": None, "geocodeLevel": "locality"}
        ]
    }
    r = run(
        mappls(lambda q: httpx.Response(200, json=body), rest_key=SecretStr("k")).geocode("x", None)
    )
    assert r.confidence == 0.45
    empty = mappls(lambda q: httpx.Response(200, json={"copResults": []}), rest_key=SecretStr("k"))
    assert run(empty.geocode("x", None)) is None
    assert (
        run(mappls(lambda q: httpx.Response(204), rest_key=SecretStr("k")).geocode("x", None))
        is None
    )


def test_mappls_oauth_token_is_fetched_once_and_reused() -> None:
    hits = {"token": 0, "geocode": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/token":
            hits["token"] += 1
            assert b"client_secret=s3cret" in req.content
            return httpx.Response(200, json={"access_token": "tok-1", "expires_in": 86400})
        hits["geocode"] += 1
        assert req.headers["authorization"] == "bearer tok-1"
        return httpx.Response(200, json=MAPPLS)

    g = mappls(handler, client_id=SecretStr("id"), client_secret=SecretStr("s3cret"))
    run(g.geocode("a", None))
    run(g.geocode("b", None))
    assert hits == {"token": 1, "geocode": 2}


def test_mappls_auth_failure_is_unavailable() -> None:
    g = mappls(lambda q: httpx.Response(401, text="bad token"), rest_key=SecretStr("k"))
    with pytest.raises(GeocoderUnavailable, match="not authorised"):
        run(g.geocode("x", None))


# ------------------------------------------------------------------ Nominatim


def test_nominatim_identifies_itself_and_maps_rank_to_confidence() -> None:
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["ua"] = req.headers["user-agent"]
        seen.update(dict(req.url.params))
        return httpx.Response(200, json=[{"lat": "28.5286", "lon": "77.2193", "place_rank": 30,
                                          "address": {"postcode": "110 017"}}])  # fmt: skip

    g = NominatimGeocoder(
        client(handler), url="https://n.example/search", user_agent="RouteWise-test"
    )
    r = run(g.geocode("Select Citywalk, Saket", "110017"))
    assert r == GeocodeResult(SAKET, 0.9, "nominatim", "110017")
    assert seen["ua"] == "RouteWise-test" and seen["countrycodes"] == "in"
    for rank, conf in ((27, 0.75), (20, 0.5), (16, 0.3)):
        body = [{"lat": "28.5", "lon": "77.2", "place_rank": rank, "address": {}}]
        g = NominatimGeocoder(
            client(lambda q, b=body: httpx.Response(200, json=b)),
            url="https://n.example/search",
            user_agent="ua",
        )
        assert run(g.geocode("x", None)).confidence == conf
    g = NominatimGeocoder(
        client(lambda q: httpx.Response(200, json=[])),
        url="https://n.example/search",
        user_agent="ua",
    )
    assert run(g.geocode("x", None)) is None
    g = NominatimGeocoder(
        client(lambda q: httpx.Response(403)), url="https://n.example/search", user_agent="ua"
    )
    with pytest.raises(GeocoderUnavailable):
        run(g.geocode("x", None))


# ------------------------------------------------------------------ the area check

TRUSTED = Centroid(LatLng(28.5245, 77.2066), "test")
COARSE = Centroid(LatLng(28.5245, 77.2066), "geonames")


def result(confidence=0.9, pincode="110017", at=SAKET) -> GeocodeResult:
    return GeocodeResult(at, confidence, "x", pincode)


def a(r, centroid=TRUSTED, hint=None, pincode="110017"):
    return assess(r, pincode=pincode, centroid=centroid, min_confidence=0.7, centroid_hint_km=hint)


def test_area_check() -> None:
    assert a(result()).status == "ok" and a(result()).reason is None
    mismatch = a(result(pincode="110001"))
    assert (mismatch.status, mismatch.reason, mismatch.confidence) == (
        "low_confidence",
        "pincode_mismatch",
        0.3,
    )
    assert a(result(pincode=None)).status == "ok"  # provider didn't say: no mismatch
    assert a(result(0.5)).reason == "low_confidence"
    fallback = a(None)
    assert (fallback.status, fallback.reason, fallback.location) == (
        "pincode_fallback",
        "pincode_fallback",
        TRUSTED.location,
    )
    assert a(None, centroid=None).reason == "not_found"


def test_distance_hint_is_soft_and_skips_coarse_centroids() -> None:
    far = result(at=LatLng(28.70, 77.10))  # ~22 km from the centroid
    assert a(far).status == "ok"  # off by default
    assert a(far, hint=5).reason == "far_from_pincode"
    assert a(far, hint=5).confidence == 0.9  # a hint: confidence kept
    assert a(far, centroid=COARSE, hint=5).status == "ok"  # GeoNames: never
    assert round(haversine_km(TRUSTED.location, LatLng(28.70, 77.10)), 0) == 22


def test_local_rate_limiter_spaces_calls() -> None:
    async def go() -> float:
        lim = LocalRateLimiter(20)  # 50 ms apart
        t0 = time.monotonic()
        for _ in range(4):
            await lim.wait()
        return time.monotonic() - t0

    assert run(go()) >= 0.14


# ------------------------------------------------------------------ bake-off maths


def test_bakeoff_summary_and_report(tmp_path: Path) -> None:
    truth = LatLng(28.5286, 77.2193)
    by = ["manual", "osm_sampled", "", ""]
    places = [
        Place(str(i), f"P{i}", f"q{i}", "110017", truth, "osm", i < 2, by[i]) for i in range(4)
    ]
    outs = [
        Outcome(places[0], GeocodeResult(truth, 0.9, "m", "110017"), None, 100),
        Outcome(places[1], GeocodeResult(LatLng(28.5386, 77.2193), 0.5, "m", "110001"), None, 120),
        Outcome(places[2], None, None, 90),
        Outcome(places[3], None, "mappls: HTTP 500", 80),
    ]
    s = summarize("mappls", outs)
    assert (s.rows, s.found, s.near, s.failures) == (4, 2, 1, 1)
    assert (s.pincode_reported, s.pincode_match) == (2, 1)
    assert s.high == (1, 1) and s.low == (0, 1)
    md = report(
        {"mappls": outs}, {"geonames": [500.0, 3000.0]}, dataset="d.csv", terms={"mappls": "a | b"}
    )
    assert "| Within 200 m of truth | 50% (1/2) |" in md
    assert "## Verified rows (manual + osm_sampled)" in md and "| geonames | 2 |" in md
    assert "## Hand-placed rows only (verified_by=manual)" in md
    assert "Ground truth: 1 placed by hand (manual), 1 OSM points spot-checked (osm_sampled)" in md
    hand = md.split("## Hand-placed rows only")[1].split("##")[0]
    assert "| Places | 1 |" in hand and "| Within 200 m of truth | 100% (1/1) |" in hand

    f = tmp_path / "p.csv"
    write_places(f, places)
    assert read_places(f) == places
    assert (
        json.dumps(
            [
                p.name
                for p in read_places(Path(__file__).parents[1] / "bakeoff" / "delhi_ncr_places.csv")
            ]
        ).count('"')
        == 120
    )


def test_provider_settings_need_their_keys() -> None:
    from app.config import SettingsError, load_settings

    blank = {"mappls_rest_key": " ", "mappls_client_id": "", "mappls_client_secret": "",
             "google_maps_api_key": ""}  # fmt: skip
    with pytest.raises(SettingsError, match="MAPPLS_REST_KEY"):
        load_settings(app_env="test", geocoder="mappls", **blank)
    with pytest.raises(SettingsError, match="GOOGLE_MAPS_API_KEY"):
        load_settings(app_env="test", geocoder="google", **blank)
    ok = load_settings(app_env="test", geocoder="mappls", **{**blank, "mappls_rest_key": "k"})
    assert ok.mappls_rest_key.get_secret_value() == "k"
    nominatim = load_settings(app_env="test", geocoder="nominatim", geocode_rps=10)
    assert nominatim.geocode_rps == 1.0  # the public server's policy


def test_verified_rows_must_say_how(tmp_path: Path) -> None:
    f = tmp_path / "p.csv"
    f.write_text(
        "id,name,query,pincode,truth_lat,truth_lng,truth_source,verified,verified_by"
        + chr(10)
        + "1,A,a,110017,28.5,77.2,manual,yes,"
        + chr(10),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="verified_by"):
        read_places(f)
