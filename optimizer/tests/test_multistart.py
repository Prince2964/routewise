"""Multi-start and deterministic search (#49): starts, picking the cheapest, same input ->
same routes."""

from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace

import pytest

from routewise_optimizer import (
    SolveOptions,
    VrpSolution,
    best_of,
    check_solution,
    solve,
    solve_multi,
    start_variants,
)
from routewise_optimizer.bench import dataset as ds
from routewise_optimizer.bench import matrix as mx
from routewise_optimizer.vrptw import STARTS


@pytest.fixture(scope="module")
def problem():
    """The first 60 stops of the benchmark (real OSRM distances), with a solution limit."""
    data = ds.load()
    m = mx.load(data)
    keep = 61  # depot + 60 stops
    data = dict(data, stops=data["stops"][: keep - 1], vehicles=data["vehicles"][:4])
    d = [row[:keep] for row in m.distance_m[:keep]]
    t = [row[:keep] for row in m.duration_s[:keep]]
    options = SolveOptions(
        time_limit_s=60, solution_limit=300, long_leg_threshold_m=3000, long_leg_penalty_pct=200
    )
    p = ds.to_problem(data, d, t, options)
    return replace(p, vehicles=[replace(v, fixed_cost=225_000) for v in p.vehicles])


def routes(sol: VrpSolution) -> list[list[int]]:
    return [[v.node for v in r.visits] for r in sol.routes]


def fake(objective: int | None, *, time_s: float = 1.0, capped: bool = False) -> VrpSolution:
    return VrpSolution(
        status="ok" if objective is not None else "timeout_no_solution",
        routes=[],
        dropped=[],
        total_distance_m=0,
        vehicles_used=0,
        objective=objective,
        solve_time_s=time_s,
        hit_time_limit=capped,
        first_solution=f"obj {objective}",
    )


# ------------------------------------------------------------------ starts


def test_one_start_is_the_problem_unchanged(problem) -> None:
    assert start_variants(problem, 1) == [problem]


def test_starts_use_fixed_strategies_in_order(problem) -> None:
    variants = start_variants(problem, 3)
    assert [v.options.first_solution for v in variants] == list(STARTS)
    # Only the start differs.
    assert all(replace(v, options=problem.options) == problem for v in variants)


@pytest.mark.parametrize("n", [0, len(STARTS) + 1])
def test_starts_out_of_range(problem, n) -> None:
    with pytest.raises(ValueError, match="starts must be"):
        start_variants(problem, n)


# ------------------------------------------------------------------ picking


def test_best_of_keeps_the_lowest_objective() -> None:
    best = best_of([fake(30), fake(10), fake(20)])
    assert best.first_solution == "obj 10"


def test_best_of_ties_go_to_the_earlier_start() -> None:
    a, b = fake(10), replace(fake(10), first_solution="later")
    assert best_of([a, b]).first_solution == "obj 10"


def test_best_of_skips_starts_without_a_solution() -> None:
    assert best_of([fake(None), fake(50)]).objective == 50
    assert best_of([fake(None), fake(None)]).objective is None


def test_best_of_reports_the_slowest_start_and_any_cap() -> None:
    best = best_of([fake(10, time_s=2.0), fake(20, time_s=5.0, capped=True)])
    assert best.objective == 10
    assert best.solve_time_s == 5.0
    assert best.hit_time_limit


def test_best_of_needs_a_solution() -> None:
    with pytest.raises(ValueError):
        best_of([])


# ------------------------------------------------------------------ solving


def test_solution_limit_stops_the_search_before_the_time_limit(problem) -> None:
    sol = solve(problem)
    assert sol.status == "ok"
    assert not sol.hit_time_limit
    assert sol.solve_time_s < problem.options.time_limit_s / 2


def test_without_a_solution_limit_the_time_limit_stops_it(problem) -> None:
    p = replace(problem, options=replace(problem.options, solution_limit=0, time_limit_s=0.5))
    assert solve(p).hit_time_limit


def test_negative_solution_limit_is_rejected(problem) -> None:
    with pytest.raises(ValueError):
        replace(problem, options=replace(problem.options, solution_limit=-1))


def test_multi_start_keeps_the_cheapest_start(problem) -> None:
    each = [solve(v) for v in start_variants(problem, 3)]
    best = solve_multi(problem, 3)
    assert best.objective == min(s.objective for s in each)
    assert best.first_solution in STARTS
    assert check_solution(problem, best) == []


def test_two_runs_on_the_same_plan_give_identical_routes(problem) -> None:
    """Same input, same plan: the solution limit (not the clock) ends each start, and the
    starts are fixed, so parallel runs (competing for CPU) match a sequential one."""
    with ProcessPoolExecutor(3) as pool:
        a = solve_multi(problem, 3, pool)
        b = solve_multi(problem, 3, pool)
    c = solve_multi(problem, 3)
    assert not (a.hit_time_limit or b.hit_time_limit or c.hit_time_limit)
    assert routes(a) == routes(b) == routes(c)
    assert a.objective == b.objective == c.objective
    assert [[v.arrival_s for v in r.visits] for r in a.routes] == [
        [v.arrival_s for v in r.visits] for r in b.routes
    ]
