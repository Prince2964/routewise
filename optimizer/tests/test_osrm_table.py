"""Integration tests against a running OSRM server (infra/docker-compose.yml).

Skipped automatically when OSRM is not reachable (e.g. in CI, which has no map data).
Point them at another server with OSRM_URL. Run only these with: pytest -m osrm
"""

import json
import os
import urllib.error
import urllib.request

import pytest

OSRM_URL = os.environ.get("OSRM_URL", "http://localhost:5000").rstrip("/")

# (lng, lat): OSRM's coordinate order.
CONNAUGHT_PLACE = (77.2090, 28.6139)
GURUGRAM = (77.0266, 28.4595)


def _get(path: str, timeout: float = 30) -> dict:
    with urllib.request.urlopen(f"{OSRM_URL}{path}", timeout=timeout) as res:
        return json.load(res)


def _osrm_up() -> bool:
    try:
        _get("/nearest/v1/driving/77.2090,28.6139", timeout=2)
        return True
    except (urllib.error.URLError, OSError, ValueError):
        return False


pytestmark = [
    pytest.mark.osrm,
    pytest.mark.skipif(not _osrm_up(), reason=f"OSRM not reachable at {OSRM_URL}"),
]


def _coords(points: list[tuple[float, float]]) -> str:
    return ";".join(f"{lng},{lat}" for lng, lat in points)


def test_table_connaught_place_gurugram() -> None:
    body = _get(
        f"/table/v1/driving/{_coords([CONNAUGHT_PLACE, GURUGRAM])}"
        "?annotations=distance,duration"
    )

    assert body["code"] == "Ok"
    distances, durations = body["distances"], body["durations"]
    assert len(distances) == len(durations) == 2
    assert all(len(row) == 2 for row in distances + durations)

    for i in range(2):
        assert distances[i][i] == 0
        assert durations[i][i] == 0

    # Road distance CP <-> Gurugram is roughly 25-35 km; allow a wide band for map changes.
    for i, j in ((0, 1), (1, 0)):
        assert 15_000 < distances[i][j] < 60_000, distances[i][j]
        assert 10 * 60 < durations[i][j] < 2 * 3600, durations[i][j]


def test_table_100_points_delhi_ncr() -> None:
    # 10x10 grid over Delhi NCR (Gurugram to East Delhi).
    points = [
        (76.98 + 0.035 * i, 28.42 + 0.035 * j) for i in range(10) for j in range(10)
    ]

    body = _get(f"/table/v1/driving/{_coords(points)}?annotations=distance,duration")

    assert body["code"] == "Ok"
    durations = body["durations"]
    assert len(durations) == 100
    assert all(len(row) == 100 for row in durations)
    # Every grid point should snap to a routable road; allow a tiny share of gaps.
    cells = [d for row in durations for d in row]
    assert sum(d is None for d in cells) / len(cells) < 0.01
