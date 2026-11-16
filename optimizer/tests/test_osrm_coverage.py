"""Checks that the running OSRM dataset covers all of Delhi NCR (issue #25).

Needs a live OSRM (skipped otherwise, e.g. in CI). These FAIL against the northern-zone
extract, which stops at the Uttar Pradesh border; use the delhi-ncr region (or full India).
"""

import json
import urllib.request

import pytest

pytestmark = pytest.mark.osrm

MAX_SNAP_M = 500

# name: (lat, lng)
NCR_PLACES = {
    "Connaught Place (Delhi)": (28.6139, 77.2090),
    "Gurugram (Haryana)": (28.4595, 77.0266),
    "Faridabad (Haryana)": (28.4089, 77.3178),
    "Noida Sector 18 (UP)": (28.5700, 77.3260),
    "Greater Noida (UP)": (28.4744, 77.5040),
    "Ghaziabad (UP)": (28.6692, 77.4538),
}


def _get(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=30) as res:
        return json.load(res)


@pytest.mark.parametrize("name", list(NCR_PLACES))
def test_place_snaps_to_a_nearby_road(osrm_url: str, name: str) -> None:
    lat, lng = NCR_PLACES[name]
    body = _get(f"{osrm_url}/nearest/v1/driving/{lng},{lat}")

    assert body["code"] == "Ok"
    snap = body["waypoints"][0]["distance"]
    assert snap < MAX_SNAP_M, f"{name} snapped {snap:.0f} m away: outside the map?"


def test_connaught_place_to_noida_table(osrm_url: str) -> None:
    (cp_lat, cp_lng), (no_lat, no_lng) = (
        NCR_PLACES["Connaught Place (Delhi)"],
        NCR_PLACES["Noida Sector 18 (UP)"],
    )
    body = _get(
        f"{osrm_url}/table/v1/driving/{cp_lng},{cp_lat};{no_lng},{no_lat}"
        "?annotations=distance,duration"
    )

    assert body["code"] == "Ok"
    for i, j in ((0, 1), (1, 0)):
        dist, dur = body["distances"][i][j], body["durations"][i][j]
        assert dist is not None and 10_000 < dist < 40_000, dist
        assert dur is not None and 10 * 60 < dur < 90 * 60, dur
