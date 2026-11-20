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
        legs = [{"distance": 1000.4 * (i + 1), "duration": 120.5} for i in range(len(pts) - 1)]
        geometry = {"type": "LineString", "coordinates": line}
        return {"code": "Ok", "routes": [{"geometry": geometry, "legs": legs}]}

    return fetch


def test_osrm_path_follows_the_roads() -> None:
    calls: list[str] = []
    path = build_route_path([DEPOT, A, B, DEPOT], "http://osrm", fetch=fake_route(calls))
    assert path.source == "osrm"
    assert len(calls) == 1 and "overview=full&geometries=geojson" in calls[0]
    assert path.points[0] == DEPOT and path.points[-1] == DEPOT
    assert len(path.points) == 7  # 4 waypoints + 3 bends
    # One leg per pair of waypoints, in whole meters and seconds (halves round up).
    assert path.legs == [(1000, 121), (2001, 121), (3001, 121)]


def test_long_routes_are_fetched_in_chunks_that_join_up() -> None:
    calls: list[str] = []
    stops = [LatLng(28.50 + i / 1000, 77.20) for i in range(7)]
    path = build_route_path(stops, "http://osrm", fetch=fake_route(calls), max_waypoints=3)
    assert len(calls) == 3  # [0 1 2] [2 3 4] [4 5 6]
    assert path.points[0] == stops[0] and path.points[-1] == stops[-1]
    # No duplicated joins: 7 waypoints + 6 bends.
    assert len(path.points) == 13
    assert len(path.legs) == 6  # 2 legs per chunk


def test_falls_back_to_straight_lines() -> None:
    def down(url: str, timeout: float) -> dict:
        raise OSError("refused")

    path = build_route_path([DEPOT, A, C], "http://osrm", fetch=down)
    assert path.source == "straight" and path.points == [DEPOT, A, C]
    bad = build_route_path([DEPOT, A], "http://osrm", fetch=lambda u, t: {"code": "NoRoute"})
    assert bad.source == "straight"
    assert build_route_path([DEPOT, A], None).source == "straight"


def test_straight_lines_estimate_each_leg_like_the_haversine_matrix() -> None:
    from routewise_optimizer.matrix_builder import haversine_matrix

    path = build_route_path([DEPOT, A, C], None)
    m = haversine_matrix([DEPOT, A, C])
    assert path.legs == [(m.distance_m[0][1], m.duration_s[0][1]),
                         (m.distance_m[1][2], m.duration_s[1][2])]  # fmt: skip
    assert build_route_path([DEPOT], None).legs == []


def test_a_route_without_legs_falls_back() -> None:
    def no_legs(url: str, timeout: float) -> dict:
        body = fake_route([])(url, timeout)
        del body["routes"][0]["legs"]
        return body

    assert build_route_path([DEPOT, A], "http://osrm", fetch=no_legs).source == "straight"
