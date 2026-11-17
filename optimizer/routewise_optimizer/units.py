"""The one place where distances and times become integers.

OR-Tools needs integer costs and dimensions, so the optimizer works in whole **meters** and
**seconds** everywhere. Anything measured or computed as a float (OSRM results, haversine
estimates, API input) goes through these helpers before it reaches the solver. The solver
(`vrptw`) does not convert; it rejects non-integers.

Rounding is to the nearest integer, with halves rounded up (12.5 -> 13). Python's built-in
round() would give 12, since it rounds halves to even.
"""

import math


def _round_half_up(value: float, unit: str) -> int:
    x = float(value)
    if not math.isfinite(x):
        raise ValueError(f"cannot convert {value!r} {unit} to an integer")
    return math.floor(x + 0.5)


def to_meters(value: float) -> int:
    """Distance in meters (float) -> whole meters."""
    return _round_half_up(value, "m")


def to_seconds(value: float) -> int:
    """Duration or time in seconds (float) -> whole seconds."""
    return _round_half_up(value, "s")
