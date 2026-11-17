"""Nearest-neighbour baseline. Every solution also goes through check_solution()."""

from routewise_optimizer import Stop, Vehicle, VrpProblem, check_solution
from routewise_optimizer.bench.baseline import nearest_neighbour

HOUR = 3600


def line(positions: list[int]) -> list[list[int]]:
    """Matrix for points on a line: |a - b|. Used for both distance and duration."""
    return [[abs(a - b) for b in positions] for a in positions]


def run(problem: VrpProblem):
    sol = nearest_neighbour(problem)
    assert check_solution(problem, sol) == []
    return sol


def ids(route) -> list[str | None]:
    return [v.stop_id for v in route.visits]


def test_goes_to_nearest_stop_each_time() -> None:
    # depot at 0; stops at 5, -2, 9, -7. Nearest from 0 is -2, then 5 (dist 7) vs -7 (dist 5).
    m = line([0, 5, -2, 9, -7])
    stops = [Stop(node=i, id=s) for i, s in enumerate("abcd", start=1)]
    sol = run(VrpProblem(m, m, stops, [Vehicle(capacity=10, start_node=0)]))
    assert ids(sol.routes[0]) == ["b", "d", "a", "c"]
    assert sol.total_distance_m == 2 + 5 + 12 + 4 + 9
    assert sol.dropped == []


def test_ties_go_to_the_lowest_stop_index() -> None:
    m = line([0, 3, -3])
    stops = [Stop(node=1, id="a"), Stop(node=2, id="b")]
    sol = run(VrpProblem(m, m, stops, [Vehicle(capacity=10, start_node=0)]))
    assert ids(sol.routes[0]) == ["a", "b"]


def test_full_vehicle_hands_over_to_the_next() -> None:
    m = line([0, 1, 2, 3])
    stops = [Stop(node=i, demand=2, id=s) for i, s in enumerate("abc", start=1)]
    vehicles = [Vehicle(capacity=4, start_node=0, id="v1"), Vehicle(capacity=4, start_node=0)]
    sol = run(VrpProblem(m, m, stops, vehicles))
    assert ids(sol.routes[0]) == ["a", "b"]
    assert ids(sol.routes[1]) == ["c"]
    assert sol.routes[0].load == 4
    assert sol.vehicles_used == 2


def test_skips_a_stop_that_does_not_fit_and_takes_a_smaller_one() -> None:
    m = line([0, 1, 2])
    stops = [Stop(node=1, demand=5, id="big"), Stop(node=2, demand=1, id="small")]
    sol = run(VrpProblem(m, m, stops, [Vehicle(capacity=3, start_node=0)]))
    assert ids(sol.routes[0]) == ["small"]
    assert sol.dropped == [0]


def test_waits_for_a_window_to_open() -> None:
    m = line([0, 10])
    stops = [Stop(node=1, service_s=5, time_window=(100, 200), id="a")]
    sol = run(VrpProblem(m, m, stops, [Vehicle(capacity=1, start_node=0)]))
    visit = sol.routes[0].visits[0]
    assert (visit.arrival_s, visit.departure_s) == (100, 105)
    assert sol.routes[0].end_s == 115


def test_skips_a_stop_whose_window_has_closed() -> None:
    # Nearest stop "near" closes at 1; it can only be reached at 1 if served first... from 0
    # it takes 2 s, so it is unreachable and dropped. "far" is still served.
    m = line([0, 2, 5])
    stops = [Stop(node=1, time_window=(0, 1), id="near"), Stop(node=2, id="far")]
    sol = run(VrpProblem(m, m, stops, [Vehicle(capacity=5, start_node=0)]))
    assert ids(sol.routes[0]) == ["far"]
    assert sol.dropped == [0]


def test_must_get_back_before_shift_end() -> None:
    # Shift 0-30: "a" at 10 is fine (back at 20), "b" at 20 would be back at 40.
    m = line([0, 10, 20])
    stops = [Stop(node=1, id="a"), Stop(node=2, id="b")]
    sol = run(VrpProblem(m, m, stops, [Vehicle(capacity=5, start_node=0, shift=(0, 30))]))
    assert ids(sol.routes[0]) == ["a"]
    assert sol.dropped == [1]
    assert sol.routes[0].end_s <= 30


def test_service_time_counts_toward_the_shift() -> None:
    m = line([0, 10])
    stops = [Stop(node=1, service_s=11, id="a")]
    sol = run(VrpProblem(m, m, stops, [Vehicle(capacity=5, start_node=0, shift=(0, 30))]))
    assert sol.dropped == [0]


def test_separate_end_depot() -> None:
    m = line([0, 10, 4])  # start 0, end 10, stop at 4
    stops = [Stop(node=2, id="a")]
    sol = run(VrpProblem(m, m, stops, [Vehicle(capacity=5, start_node=0, end_node=1)]))
    assert sol.routes[0].distance_m == 4 + 6


def test_unused_vehicle_reports_nothing() -> None:
    m = line([0, 1])
    vehicles = [Vehicle(capacity=5, start_node=0), Vehicle(capacity=5, start_node=0)]
    sol = run(VrpProblem(m, m, [Stop(node=1)], vehicles))
    assert sol.vehicles_used == 1
    assert (sol.routes[1].visits, sol.routes[1].distance_m, sol.routes[1].duration_s) == ([], 0, 0)


def test_unserved_required_stop_is_infeasible() -> None:
    m = line([0, 1])
    stops = [Stop(node=1, demand=9, required=True)]
    sol = nearest_neighbour(VrpProblem(m, m, stops, [Vehicle(capacity=5, start_node=0)]))
    assert sol.status == "infeasible"
    assert "required" in sol.message


def test_objective_includes_fixed_costs_and_drop_penalties() -> None:
    m = line([0, 1, 2])
    stops = [Stop(node=1, id="a"), Stop(node=2, demand=9, drop_penalty=1000)]
    sol = run(VrpProblem(m, m, stops, [Vehicle(capacity=5, start_node=0, fixed_cost=50)]))
    assert sol.objective == 2 + 50 + 1000
