"""Distance/duration matrices for the solver: OSRM `/table`, with a haversine fallback.

This is the only module in `routewise_optimizer` that does network I/O. HTTP access goes
through the `fetch` callable, so tests (and callers with their own HTTP stack) can replace it.

All outputs are integers (meters, seconds) because OR-Tools needs integer arc costs; the
conversion goes through `routewise_optimizer.units`.
"""

from __future__ import annotations

import http.client
import itertools
import json
import logging
import math
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Literal, NamedTuple

from routewise_optimizer.units import to_meters, to_seconds

logger = logging.getLogger(__name__)

EARTH_RADIUS_M = 6_371_008.8  # mean Earth radius (IUGG)

Fetch = Callable[[str, float], Mapping[str, Any]]
"""Takes (url, timeout_seconds) and returns the parsed JSON body. Raise on any failure."""


class LatLng(NamedTuple):
    """WGS84 point. Same field order as `LatLng` in packages/shared."""

    lat: float
    lng: float


@dataclass(frozen=True)
class Matrix:
    distance_m: list[list[int]]
    duration_s: list[list[int]]
    source: Literal["osrm", "haversine"]
    # How far OSRM moved each point to snap it onto the road network (meters).
    # Large values usually mean a bad geocode. None when the matrix came from haversine.
    snap_distance_m: list[float] | None = None


class OsrmError(RuntimeError):
    """OSRM answered, but not with a usable table (non-Ok code or malformed body)."""


# --------------------------------------------------------------------------- haversine


# The straight-line fallback's assumptions: roads are 1.3x the straight line, at 25 km/h.
DETOUR_FACTOR = 1.3
AVG_SPEED_KMH = 25.0


def haversine_m(a: LatLng, b: LatLng) -> float:
    """Great-circle distance in meters."""
    lat1, lng1, lat2, lng2 = map(math.radians, (a.lat, a.lng, b.lat, b.lng))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    )
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(h)))


def _estimate(a: LatLng, b: LatLng, detour_factor: float, avg_speed_kmh: float) -> tuple[int, int]:
    """Estimated road (distance_m, duration_s) between two points."""
    dist = haversine_m(a, b) * detour_factor
    return to_meters(dist), to_seconds(dist / (avg_speed_kmh / 3.6))


def haversine_matrix(
    points: Sequence[LatLng],
    *,
    detour_factor: float = DETOUR_FACTOR,
    avg_speed_kmh: float = AVG_SPEED_KMH,
) -> Matrix:
    n = len(points)
    dist = [[0] * n for _ in range(n)]
    dur = [[0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            d, t = _estimate(points[i], points[j], detour_factor, avg_speed_kmh)
            dist[i][j] = dist[j][i] = d
            dur[i][j] = dur[j][i] = t
    return Matrix(distance_m=dist, duration_s=dur, source="haversine")


# --------------------------------------------------------------------------- OSRM


def urllib_fetch(url: str, timeout: float) -> Mapping[str, Any]:
    """Default `Fetch`: GET + JSON decode with the standard library.

    OSRM answers bad requests with HTTP 400 and a JSON body containing its error code;
    urllib raises HTTPError for those, which build_matrix treats as a fallback trigger.
    """
    with urllib.request.urlopen(url, timeout=timeout) as res:
        return json.load(res)


def _coord(p: LatLng) -> str:
    return f"{p.lng:.6f},{p.lat:.6f}"  # OSRM wants lng,lat


def _block_url(osrm_url: str, points: Sequence[LatLng], src: range, dst: range) -> str:
    """URL for one block: `src` points as sources x `dst` points as destinations."""
    base = f"{osrm_url.rstrip('/')}/table/v1/driving/"
    if src == dst:
        coords = [points[i] for i in src]
        idx = ";".join(str(k) for k in range(len(src)))
        query = f"sources={idx}&destinations={idx}"
    else:
        coords = [points[i] for i in src] + [points[j] for j in dst]
        s = ";".join(str(k) for k in range(len(src)))
        d = ";".join(str(len(src) + k) for k in range(len(dst)))
        query = f"sources={s}&destinations={d}"
    return f"{base}{';'.join(_coord(p) for p in coords)}?{query}&annotations=distance,duration"


def _checked_table(body: Mapping[str, Any], rows: int, cols: int) -> Mapping[str, Any]:
    code = body.get("code") if isinstance(body, Mapping) else None
    if code != "Ok":
        msg = body.get("message", "") if isinstance(body, Mapping) else ""
        raise OsrmError(f"OSRM code {code!r} {msg}".strip())
    for key in ("distances", "durations"):
        table = body.get(key)
        if (
            not isinstance(table, list)
            or len(table) != rows
            or any(not isinstance(r, list) or len(r) != cols for r in table)
        ):
            raise OsrmError(f"OSRM response has a malformed '{key}' table")
    return body


def _ranges(n: int, size: int) -> list[range]:
    """Split 0..n into the fewest blocks of at most `size`, with sizes as equal as possible.

    E.g. 201 points in blocks of 100 -> 67, 67, 67 instead of 100, 100, 1, avoiding tiny
    leftover requests. (A 1-point block can still occur with very small `size`; the caller
    never sends one on its own, because OSRM rejects a table with a single coordinate.)
    """
    if n == 0:
        return []
    k = -(-n // size)  # ceil(n / size)
    base, extra = divmod(n, k)
    out, start = [], 0
    for b in range(k):
        end = start + base + (1 if b < extra else 0)
        out.append(range(start, end))
        start = end
    return out


def _osrm_matrix(
    points: Sequence[LatLng],
    osrm_url: str,
    fetch: Fetch,
    block_size: int,
    timeout_s: float,
    max_workers: int,
    detour_factor: float,
    avg_speed_kmh: float,
) -> Matrix:
    n = len(points)
    dist: list[list[int]] = [[0] * n for _ in range(n)]
    dur: list[list[int]] = [[0] * n for _ in range(n)]
    snap: list[float | None] = [None] * n
    # Skip 1-point diagonal blocks: OSRM rejects a single-coordinate table, and the only cell
    # (a point to itself) is 0 anyway. With n >= 2 each point is still a source in another block.
    blocks = [
        (s, d)
        for s in _ranges(n, block_size)
        for d in _ranges(n, block_size)
        if not (s == d and len(s) == 1)
    ]

    def run(block: tuple[range, range]) -> tuple[range, range, Mapping[str, Any]]:
        src, dst = block
        url = _block_url(osrm_url, points, src, dst)
        return src, dst, _checked_table(fetch(url, timeout_s), len(src), len(dst))

    # Any exception propagates out of .result() and makes the whole matrix fall back.
    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(blocks)))) as pool:
        results = [f.result() for f in [pool.submit(run, b) for b in blocks]]

    filled = 0
    for src, dst, body in results:
        for bi, i in enumerate(src):
            for bj, j in enumerate(dst):
                if i == j:
                    continue
                d, t = body["distances"][bi][bj], body["durations"][bi][bj]
                if d is None or t is None:  # OSRM found no route between this pair
                    d, t = _estimate(points[i], points[j], detour_factor, avg_speed_kmh)
                    filled += 1
                dist[i][j], dur[i][j] = to_meters(d), to_seconds(t)
        sources = body.get("sources")
        # Snap distance depends only on the point, so take it from the first block where the
        # point is a source.
        if isinstance(sources, list) and len(sources) == len(src):
            for bi, i in enumerate(src):
                wp = sources[bi]
                if snap[i] is None and isinstance(wp, Mapping):
                    snap[i] = float(wp.get("distance") or 0.0)

    if filled:
        logger.warning(
            "OSRM had no route for %d of %d pairs; used haversine estimates for those",
            filled,
            n * (n - 1),
        )
    return Matrix(
        distance_m=dist,
        duration_s=dur,
        source="osrm",
        snap_distance_m=[0.0 if d is None else d for d in snap],
    )


# --------------------------------------------------------------------------- public API


def _as_latlng(p: LatLng | Sequence[float] | Mapping[str, float]) -> LatLng:
    lat, lng = (p["lat"], p["lng"]) if isinstance(p, Mapping) else p
    lat, lng = float(lat), float(lng)
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise ValueError(f"invalid coordinate lat={lat}, lng={lng}")
    return LatLng(lat, lng)


def build_matrix(
    points: Iterable[LatLng | Sequence[float] | Mapping[str, float]],
    osrm_url: str | None = None,
    *,
    fetch: Fetch | None = None,
    block_size: int = 100,
    max_workers: int = 4,
    timeout_s: float = 30.0,
    detour_factor: float = DETOUR_FACTOR,
    avg_speed_kmh: float = AVG_SPEED_KMH,
) -> Matrix:
    """Build integer distance (m) and duration (s) matrices for `points`.

    Points are `LatLng(lat, lng)`, `(lat, lng)` tuples or `{"lat": .., "lng": ..}` dicts.

    Uses OSRM `/table` when `osrm_url` is given. Up to `block_size` points go in one request;
    larger inputs are split into `block_size` x `block_size` blocks (each request carries only
    its block's coordinates) fetched in parallel and stitched together. If any request fails
    (timeout, connection error, HTTP error, non-Ok code, malformed body), the whole matrix
    falls back to haversine x `detour_factor` at `avg_speed_kmh`, and a warning is logged.
    Individual pairs OSRM cannot route are filled with the same haversine estimate.
    """
    pts = [_as_latlng(p) for p in points]
    if block_size < 1:
        raise ValueError("block_size must be >= 1")

    if osrm_url and len(pts) > 1:
        try:
            return _osrm_matrix(
                pts,
                osrm_url,
                fetch or urllib_fetch,
                block_size,
                timeout_s,
                max_workers,
                detour_factor,
                avg_speed_kmh,
            )
        except (
            OsrmError,
            urllib.error.URLError,
            http.client.HTTPException,
            OSError,
            ValueError,
            KeyError,
            TypeError,
        ) as exc:
            logger.warning(
                "OSRM unavailable at %s (%s: %s); falling back to haversine for %d points",
                osrm_url,
                type(exc).__name__,
                exc,
                len(pts),
            )
    elif osrm_url:
        # 0 or 1 points: nothing to ask OSRM.
        n = len(pts)
        return Matrix([[0] * n for _ in range(n)], [[0] * n for _ in range(n)], "osrm", [0.0] * n)

    return haversine_matrix(pts, detour_factor=detour_factor, avg_speed_kmh=avg_speed_kmh)


# --------------------------------------------------------------------------- route paths


@dataclass(frozen=True)
class RoutePath:
    """The line a route follows, for drawing it on a map, and each leg's (distance_m,
    duration_s) between consecutive waypoints (len(waypoints) - 1 legs), for recalculating a
    route's times after an edit (#14)."""

    points: list[LatLng]
    # "osrm": along roads; "straight": straight lines between the stops (OSRM unavailable),
    # with legs estimated like `haversine_matrix`.
    source: Literal["osrm", "straight"]
    legs: list[tuple[int, int]]


def _route_url(osrm_url: str, points: Sequence[LatLng]) -> str:
    coords = ";".join(_coord(p) for p in points)
    return f"{osrm_url.rstrip('/')}/route/v1/driving/{coords}?overview=full&geometries=geojson"


def _chunks(points: Sequence[LatLng], size: int) -> list[Sequence[LatLng]]:
    """Consecutive chunks of at most `size` waypoints that share their end points, so the
    pieces join up: [a b c d e] in 3s -> [a b c], [c d e]."""
    if len(points) <= size:
        return [points]
    out, start = [], 0
    while start < len(points) - 1:
        out.append(points[start : start + size])
        start += size - 1
    return out


def build_route_path(
    waypoints: Iterable[LatLng | Sequence[float] | Mapping[str, float]],
    osrm_url: str | None = None,
    *,
    fetch: Fetch | None = None,
    timeout_s: float = 30.0,
    max_waypoints: int = 100,
) -> RoutePath:
    """The road path through `waypoints` in order (depot, stops..., depot) from OSRM `/route`,
    in chunks of `max_waypoints`. If OSRM is unavailable or fails, straight lines between the
    waypoints, marked "straight"."""
    pts = [_as_latlng(p) for p in waypoints]
    if max_waypoints < 2:
        raise ValueError("max_waypoints must be >= 2")
    if osrm_url and len(pts) > 1:
        try:
            path: list[LatLng] = []
            legs: list[tuple[int, int]] = []
            for chunk in _chunks(pts, max_waypoints):
                body = (fetch or urllib_fetch)(_route_url(osrm_url, chunk), timeout_s)
                if (
                    not isinstance(body, Mapping)
                    or body.get("code") != "Ok"
                    or not body.get("routes")
                ):
                    raise OsrmError(
                        f"OSRM route code {body.get('code') if isinstance(body, Mapping) else None!r}"
                    )
                route = body["routes"][0]
                coords = route["geometry"]["coordinates"]
                piece = [LatLng(float(lat), float(lng)) for lng, lat in coords]
                path.extend(piece[1:] if path and piece and piece[0] == path[-1] else piece)
                if len(route["legs"]) != len(chunk) - 1:
                    raise OsrmError(f"{len(route['legs'])} legs for {len(chunk)} waypoints")
                legs += [
                    (to_meters(float(leg["distance"])), to_seconds(float(leg["duration"])))
                    for leg in route["legs"]
                ]
            if len(path) >= 2:
                return RoutePath(path, "osrm", legs)
        except (
            OsrmError,
            urllib.error.URLError,
            http.client.HTTPException,
            OSError,
            ValueError,
            KeyError,
            TypeError,
            IndexError,
        ) as exc:
            logger.warning(
                "OSRM route unavailable at %s (%s: %s); drawing straight lines",
                osrm_url,
                type(exc).__name__,
                exc,
            )
    return RoutePath(
        pts,
        "straight",
        [_estimate(a, b, DETOUR_FACTOR, AVG_SPEED_KMH) for a, b in itertools.pairwise(pts)],
    )
