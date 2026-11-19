"""CVRPTW solver tests. Every solution also goes through the independent check_solution()."""

import math
import random
import time

import pytest

from routewise_optimizer import (
    LatLng,
    SolveOptions,
    Stop,
    Vehicle,
    VrpProblem,
    build_matrix,
    check_solution,
    solve,
    to_meters,
)
from routewise_optimizer.vrptw import FIRST_SOLUTION_STRATEGIES, METAHEURISTICS

FAST = SolveOptions(time_limit_s=0.5)
HOUR = 3600


def line(positions: list[int]) -> list[list[int]]:
    """Matrix for points on a line: |a - b|. Used for both distance and duration."""
    return [[abs(a - b) for b in positions] for a in positions]


def solve_ok(problem: VrpProblem):
    sol = solve(problem)
    assert sol.status == "ok", sol.message
    errors = check_solution(problem, sol)
    assert errors == [], errors
    return sol


def visited_ids(route) -> list[str | None]:
    return [v.stop_id for v in route.visits]


# ------------------------------------------------------------------ ported CVRP test


def test_ported_cvrp_small_instance() -> None:
    """The old cvrp.py test: 4 stops, 2 vehicles of capacity 3, every stop served."""
    matrix = [
        [0, 2, 9, 10, 7],
        [2, 0, 6, 4, 3],
        [9, 6, 0, 8, 5],
        [10, 4, 8, 0, 6],
        [7, 3, 5, 6, 0],
    ]
    demands = [1, 2, 2, 1]
    problem = VrpProblem(
        distance_m=matrix,
        duration_s=matrix,
        stops=[Stop(node=i + 1, demand=d) for i, d in enumerate(demands)],
        vehicles=[Vehicle(capacity=3, start_node=0), Vehicle(capacity=3, start_node=0)],
        options=SolveOptions(time_limit_s=1),
    )

    sol = solve_ok(problem)

    assert sol.dropped == []
    assert sorted(v.node for r in sol.routes for v in r.visits) == [1, 2, 3, 4]
    assert all(r.load <= 3 for r in sol.routes)


# ------------------------------------------------------------------ time windows


def test_time_windows_force_stop_order() -> None:
    # Depot at 0, A at 10, B at 20. Geography says A then B; windows say B first.
    m = line([0, 10, 20])
    problem = VrpProblem(
        distance_m=m,
        duration_s=m,
        stops=[
            Stop(node=1, time_window=(40, 100), id="A"),
            Stop(node=2, time_window=(0, 25), id="B"),
        ],
        vehicles=[Vehicle(capacity=10, start_node=0)],
        options=FAST,
    )

    sol = solve_ok(problem)

    assert visited_ids(sol.routes[0]) == ["B", "A"]
    a = next(v for v in sol.routes[0].visits if v.stop_id == "A")
    assert a.arrival_s >= 40  # waited for A's window to open


def test_service_time_delays_the_next_arrival() -> None:
    m = line([0, 10, 20])
    problem = VrpProblem(
        distance_m=m,
        duration_s=m,
        stops=[
            Stop(node=1, service_s=300, time_window=(0, 50), id="A"),
            Stop(node=2, id="B"),
        ],
        vehicles=[Vehicle(capacity=10, start_node=0)],
        options=FAST,
    )

    sol = solve_ok(problem)

    a, b = sol.routes[0].visits
    assert (a.stop_id, b.stop_id) == ("A", "B")
    assert a.departure_s == a.arrival_s + 300
    assert b.arrival_s >= a.arrival_s + 300 + 10


def test_unreachable_window_drops_only_that_stop() -> None:
    m = line([0, 50, 5, 8])
    problem = VrpProblem(
        distance_m=m,
        duration_s=m,
        stops=[
            Stop(node=1, time_window=(0, 10), id="too-far"),  # needs 50 s to reach
            Stop(node=2, id="near1"),
            Stop(node=3, id="near2"),
        ],
        vehicles=[Vehicle(capacity=10, start_node=0)],
        options=FAST,
    )

    sol = solve_ok(problem)

    assert [problem.stops[k].id for k in sol.dropped] == ["too-far"]
    assert sorted(visited_ids(sol.routes[0])) == ["near1", "near2"]


def test_required_stop_that_cannot_be_served_is_infeasible() -> None:
    m = line([0, 50])
    problem = VrpProblem(
        distance_m=m,
        duration_s=m,
        stops=[Stop(node=1, time_window=(0, 10), required=True)],
        vehicles=[Vehicle(capacity=10, start_node=0)],
        options=FAST,
    )

    sol = solve(problem)

    assert sol.status == "infeasible"
    assert sol.routes == []
    assert "required stops [0]" in sol.message
    assert check_solution(problem, sol) != []


# ------------------------------------------------------------------ capacity


def test_capacity_forces_a_second_vehicle() -> None:
    m = line([0, 10, 11, 12, 13])
    problem = VrpProblem(
        distance_m=m,
        duration_s=m,
        stops=[Stop(node=i, demand=3) for i in range(1, 5)],
        vehicles=[Vehicle(capacity=6, start_node=0), Vehicle(capacity=6, start_node=0)],
        options=FAST,
    )

    sol = solve_ok(problem)

    assert sol.vehicles_used == 2
    assert sorted(r.load for r in sol.routes) == [6, 6]
    assert sol.dropped == []


def test_demand_above_every_capacity_is_dropped() -> None:
    m = line([0, 10, 20])
    problem = VrpProblem(
        distance_m=m,
        duration_s=m,
        stops=[Stop(node=1, demand=50, id="huge"), Stop(node=2, demand=1, id="small")],
        vehicles=[Vehicle(capacity=10, start_node=0)],
        options=FAST,
    )

    sol = solve_ok(problem)

    assert [problem.stops[k].id for k in sol.dropped] == ["huge"]


# ------------------------------------------------------------------ shifts and depots


def test_shift_end_is_respected_and_extra_stops_dropped() -> None:
    # Stops at 30, 60, 90 s out; a 100 s shift can't do them all (out-and-back > 100).
    m = line([0, 30, 60, 90])
    problem = VrpProblem(
        distance_m=m,
        duration_s=m,
        stops=[Stop(node=i, service_s=5) for i in (1, 2, 3)],
        vehicles=[Vehicle(capacity=10, start_node=0, shift=(0, 100))],
        options=FAST,
    )

    sol = solve_ok(problem)

    assert sol.routes[0].end_s <= 100
    assert sol.dropped  # at least the farthest stop
    assert 2 in sol.dropped  # the stop at 90 s can't be reached and returned from in time


def test_shift_start_is_respected() -> None:
    m = line([0, 100])
    problem = VrpProblem(
        distance_m=m,
        duration_s=m,
        stops=[Stop(node=1, time_window=(0, 10 * HOUR))],
        vehicles=[Vehicle(capacity=10, start_node=0, shift=(9 * HOUR, 18 * HOUR))],
        options=FAST,
    )

    sol = solve_ok(problem)

    r = sol.routes[0]
    assert r.start_s >= 9 * HOUR
    assert r.visits[0].arrival_s >= 9 * HOUR + 100


def test_departs_late_rather_than_waiting() -> None:
    # Window opens at 10:00 and it's 100 s away: leave at 09:58:20, not at shift start (08:00).
    m = line([0, 100])
    problem = VrpProblem(
        distance_m=m,
        duration_s=m,
        stops=[Stop(node=1, time_window=(10 * HOUR, 11 * HOUR))],
        vehicles=[Vehicle(capacity=10, start_node=0, shift=(8 * HOUR, 18 * HOUR))],
        options=FAST,
    )

    sol = solve_ok(problem)

    r = sol.routes[0]
    assert r.visits[0].arrival_s == 10 * HOUR
    assert r.start_s == 10 * HOUR - 100
    assert r.end_s == 10 * HOUR + 100


def test_different_start_and_end_depots() -> None:
    # Hub A at 0, hub B at 100, stop in between at 40.
    m = line([0, 100, 40])
    problem = VrpProblem(
        distance_m=m,
        duration_s=m,
        stops=[Stop(node=2, id="mid")],
        vehicles=[Vehicle(capacity=10, start_node=0, end_node=1)],
        options=FAST,
    )

    sol = solve_ok(problem)

    r = sol.routes[0]
    assert (r.start_node, r.end_node) == (0, 1)
    assert r.distance_m == 100  # 0 -> 40 -> 100


def test_unused_vehicle_has_empty_route() -> None:
    m = line([0, 10])
    problem = VrpProblem(
        distance_m=m,
        duration_s=m,
        stops=[Stop(node=1, demand=1)],
        vehicles=[
            Vehicle(capacity=5, start_node=0, id="v1"),
            Vehicle(capacity=5, start_node=0, id="v2"),
        ],
        options=FAST,
    )

    sol = solve_ok(problem)

    assert sol.vehicles_used == 1
    unused = [r for r in sol.routes if not r.visits]
    assert len(unused) == 1
    assert unused[0].distance_m == 0
    assert [r.vehicle_id for r in sol.routes] == ["v1", "v2"]


# ------------------------------------------------------------------ costs


def test_small_drop_penalty_lets_solver_skip_a_far_stop() -> None:
    m = line([0, 1000, 5])
    problem = VrpProblem(
        distance_m=m,
        duration_s=m,
        stops=[Stop(node=1, drop_penalty=10, id="far"), Stop(node=2, id="near")],
        vehicles=[Vehicle(capacity=10, start_node=0)],
        options=FAST,
    )

    sol = solve_ok(problem)

    assert [problem.stops[k].id for k in sol.dropped] == ["far"]


def test_fixed_cost_consolidates_onto_one_vehicle() -> None:
    # Stops on opposite sides of the depot: the km are the same with one vehicle or two, so
    # the fixed cost decides. With a big fixed cost, one vehicle does both.
    m = line([0, -10, 10])
    stops = [Stop(node=1), Stop(node=2)]
    vehicles = [Vehicle(capacity=10, start_node=0, fixed_cost=10_000) for _ in range(2)]

    sol = solve_ok(VrpProblem(m, m, stops, vehicles, FAST))

    assert sol.vehicles_used == 1


# ------------------------------------------------------------------ options


@pytest.mark.parametrize(
    ("first", "meta"),
    [
        ("PATH_CHEAPEST_ARC", "GUIDED_LOCAL_SEARCH"),
        ("SAVINGS", "GREEDY_DESCENT"),
        ("PARALLEL_CHEAPEST_INSERTION", "TABU_SEARCH"),
        ("AUTOMATIC", "AUTOMATIC"),
    ],
)
def test_strategies_are_configurable(first: str, meta: str) -> None:
    problem = random_problem(random.Random(1), first_solution=first, metaheuristic=meta)
    solve_ok(problem)


def test_strategy_lists_exclude_unset() -> None:
    assert "UNSET" not in FIRST_SOLUTION_STRATEGIES
    assert "UNSET" not in METAHEURISTICS
    assert "PATH_CHEAPEST_ARC" in FIRST_SOLUTION_STRATEGIES
    assert "GUIDED_LOCAL_SEARCH" in METAHEURISTICS


def test_time_limit_is_respected() -> None:
    problem = random_problem(random.Random(2), n_stops=40, time_limit_s=1.0)
    started = time.perf_counter()
    sol = solve(problem)
    elapsed = time.perf_counter() - started

    assert sol.status == "ok"
    assert elapsed < 3.0
    assert sol.solve_time_s == pytest.approx(elapsed, abs=0.5)


# ------------------------------------------------------------------ validation


def _p(**overrides):
    m = line([0, 10, 20])
    args = {
        "distance_m": m,
        "duration_s": m,
        "stops": [Stop(node=1), Stop(node=2)],
        "vehicles": [Vehicle(capacity=5, start_node=0)],
    }
    args.update(overrides)
    return VrpProblem(**args)


@pytest.mark.parametrize(
    ("overrides", "error", "match"),
    [
        ({"distance_m": [[0, 10.5, 20], [10, 0, 10], [20, 10, 0]]}, TypeError, "units"),
        ({"duration_s": [[0, 1], [1, 0]]}, ValueError, "square"),
        ({"stops": [Stop(node=1)]}, ValueError, r"nodes \[2\] are neither"),
        ({"stops": [Stop(node=1), Stop(node=1), Stop(node=2)]}, ValueError, "share node 1"),
        ({"stops": [Stop(node=0), Stop(node=1), Stop(node=2)]}, ValueError, "depot"),
        ({"stops": [Stop(node=1), Stop(node=5)]}, ValueError, "outside"),
        ({"stops": [Stop(node=1, time_window=(50, 10)), Stop(node=2)]}, ValueError, "starts after"),
        ({"stops": [Stop(node=1, demand=-1), Stop(node=2)]}, ValueError, ">= 0"),
        ({"stops": [Stop(node=1, service_s=1.5), Stop(node=2)]}, TypeError, "units"),
        ({"vehicles": []}, ValueError, "at least one vehicle"),
        (
            {"vehicles": [Vehicle(capacity=5, start_node=0, shift=(100, 0))]},
            ValueError,
            "starts after",
        ),
        ({"options": SolveOptions(first_solution="FASTEST")}, ValueError, "first_solution"),
        ({"options": SolveOptions(metaheuristic="magic")}, ValueError, "metaheuristic"),
        ({"options": SolveOptions(time_limit_s=0)}, ValueError, "time_limit_s"),
    ],
)
def test_validation(overrides: dict, error: type[Exception], match: str) -> None:
    with pytest.raises(error, match=match):
        _p(**overrides)


# ------------------------------------------------------------------ randomized


def random_problem(
    rng: random.Random,
    n_stops: int | None = None,
    time_limit_s: float = 0.3,
    first_solution: str = "PATH_CHEAPEST_ARC",
    metaheuristic: str = "GUIDED_LOCAL_SEARCH",
) -> VrpProblem:
    n_stops = n_stops or rng.randint(3, 15)
    n_vehicles = rng.randint(1, 3)
    n_depots = rng.randint(1, 2)
    pts = [(rng.uniform(0, 10_000), rng.uniform(0, 10_000)) for _ in range(n_depots + n_stops)]
    dist = [[to_meters(math.dist(a, b)) for b in pts] for a in pts]
    dur = [[d // 8 for d in row] for row in dist]  # ~29 km/h
    stops = []
    for i in range(n_stops):
        tw = None
        if rng.random() < 0.6:
            a = rng.randint(8 * HOUR, 15 * HOUR)
            tw = (a, a + rng.choice([15 * 60, HOUR, 3 * HOUR]))
        stops.append(
            Stop(
                node=n_depots + i,
                demand=rng.randint(0, 5),
                service_s=rng.choice([0, 120, 300]),
                time_window=tw,
            )
        )
    vehicles = [
        Vehicle(
            capacity=rng.randint(5, 25),
            # Vehicle 0 starts at depot 0 and ends at the last depot, so every depot is used.
            start_node=0 if k == 0 else rng.randrange(n_depots),
            end_node=n_depots - 1 if k == 0 else rng.randrange(n_depots),
            shift=(rng.choice([7, 8, 9]) * HOUR, rng.choice([13, 16, 19]) * HOUR),
        )
        for k in range(n_vehicles)
    ]
    return VrpProblem(
        dist, dur, stops, vehicles, SolveOptions(time_limit_s, first_solution, metaheuristic)
    )


@pytest.mark.parametrize("seed", range(25))
def test_random_instances_satisfy_all_constraints(seed: int) -> None:
    solve_ok(random_problem(random.Random(seed)))


# ------------------------------------------------------------------ with matrix_builder


def test_delhi_instance_from_matrix_builder() -> None:
    rng = random.Random(11)
    depot = LatLng(28.5355, 77.2100)  # Saket
    pts = [depot] + [
        LatLng(rng.uniform(28.45, 28.70), rng.uniform(77.00, 77.40)) for _ in range(30)
    ]
    m = build_matrix(pts)  # haversine (no OSRM in CI)
    stops = [
        Stop(node=i, demand=rng.randint(1, 4), service_s=180, time_window=(9 * HOUR, 18 * HOUR))
        for i in range(1, 31)
    ]
    vehicles = [Vehicle(capacity=30, start_node=0, shift=(9 * HOUR, 18 * HOUR)) for _ in range(3)]

    sol = solve_ok(VrpProblem(m.distance_m, m.duration_s, stops, vehicles, SolveOptions(2)))

    assert sol.dropped == []
    assert sol.total_distance_m > 0
