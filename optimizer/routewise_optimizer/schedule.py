"""Times, load and violations of a route in a given order (#14: manual edits). Pure: no I/O.

The rules are the solver's (see `vrptw` and `checks.check_solution`), so a route the solver made
gets its own times back:

- travel from i to j = service time at i + the leg's duration; a vehicle may wait for a window
  to open, and `arrival_s` is when service starts
- each stop is served as early as possible, the vehicle leaves the depot as late as that allows
  (no pointless waiting before the first stop), and returns as early as possible

Unlike the solver, nothing is a hard limit: a dispatcher may break a time window, the capacity
or the shift on purpose. Those are reported as violations instead (`late_s`, `over_capacity`,
`over_shift_s`), and a late stop is served when the vehicle gets there.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class StopIn:
    service_s: int
    demand: int
    window: tuple[int, int] | None = None  # seconds since midnight


@dataclass(frozen=True)
class StopTimes:
    arrival_s: int  # service starts (after any wait)
    departure_s: int
    wait_s: int  # waited for the window to open
    late_s: int  # arrived this long after the window closed (0 = on time)


@dataclass(frozen=True)
class RouteSchedule:
    stops: list[StopTimes]
    start_s: int  # leaves the depot
    end_s: int  # back at the depot
    distance_m: int
    duration_s: int  # end_s - start_s
    load: int
    over_capacity: int  # load beyond the capacity (0 = fits)
    over_shift_s: int  # back this long after the shift ends (0 = in time)


def schedule(
    legs: Sequence[tuple[int, int]],
    stops: Sequence[StopIn],
    *,
    capacity: int,
    shift: tuple[int, int],
) -> RouteSchedule:
    """`legs[k]` is (distance_m, duration_s) from waypoint k to k + 1, where the waypoints are
    depot, stops..., depot (so len(legs) == len(stops) + 1). An empty route doesn't move."""
    if not stops:
        return RouteSchedule([], shift[0], shift[0], 0, 0, 0, 0, 0)
    if len(legs) != len(stops) + 1:
        raise ValueError(f"{len(legs)} legs for {len(stops)} stops (need {len(stops) + 1})")
    for leg in legs:
        for v in leg:
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                raise TypeError(f"legs must be non-negative ints (meters, seconds), got {leg!r}")

    # Earliest schedule, leaving at the start of the shift.
    times: list[StopTimes] = []
    ready = shift[0]  # when the vehicle can leave its last point
    for stop, (_, travel) in zip(stops, legs, strict=False):
        reach = ready + travel
        open_s, close_s = stop.window if stop.window is not None else (reach, reach)
        arrival = max(reach, open_s)
        times.append(StopTimes(arrival, arrival + stop.service_s, arrival - reach,
                               max(0, arrival - close_s)))  # fmt: skip
        ready = arrival + stop.service_s
    end = ready + legs[-1][1]

    # Leave as late as that allows: the wait before the first stop is absorbed at the depot.
    first_wait = times[0].wait_s
    times[0] = StopTimes(times[0].arrival_s, times[0].departure_s, 0, times[0].late_s)
    start = shift[0] + first_wait

    load = sum(s.demand for s in stops)
    return RouteSchedule(
        stops=times,
        start_s=start,
        end_s=end,
        distance_m=sum(d for d, _ in legs),
        duration_s=end - start,
        load=load,
        over_capacity=max(0, load - capacity),
        over_shift_s=max(0, end - shift[1]),
    )
