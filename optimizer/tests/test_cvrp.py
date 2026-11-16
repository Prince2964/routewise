from routewise_optimizer import CvrpProblem, solve_cvrp


def test_small_cvrp_visits_every_stop_within_capacity() -> None:
    matrix = [
        [0, 2, 9, 10, 7],
        [2, 0, 6, 4, 3],
        [9, 6, 0, 8, 5],
        [10, 4, 8, 0, 6],
        [7, 3, 5, 6, 0],
    ]
    demands = [0, 1, 2, 2, 1]
    problem = CvrpProblem(
        distance_matrix=matrix,
        demands=demands,
        vehicle_capacities=[3, 3],
        time_limit_seconds=1,
    )

    solution = solve_cvrp(problem)

    assert solution is not None
    visited = sorted(n for r in solution.routes for n in r if n != 0)
    assert visited == [1, 2, 3, 4]
    for route in solution.routes:
        assert route[0] == 0 and route[-1] == 0
        assert sum(demands[n] for n in route) <= 3
