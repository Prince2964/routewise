import math

import pytest

from routewise_optimizer.units import to_meters, to_seconds


@pytest.mark.parametrize(
    ("value", "expected"),
    [(0, 0), (12.4, 12), (12.5, 13), (13.5, 14), (12.6, 13), (28548.2, 28548), (7, 7)],
)
def test_rounds_to_nearest_with_halves_up(value: float, expected: int) -> None:
    assert to_meters(value) == expected
    assert to_seconds(value) == expected
    assert isinstance(to_meters(value), int)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_rejects_non_finite(bad: float) -> None:
    with pytest.raises(ValueError):
        to_meters(bad)
    with pytest.raises(ValueError):
        to_seconds(bad)
