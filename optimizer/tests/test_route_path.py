"""Route paths from OSRM /route (faked: no network) and the straight-line fallback."""

import itertools
from urllib.parse import urlsplit

from routewise_optimizer.matrix_builder import LatLng, build_route_path

DEPOT = LatLng(28.5308, 77.2737)
A, B, C = LatLng(28.54, 77.24), LatLng(28.56, 77.21), LatLng(28.52, 77.20)


def fake_route(calls: list[str]):
    def fetch(url: str, timeout: float) -> dict:
        calls.append(url)
        coords = urlsplit(url).path.split("/driving/")[1].split(";")
        pts = [tuple(map(float, c.split(","))) for c in coords]  # (lng, lat)
        line = []
        for (x1, y1), (x2, y2) in itertools.pairwise(pts):
            line += [[x1, y1], [(x1 + x2) / 2, (y1 + y2) / 2 + 0.001]]  # a bend between stops
        line.append(list(pts[-1]))
        return {"code": "Ok", "routes": [{"geometry": {"type": "LineString", "coordinates": line}}]}

    return fetch


def test_osrm_path_follows_the_roads() -> None:
    calls: list[str] = []
    path = build_route_path([DEPOT, A, B, DEPOT], "http://osrm", fetch=fake_route(calls))
    assert path.source == "osrm"
    assert len(calls) == 1 and "overview=full&geometries=geojson" in calls[0]
    assert path.points[0] == DEPOT and path.points[-1] == DEPOT
    assert len(path.points) == 7  # 4 waypoints + 3 bends


def test_long_routes_are_fetched_in_chunks_that_join_up() -> None:
    calls: list[str] = []
    stops = [LatLng(28.50 + i / 1000, 77.20) for i in range(7)]
    path = build_route_path(stops, "http://osrm", fetch=fake_route(calls), max_waypoints=3)
    assert len(calls) == 3  # [0 1 2] [2 3 4] [4 5 6]
    assert path.points[0] == stops[0] and path.points[-1] == stops[-1]
    # No duplicated joins: 7 waypoints + 6 bends.
    assert len(path.points) == 13


def test_falls_back_to_straight_lines() -> None:
    def down(url: str, timeout: float) -> dict:
        raise OSError("refused")

    path = build_route_path([DEPOT, A, C], "http://osrm", fetch=down)
    assert path.source == "straight" and path.points == [DEPOT, A, C]
    bad = build_route_path([DEPOT, A], "http://osrm", fetch=lambda u, t: {"code": "NoRoute"})
    assert bad.source == "straight"
    assert build_route_path([DEPOT, A], None).source == "straight"
