"""How compact a solution's routes are (#49). Pure: no I/O.

- span: the largest straight-line distance between two stops on the same route
- longest leg / legs over 5 km: stop-to-stop legs, from the distance matrix (road meters)
- mixing: the share of stops whose nearest other stop (straight line) is on another route,
  a proxy for routes overlapping
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence
from dataclasses import dataclass

from routewise_optimizer.units import to_meters
from routewise_optimizer.vrptw import VrpSolution

LONG_LEG_M = 5000
EARTH_RADIUS_M = 6_371_000.0


@dataclass(frozen=True)
class Compactness:
    routes: int
    avg_span_m: int
    max_span_m: int
    longest_leg_m: int
    legs_over_5km: int
    mixing_pct: float


def haversine_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    """(lat, lng) -> meters along the earth's surface (float)."""
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = (
        math.sin((la2 - la1) / 2) ** 2
        + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    )
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(h))


def measure(
    solution: VrpSolution,
    points: Sequence[tuple[float, float]],
    distance_m: Sequence[Sequence[int]],
) -> Compactness:
    """`points[node]` is the (lat, lng) of each matrix node."""
    routes = [[v.node for v in r.visits] for r in solution.routes if r.visits]
    if not routes:
        return Compactness(0, 0, 0, 0, 0, 0.0)
    spans = [
        max((haversine_m(points[a], points[b]) for a in r for b in r), default=0.0) for r in routes
    ]
    legs = [distance_m[a][b] for r in routes for a, b in itertools.pairwise(r)]
    owner = {n: i for i, r in enumerate(routes) for n in r}
    nodes = list(owner)
    mixed = 0
    if len(nodes) > 1:
        for n in nodes:
            nearest = min(
                (o for o in nodes if o != n), key=lambda o: haversine_m(points[n], points[o])
            )
            mixed += owner[nearest] != owner[n]
    return Compactness(
        routes=len(routes),
        avg_span_m=to_meters(sum(spans) / len(spans)),
        max_span_m=to_meters(max(spans)),
        longest_leg_m=max(legs, default=0),
        legs_over_5km=sum(leg > LONG_LEG_M for leg in legs),
        mixing_pct=round(100 * mixed / len(nodes), 1) if nodes else 0.0,
    )
