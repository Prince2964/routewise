"""Capacitated vehicle routing (CVRP) on a precomputed distance matrix.

The distance matrix is expected to come from OSRM's /table service (meters,
integers). Node 0 is the depot shared by all vehicles.
"""

from dataclasses import dataclass

from ortools.constraint_solver import pywrapcp, routing_enums_pb2


@dataclass(frozen=True)
class CvrpProblem:
    distance_matrix: list[list[int]]
    demands: list[int]
    vehicle_capacities: list[int]
    depot: int = 0
    time_limit_seconds: int = 10


@dataclass(frozen=True)
class CvrpSolution:
    # One list of node indices per vehicle, starting and ending at the depot.
    routes: list[list[int]]
    route_distances: list[int]

    @property
    def total_distance(self) -> int:
        return sum(self.route_distances)


def solve_cvrp(problem: CvrpProblem) -> CvrpSolution | None:
    """Return the best solution found within the time limit, or None if infeasible."""
    n = len(problem.distance_matrix)
    if len(problem.demands) != n:
        raise ValueError("demands must have one entry per node")

    num_vehicles = len(problem.vehicle_capacities)
    manager = pywrapcp.RoutingIndexManager(n, num_vehicles, problem.depot)
    routing = pywrapcp.RoutingModel(manager)

    def distance_cb(from_index: int, to_index: int) -> int:
        return problem.distance_matrix[manager.IndexToNode(from_index)][
            manager.IndexToNode(to_index)
        ]

    transit = routing.RegisterTransitCallback(distance_cb)
    routing.SetArcCostEvaluatorOfAllVehicles(transit)

    def demand_cb(from_index: int) -> int:
        return problem.demands[manager.IndexToNode(from_index)]

    demand = routing.RegisterUnaryTransitCallback(demand_cb)
    routing.AddDimensionWithVehicleCapacity(
        demand, 0, problem.vehicle_capacities, True, "Capacity"
    )

    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    params.local_search_metaheuristic = (
        routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    )
    params.time_limit.FromSeconds(problem.time_limit_seconds)

    assignment = routing.SolveWithParameters(params)
    if assignment is None:
        return None

    routes: list[list[int]] = []
    distances: list[int] = []
    for v in range(num_vehicles):
        index = routing.Start(v)
        route = [manager.IndexToNode(index)]
        dist = 0
        while not routing.IsEnd(index):
            prev = index
            index = assignment.Value(routing.NextVar(index))
            route.append(manager.IndexToNode(index))
            dist += routing.GetArcCostForVehicle(prev, index, v)
        routes.append(route)
        distances.append(dist)

    return CvrpSolution(routes=routes, route_distances=distances)
