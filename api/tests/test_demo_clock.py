"""The around-the-clock demo day (#20): `demo.clock_slots` and the shifts it fits."""

from collections import Counter

from routewise_optimizer.bench import dataset as bench

from app import demo
from app.db.models import DAY_S


def test_every_stop_gets_one_slot_and_the_night_gets_its_share() -> None:
    data = bench.load()
    slots = demo.clock_slots(data)
    assert set(slots) == {st["id"] for st in data["stops"]}
    nights = [sl for sl in slots.values() if sl.night]
    assert len(nights) == demo.NIGHT_ORDERS
    per_van = Counter((sl.night, sl.van) for sl in slots.values())
    # Every van has its slice, about the same size.
    assert set(per_van) == {(True, k) for k in range(len(demo.NIGHT_STARTS_S))} | {
        (False, k) for k in range(len(demo.DAY_STARTS_S))
    }
    assert max(per_van.values()) - min(per_van.values()) <= 6


def test_windows_fall_inside_their_vans_shift() -> None:
    for sl in demo.clock_slots(bench.load()).values():
        start = (demo.NIGHT_STARTS_S if sl.night else demo.DAY_STARTS_S)[sl.van]
        shift = demo.NIGHT_SHIFT_S if sl.night else demo.DAY_SHIFT_S
        lo, hi = sl.window
        assert start + demo.SLOT_LEAD_S <= lo < hi <= start + shift <= DAY_S
        assert hi - lo <= demo.SLOT_WINDOW_S
        assert lo <= start + shift - demo.SLOT_TAIL_S


def test_shifts_cover_the_clock() -> None:
    """Some van's shift covers every minute from 05:05 to midnight, and the night's from 00:10
    to 04:40 (the reset is at 05:00); at least two most of the day."""

    def on_shift(starts, shift_s, t):
        return sum(s <= t < s + shift_s for s in starts)

    day = [
        on_shift(demo.DAY_STARTS_S, demo.DAY_SHIFT_S, t) for t in range(5 * 3600 + 300, DAY_S, 60)
    ]
    night = [on_shift(demo.NIGHT_STARTS_S, demo.NIGHT_SHIFT_S, t) for t in range(600, 16800, 60)]
    assert min(day) >= 2 and max(day) <= 6
    assert min(night) == len(demo.NIGHT_STARTS_S)
    assert all(demo.NIGHT_STARTS_S[k] + demo.NIGHT_SHIFT_S <= 5 * 3600 for k in range(4))


def test_vans_with_overlapping_shifts_get_slices_far_apart() -> None:
    """The optimizer saves a van by folding a slice into a neighbour's route when it can."""
    assert sorted(demo.DAY_SLICES) == list(range(len(demo.DAY_STARTS_S)))
    assert sorted(demo.NIGHT_SLICES) == list(range(len(demo.NIGHT_STARTS_S)))
    n = len(demo.DAY_SLICES)
    for a in range(n):
        for b in range(a + 1, n):
            sa, sb = demo.DAY_STARTS_S[a], demo.DAY_STARTS_S[b]
            if abs(sa - sb) < demo.DAY_SHIFT_S:  # their shifts overlap
                gap = abs(demo.DAY_SLICES[a] - demo.DAY_SLICES[b])
                assert min(gap, n - gap) >= 2, (a, b)


def test_slots_are_fixed() -> None:
    assert demo.clock_slots(bench.load()) == demo.clock_slots(bench.load())
