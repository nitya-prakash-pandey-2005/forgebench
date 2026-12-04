"""Interval arithmetic for a meeting-room calendar (times are integer minutes).

Intervals are ``(start, end)`` tuples with ``start <= end``. Part of the ForgeBench
seed library (MIT licence, ForgeBench contributors).
"""


def merge_intervals(intervals):
    """Merge overlapping or touching intervals; result sorted by start.

    ``(1, 3)`` and ``(3, 5)`` touch and merge into ``(1, 5)``. The input list is
    not modified. An interval with ``start > end`` raises ValueError.
    """
    for start, end in intervals:
        if start > end:
            raise ValueError(f"bad interval ({start}, {end})")
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def free_slots(busy, day_start, day_end, min_length=1):
    """Gaps of at least ``min_length`` minutes between ``busy`` intervals within the day.

    Busy intervals may overlap, be unsorted or stick out of the day; they are
    merged and clipped first. Returns ``(start, end)`` gaps in time order.
    """
    slots = []
    cursor = day_start
    for start, end in merge_intervals(busy):
        start, end = max(start, day_start), min(end, day_end)
        if start >= end:
            continue
        if start - cursor >= min_length:
            slots.append((cursor, start))
        cursor = max(cursor, end)
    if day_end - cursor >= min_length:
        slots.append((cursor, day_end))
    return slots


def total_covered(intervals):
    """Total minutes covered by the union of ``intervals`` (overlaps counted once)."""
    return sum(end - start for start, end in merge_intervals(intervals))
