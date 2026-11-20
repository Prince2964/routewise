"""Route times and violations after manual edits (#14)."""

import itertools

import pytest

from routewise_optimizer import SolveOptions, solve
from routewise_optimizer.bench import dataset as ds
from routewise_optimizer.bench import matrix as mx
from routewise_optimizer.schedule import StopIn, schedule

H = 3600
SHIFT = (9 * H, 19 * H)


def test_an_empty_route_doesnt_move() -> None:
    r = schedule([], [], capacity=10, shift=SHIFT)
    assert (r.stops, r.distance_m, r.duration_s, r.load) == ([], 0, 0, 0)
    assert r.start_s == r.end_s == SHIFT[0]


def test_times_load_and_distance() -> None:
    legs = [(1000, 600), (2000, 900), (1500, 300)]
    stops = [StopIn(service_s=300, demand=3), StopIn(service_s=120, demand=4)]
    r = schedule(legs, stops, capacity=10, shift=SHIFT)
    # Leaves at 09:00, 10 min to stop 1 (09:10-09:15), 15 min to stop 2 (09:30-09:32), 5 min back.
    assert [(t.arrival_s, t.departure_s) for t in r.stops] == [
        (9 * H + 600, 9 * H + 900),
        (9 * H + 1800, 9 * H + 1920),
    ]
    assert (r.start_s, r.end_s, r.duration_s) == (9 * H, 9 * H + 2220, 2220)
    assert (r.distance_m, r.load, r.over_capacity, r.over_shift_s) == (4500, 7, 0, 0)
    assert all(t.late_s == 0 and t.wait_s == 0 for t in r.stops)


def test_leaves_late_enough_to_skip_waiting_at_the_first_stop() -> None:
    legs = [(1000, 600), (1000, 600), (1000, 600)]
    stops = [StopIn(60, 1, (11 * H, 12 * H)), StopIn(60, 1, (11 * H, 13 * H))]
    r = schedule(legs, stops, capacity=10, shift=SHIFT)
    assert r.stops[0].arrival_s == 11 * H and r.stops[0].wait_s == 0
    assert r.start_s == 11 * H - 600  # not 09:00
    assert r.stops[1].arrival_s == 11 * H + 60 + 600


def test_waits_for_a_later_window() -> None:
    legs = [(1000, 600), (1000, 600), (1000, 600)]
    stops = [StopIn(60, 1), StopIn(60, 1, (10 * H, 11 * H))]
    r = schedule(legs, stops, capacity=10, shift=SHIFT)
    assert r.stops[1].arrival_s == 10 * H
    assert r.stops[1].wait_s == 10 * H - (9 * H + 600 + 60 + 600)


def test_violations_are_reported_not_refused() -> None:
    legs = [(1000, 3 * H), (1000, 6 * H), (1000, 2 * H)]
    stops = [StopIn(600, 8, (9 * H, 10 * H)), StopIn(600, 5)]
    r = schedule(legs, stops, capacity=10, shift=SHIFT)
    # Gets to stop 1 at 12:00: two hours after its window closed, and still served.
    assert r.stops[0].arrival_s == 12 * H and r.stops[0].late_s == 2 * H
    assert r.over_capacity == 3
    # Back at 12:10 + 6 h + 10 min + 2 h = 20:20, after a 19:00 shift end.
    assert r.end_s == 20 * H + 1200 and r.over_shift_s == H + 1200


@pytest.mark.parametrize(
    "legs", [[(1, 1)], [(1.0, 1), (1, 1)], [(-1, 1), (1, 1)], [(True, 1), (1, 1)]]
)
def test_bad_legs(legs) -> None:
    with pytest.raises((TypeError, ValueError)):
        schedule(legs, [StopIn(0, 0)], capacity=1, shift=SHIFT)


def test_matches_the_solver_on_the_benchmark() -> None:
    """Rescheduling every solver route on its own matrix gives the solver's times exactly."""
    data = ds.load()
    m = mx.load(data)
    p = ds.to_problem(data, m.distance_m, m.duration_s, SolveOptions(time_limit_s=2))
    sol = solve(p)
    used = [r for r in sol.routes if r.visits]
    assert used
    for r in used:
        v = p.vehicles[r.vehicle_index]
        nodes = [r.start_node, *(x.node for x in r.visits), r.end_node]
        legs = [(m.distance_m[a][b], m.duration_s[a][b]) for a, b in itertools.pairwise(nodes)]
        stops = [
            StopIn(p.stops[x.stop_index].service_s, p.stops[x.stop_index].demand,
                   p.stops[x.stop_index].time_window)
            for x in r.visits
        ]  # fmt: skip
        got = schedule(legs, stops, capacity=v.capacity, shift=v.shift)
        assert [(t.arrival_s, t.departure_s) for t in got.stops] == [
            (x.arrival_s, x.departure_s) for x in r.visits
        ]
        assert (got.start_s, got.end_s, got.distance_m, got.load) == (
            r.start_s, r.end_s, r.distance_m, r.load,
        )  # fmt: skip
        assert got.over_capacity == got.over_shift_s == 0
        assert all(t.late_s == 0 for t in got.stops)
