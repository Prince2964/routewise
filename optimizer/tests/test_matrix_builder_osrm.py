"""matrix_builder against a live OSRM. Skipped when OSRM isn't running (e.g. in CI)."""

import json
import random
import urllib.request

import pytest

from routewise_optimizer.matrix_builder import LatLng, build_matrix

pytestmark = pytest.mark.osrm


def _delhi_points(n: int, seed: int = 7) -> list[LatLng]:
    rng = random.Random(seed)
    return [LatLng(rng.uniform(28.45, 28.72), rng.uniform(77.00, 77.30)) for _ in range(n)]


def test_small_matrix_matches_direct_table_call(osrm_url: str) -> None:
    # Connaught Place, Gurugram, Faridabad. (Not Noida/Ghaziabad: they're in Uttar Pradesh,
    # which the northern-zone extract doesn't include.)
    pts = [LatLng(28.6139, 77.2090), LatLng(28.4595, 77.0266), LatLng(28.4089, 77.3178)]

    m = build_matrix(pts, osrm_url)

    coords = ";".join(f"{p.lng},{p.lat}" for p in pts)
    with urllib.request.urlopen(
        f"{osrm_url}/table/v1/driving/{coords}?annotations=distance,duration", timeout=30
    ) as res:
        body = json.load(res)

    assert m.source == "osrm"
    assert m.distance_m == [[round(v) for v in row] for row in body["distances"]]
    assert m.duration_s == [[round(v) for v in row] for row in body["durations"]]
    assert m.snap_distance_m is not None and all(d >= 0 for d in m.snap_distance_m)


def test_chunked_matrix_equals_single_request(osrm_url: str) -> None:
    pts = _delhi_points(150)

    single = build_matrix(pts, osrm_url, block_size=150)
    chunked = build_matrix(pts, osrm_url, block_size=50)  # 9 blocks

    assert single.source == chunked.source == "osrm"
    assert chunked.distance_m == single.distance_m
    assert chunked.duration_s == single.duration_s
    assert chunked.snap_distance_m == single.snap_distance_m
