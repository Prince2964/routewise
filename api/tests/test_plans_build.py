"""Plan -> solver input -> routes (#12), without a database."""

import uuid

from routewise_optimizer.checks import check_solution
from routewise_optimizer.vrptw import solve

from app.plans import build

H = 3600


def order(demand=1, window=None, location=(28.53, 77.21), pin="ok", service=300):
    return build.OrderIn(uuid.uuid4(), demand, service, window, location, pin)


def van(capacity=10, shift=(8 * H, 20 * H)):
    return build.VehicleIn(uuid.uuid4(), capacity, shift)


def test_time_limits_and_service_time() -> None:
    assert build.time_limit_s(40, None, 120) == 10
    assert build.time_limit_s(250, None, 120) == 30
    assert build.time_limit_s(500, None, 120) == 30  # #30: 500 stops fit in 30 s
    assert build.time_limit_s(500, None, 20) == 20  # capped
    assert build.time_limit_s(10, 500, 120) == 120  # override capped
    assert build.time_limit_s(10, 0.2, 120) == 1  # at least 1 s
    assert build.service_s(0, 300) == 300 and build.service_s(120, 300) == 120


def test_classify_reasons() -> None:
    vans = [van(10), van(6, (9 * H, 18 * H))]
    ok = order()
    nopin = order(location=None)
    huge = order(demand=11)
    late = order(window=(21 * H, 22 * H))
    early = order(window=(5 * H, 7 * H))
    edge = order(window=(19 * H, 21 * H))  # overlaps the latest shift: the solver decides
    servable, unserved = build.classify([ok, nopin, huge, late, early, edge], vans)
    assert servable == [ok, edge]
    assert unserved == {nopin.id: "no_location", huge.id: "too_large", late.id: "outside_shifts",
                        early.id: "outside_shifts"}  # fmt: skip


def line_matrix(n: int) -> tuple[list[list[int]], list[list[int]]]:
    """Points on a line 1 km apart (node 0 = depot), 2 minutes per km."""
    dist = [[abs(i - j) * 1000 for j in range(n)] for i in range(n)]
    return dist, [[d // 1000 * 120 for d in row] for row in dist]


def test_build_solve_interpret_and_drop() -> None:
    orders = [order(demand=2) for _ in range(5)]
    vans = [van(capacity=6)]  # room for 3 of the 5
    dist, dur = line_matrix(6)
    problem = build.build_problem(orders, vans, dist, dur, time_limit=1)
    assert [s.id for s in problem.stops] == [str(o.id) for o in orders]
    assert problem.vehicles[0].start_node == problem.vehicles[0].end_node == 0
    solution = solve(problem)
    assert check_solution(problem, solution) == []
    routes, dropped = build.interpret(solution, orders, vans)
    assert len(routes) == 1 and routes[0].vehicle_id == vans[0].id
    assert [s.sequence for s in routes[0].stops] == [1, 2, 3]
    assert len(dropped) == 2 and set(dropped.values()) == {"no_room"}
    assert {s.order_id for s in routes[0].stops} | set(dropped) == {o.id for o in orders}
    first = routes[0].stops[0]
    assert first.departure_s - first.arrival_s == 300


def test_van_cost_in_meters() -> None:
    assert build.van_cost_m(180_000, 800) == 225_000  # Rs 1,800 at Rs 8/km = 225 km
    assert build.van_cost_m(250_000, 1200) == 208_333
    assert build.van_cost_m(180_000, 0) == 0  # free km: nothing to weigh the van against
    assert build.van_cost_m(0, 800) == 0


def test_van_cost_and_compactness_reach_the_solver() -> None:
    orders, vans = [order(), order()], [van(capacity=10)]
    dist = [[0, 9, 9], [9, 0, 9], [9, 9, 0]]
    dur = [[0, 60, 60], [60, 0, 60], [60, 60, 0]]
    p = build.build_problem(
        orders, vans, dist, dur, time_limit=1, van_cost_m=225_000,
        long_leg_threshold_m=3000, long_leg_penalty_pct=200, solution_limit=500,
    )  # fmt: skip
    assert [v.fixed_cost for v in p.vehicles] == [225_000]
    assert (p.options.long_leg_threshold_m, p.options.long_leg_penalty_pct) == (3000, 200)
    assert p.options.solution_limit == 500
    off = build.build_problem(orders, vans, dist, dur, time_limit=1)
    assert off.vehicles[0].fixed_cost == 0 and off.options.long_leg_penalty_pct == 0
    assert off.options.solution_limit == 0


def test_warnings() -> None:
    approx = [order(pin="pincode_fallback"), order(pin="low_confidence"), order()]
    w = build.warnings_for(matrix_source="haversine", servable=approx,
                           snap_m=[0, 900, 20, 600], unserved={uuid.uuid4(): "no_room"})  # fmt: skip
    assert [x["code"] for x in w] == [
        "straight_line",
        "approximate_pins",
        "far_from_road",
        "unserved",
    ]
    assert w[0] == {"code": "straight_line", "level": "high",
                    "message": "Road distances unavailable — routes are approximate"}  # fmt: skip
    assert w[1]["message"].startswith("2 stops have approximate pins")
    assert w[2]["message"].startswith("2 stops are more than 500 m from a road")
    assert w[3]["message"] == "1 order couldn't be planned"
    assert build.warnings_for(matrix_source="osrm", servable=[order()], snap_m=[0, 10],
                              unserved={}) == []  # fmt: skip
