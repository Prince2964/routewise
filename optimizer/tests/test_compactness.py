"""Compactness (#49): the long-leg penalty in the solver, and the metrics."""

import pytest

from routewise_optimizer import Stop, Vehicle, VrpProblem, check_solution, solve
from routewise_optimizer.compactness import measure
from routewise_optimizer.vrptw import SolveOptions, arc_costs

KM = 1000

# Depot 0; stops 1, 2 east and 3, 4 west. One van touring all four is 1 km shorter than two
# out-and-back vans, but needs a 20 km leg between stop 2 and stop 3.
#   one van:  0-1-2-3-4-0 = 10 + 1 + 20 + 1 + 11 = 43 km
#   two vans: 0-1-2-0 + 0-3-4-0 = (10 + 1 + 11) + (10 + 1 + 11) = 44 km
D = [
    [0, 10, 11, 10, 11],
    [10, 0, 1, 21, 22],
    [11, 1, 0, 20, 21],
    [10, 21, 20, 0, 1],
    [11, 22, 21, 1, 0],
]
D = [[d * KM for d in row] for row in D]
T = [[d // 10 for d in row] for row in D]  # 36 km/h


def problem(**options) -> VrpProblem:
    return VrpProblem(
        distance_m=D,
        duration_s=T,
        stops=[Stop(node=n, demand=1) for n in (1, 2, 3, 4)],
        vehicles=[Vehicle(capacity=10, start_node=0) for _ in range(2)],
        options=SolveOptions(time_limit_s=1, **options),
    )


def used(sol) -> list[list[int]]:
    return sorted([v.node for v in r.visits] for r in sol.routes if r.visits)


def test_arc_costs_penalise_long_legs_between_stops_only() -> None:
    p = problem(long_leg_threshold_m=3 * KM, long_leg_penalty_pct=200)
    c = arc_costs(p)
    assert c[2][3] == 20 * KM + 17 * KM * 2  # the excess counts 3x
    assert c[1][2] == 1 * KM  # under the threshold
    assert c[0][1] == c[1][0] == 10 * KM  # depot legs are exempt
    assert arc_costs(problem()) is D  # off: the real matrix


def test_distance_only_takes_the_long_leg() -> None:
    sol = solve(problem())
    assert len(used(sol)) == 1 and sol.total_distance_m == 43 * KM  # one van, a 20+ km leg


def test_the_penalty_splits_the_route_and_reports_real_distances() -> None:
    p = problem(long_leg_threshold_m=3 * KM, long_leg_penalty_pct=200)
    sol = solve(p)
    assert used(sol) in ([[1, 2], [3, 4]], [[2, 1], [3, 4]], [[1, 2], [4, 3]], [[2, 1], [4, 3]])
    assert sol.total_distance_m == 44 * KM  # real km, not penalised cost
    assert check_solution(p, sol) == []


def test_a_van_cost_outweighs_the_penalty() -> None:
    p = problem(long_leg_threshold_m=3 * KM, long_leg_penalty_pct=200)
    vans = [Vehicle(capacity=10, start_node=0, fixed_cost=100 * KM) for _ in range(2)]
    sol = solve(VrpProblem(p.distance_m, p.duration_s, p.stops, vans, p.options))
    assert len(used(sol)) == 1 and sol.total_distance_m == 43 * KM


@pytest.mark.parametrize(
    "options",
    [{"long_leg_threshold_m": -1}, {"long_leg_penalty_pct": -5}, {"long_leg_penalty_pct": 1.5}],
)
def test_options_are_validated(options) -> None:
    with pytest.raises((ValueError, TypeError)):
        solve(problem(**options))


def test_measure() -> None:
    # Two routes on a line of points ~1.1 km apart (0.01 degrees of latitude).
    pts = [(28.50, 77.20), (28.51, 77.20), (28.52, 77.20), (28.60, 77.20), (28.61, 77.20)]
    sol = solve(problem(long_leg_threshold_m=3 * KM, long_leg_penalty_pct=200))
    c = measure(sol, pts, D)
    assert c.routes == 2
    assert c.max_span_m == pytest.approx(1112, abs=2)  # 0.01 degrees of latitude
    assert c.longest_leg_m == 1 * KM and c.legs_over_5km == 0
    assert c.mixing_pct == 0.0
    # The one-van tour has a 20 km leg, and nearest neighbours stay on the same (only) route.
    one = measure(solve(problem()), pts, D)
    assert one.routes == 1 and one.longest_leg_m >= 20 * KM and one.legs_over_5km == 1
