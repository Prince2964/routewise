"""Unit tests for matrix_builder. OSRM is replaced by a fake `fetch`; no network needed."""

import json
import logging
import math
import urllib.error
from urllib.parse import parse_qs, urlsplit

import pytest

from routewise_optimizer.matrix_builder import (
    EARTH_RADIUS_M,
    LatLng,
    build_matrix,
    haversine_m,
)
from routewise_optimizer.units import to_meters, to_seconds

OSRM = "http://osrm.test"


class FakeOsrm:
    """Answers /table requests from a deterministic 'true' matrix over known points.

    distance(i -> j) = 1000*i + j + 0.4 meters (0 on the diagonal); duration = distance / 10.
    The .4 checks that values are rounded to ints.
    """

    def __init__(self, points: list[LatLng]):
        self.index = {f"{p.lng:.6f},{p.lat:.6f}": i for i, p in enumerate(points)}
        self.urls: list[str] = []

    @staticmethod
    def dist(i: int, j: int) -> float:
        return 0.0 if i == j else 1000 * i + j + 0.4

    def __call__(self, url: str, timeout: float) -> dict:
        self.urls.append(url)
        parts = urlsplit(url)
        coords = parts.path.split("/table/v1/driving/")[1].split(";")
        if len(coords) < 2:  # like real OSRM
            return {
                "code": "InvalidOptions",
                "message": "Number of coordinates needs to be at least two.",
            }
        gidx = [self.index[c] for c in coords]  # KeyError here = wrong coordinate format
        q = parse_qs(parts.query)
        src = [gidx[int(k)] for k in q["sources"][0].split(";")]
        dst = [gidx[int(k)] for k in q["destinations"][0].split(";")]
        assert q["annotations"] == ["distance,duration"]
        dists = [[self.dist(i, j) for j in dst] for i in src]
        return {
            "code": "Ok",
            "distances": dists,
            "durations": [[d / 10 for d in row] for row in dists],
            "sources": [{"distance": 1.5 * i} for i in src],
        }


def grid(n: int) -> list[LatLng]:
    return [LatLng(20 + 0.001 * i, 75 + 0.002 * i) for i in range(n)]


def expected(n: int) -> tuple[list[list[int]], list[list[int]]]:
    d = [[to_meters(FakeOsrm.dist(i, j)) for j in range(n)] for i in range(n)]
    t = [[to_seconds(FakeOsrm.dist(i, j) / 10) for j in range(n)] for i in range(n)]
    return d, t


# ------------------------------------------------------------------ haversine maths


def test_haversine_one_degree_of_latitude() -> None:
    expected_m = 2 * math.pi * EARTH_RADIUS_M / 360  # ~111,195 m
    assert haversine_m(LatLng(0, 0), LatLng(1, 0)) == pytest.approx(expected_m, abs=0.01)
    assert haversine_m(LatLng(0, 0), LatLng(0, 1)) == pytest.approx(expected_m, abs=0.01)


def test_haversine_antipodal_is_half_circumference() -> None:
    assert haversine_m(LatLng(0, 0), LatLng(0, 180)) == pytest.approx(math.pi * EARTH_RADIUS_M)


def test_haversine_zero_and_symmetric() -> None:
    cp, ggn = LatLng(28.6139, 77.2090), LatLng(28.4595, 77.0266)
    assert haversine_m(cp, cp) == 0
    assert haversine_m(cp, ggn) == pytest.approx(haversine_m(ggn, cp))
    # Straight line CP <-> Gurugram is ~24.8 km.
    assert 24_000 < haversine_m(cp, ggn) < 25_500


def test_haversine_matrix_applies_detour_and_speed() -> None:
    a, b = LatLng(0, 0), LatLng(1, 0)
    m = build_matrix([a, b], detour_factor=1.5, avg_speed_kmh=36)
    straight = haversine_m(a, b)
    assert m.source == "haversine"
    assert m.snap_distance_m is None
    assert m.distance_m == [[0, to_meters(straight * 1.5)], [to_meters(straight * 1.5), 0]]
    # 36 km/h = 10 m/s
    assert m.duration_s[0][1] == to_seconds(straight * 1.5 / 10)


# ------------------------------------------------------------------ OSRM path


def test_coordinates_sent_as_lng_lat() -> None:
    cp, ggn = LatLng(28.6139, 77.2090), LatLng(28.4595, 77.0266)
    fake = FakeOsrm([cp, ggn])
    build_matrix([cp, ggn], OSRM, fetch=fake)
    assert "/table/v1/driving/77.209000,28.613900;77.026600,28.459500?" in fake.urls[0]


def test_accepts_tuples_and_dicts() -> None:
    pts = grid(3)
    fake = FakeOsrm(pts)
    mixed = [pts[0], (pts[1].lat, pts[1].lng), {"lat": pts[2].lat, "lng": pts[2].lng}]
    m = build_matrix(mixed, OSRM, fetch=fake)
    assert (m.distance_m, m.duration_s) == expected(3)


def test_invalid_coordinate_rejected() -> None:
    with pytest.raises(ValueError):
        build_matrix([LatLng(77.2, 28.6), LatLng(91, 0)], OSRM, fetch=FakeOsrm([]))


def test_small_input_is_one_request_with_int_values() -> None:
    pts = grid(5)
    fake = FakeOsrm(pts)
    m = build_matrix(pts, OSRM, fetch=fake)

    assert len(fake.urls) == 1
    assert m.source == "osrm"
    assert (m.distance_m, m.duration_s) == expected(5)
    assert all(isinstance(v, int) for row in m.distance_m + m.duration_s for v in row)
    assert m.snap_distance_m == [1.5 * i for i in range(5)]


def test_chunking_250_points_into_9_blocks_is_stitched_exactly() -> None:
    pts = grid(250)
    fake = FakeOsrm(pts)
    m = build_matrix(pts, OSRM, fetch=fake, block_size=100)

    assert len(fake.urls) == 9  # 3 source blocks x 3 destination blocks
    # No request carries more than two blocks' worth of coordinates.
    for url in fake.urls:
        assert len(urlsplit(url).path.split("/driving/")[1].split(";")) <= 200
    assert m.source == "osrm"
    assert (m.distance_m, m.duration_s) == expected(250)
    assert m.snap_distance_m == [1.5 * i for i in range(250)]


@pytest.mark.parametrize(
    ("n", "block_size"), [(201, 100), (101, 100), (3, 2), (21, 10), (5, 1), (2, 1)]
)
def test_no_single_point_block_when_one_point_is_left_over(n: int, block_size: int) -> None:
    # Regression: 201 points in blocks of 100 used to leave a 1-point block, which OSRM
    # rejects, silently turning the whole matrix into haversine.
    pts = grid(n)
    fake = FakeOsrm(pts)
    m = build_matrix(pts, OSRM, fetch=fake, block_size=block_size)

    assert m.source == "osrm"
    assert (m.distance_m, m.duration_s) == expected(n)
    assert m.snap_distance_m == [1.5 * i for i in range(n)]


@pytest.mark.parametrize(
    ("n", "size", "sizes"),
    [
        (0, 100, []),
        (1, 100, [1]),
        (100, 100, [100]),
        (101, 100, [51, 50]),
        (201, 100, [67, 67, 67]),
        (250, 100, [84, 83, 83]),
    ],
)
def test_blocks_are_balanced(n: int, size: int, sizes: list[int]) -> None:
    from routewise_optimizer.matrix_builder import _ranges

    blocks = _ranges(n, size)
    assert [len(b) for b in blocks] == sizes
    assert [i for b in blocks for i in b] == list(range(n))


def test_unroutable_pairs_filled_with_haversine(caplog: pytest.LogCaptureFixture) -> None:
    pts = grid(3)
    fake = FakeOsrm(pts)

    def with_gap(url: str, timeout: float) -> dict:
        body = fake(url, timeout)
        body["distances"][0][2] = None
        body["durations"][0][2] = None
        return body

    with caplog.at_level(logging.WARNING):
        m = build_matrix(pts, OSRM, fetch=with_gap)

    est = to_meters(haversine_m(pts[0], pts[2]) * 1.3)
    assert m.source == "osrm"
    assert m.distance_m[0][2] == est
    assert m.distance_m[2][0] == to_meters(FakeOsrm.dist(2, 0))  # other direction untouched
    assert "no route for 1 of 6 pairs" in caplog.text


@pytest.mark.parametrize("n", [0, 1])
def test_zero_or_one_point_needs_no_request(n: int) -> None:
    fake = FakeOsrm(grid(n))
    m = build_matrix(grid(n), OSRM, fetch=fake)
    assert fake.urls == []
    assert m.distance_m == [[0] * n for _ in range(n)]
    assert m.duration_s == [[0] * n for _ in range(n)]


def test_no_osrm_url_uses_haversine() -> None:
    m = build_matrix(grid(3))
    assert m.source == "haversine"
    assert m.distance_m[0][1] > 0


# ------------------------------------------------------------------ fallback


def _raise(exc: BaseException):
    def fetch(url: str, timeout: float) -> dict:
        raise exc

    return fetch


def _answer(body: object):
    return lambda url, timeout: body


@pytest.mark.parametrize(
    ("fetch", "reason"),
    [
        (_raise(TimeoutError("timed out")), "timed out"),
        (_raise(urllib.error.URLError(ConnectionRefusedError(10061, "refused"))), "refused"),
        (_raise(ConnectionResetError("reset")), "reset"),
        (_raise(json.JSONDecodeError("Expecting value", "", 0)), "Expecting value"),
        (_answer({"code": "TooBig", "message": "Too many table coordinates"}), "TooBig"),
        (_answer({"code": "Ok", "distances": [[0]], "durations": [[0]]}), "malformed"),
        (_answer(["not", "an", "object"]), "None"),
    ],
    ids=[
        "timeout",
        "conn-refused",
        "conn-reset",
        "bad-json",
        "non-ok-code",
        "malformed-table",
        "non-object",
    ],
)
def test_falls_back_to_haversine_and_warns(
    fetch, reason: str, caplog: pytest.LogCaptureFixture
) -> None:
    pts = grid(3)
    with caplog.at_level(logging.WARNING):
        m = build_matrix(pts, OSRM, fetch=fetch)

    assert m.source == "haversine"
    assert m.snap_distance_m is None
    assert m.distance_m == build_matrix(pts).distance_m
    assert "falling back to haversine" in caplog.text
    assert reason in caplog.text


def test_one_failed_block_falls_back_for_whole_matrix() -> None:
    pts = grid(250)
    fake = FakeOsrm(pts)
    calls = {"n": 0}

    def flaky(url: str, timeout: float) -> dict:
        calls["n"] += 1
        if calls["n"] == 5:
            raise TimeoutError("block timed out")
        return fake(url, timeout)

    m = build_matrix(pts, OSRM, fetch=flaky, block_size=100)
    assert m.source == "haversine"


def test_default_fetch_falls_back_when_nothing_listens() -> None:
    # Real urllib path: nothing listens on local port 9, so the connection is refused.
    m = build_matrix(grid(3), "http://127.0.0.1:9", timeout_s=2)
    assert m.source == "haversine"


def test_timeout_is_passed_to_fetch() -> None:
    seen: list[float] = []
    fake = FakeOsrm(grid(2))

    def spy(url: str, timeout: float) -> dict:
        seen.append(timeout)
        return fake(url, timeout)

    build_matrix(grid(2), OSRM, fetch=spy, timeout_s=7.5)
    assert seen == [7.5]
