"""Descriptive statistics for a metrics dashboard (no numpy available on the edge box).

Part of the ForgeBench seed library (MIT licence, ForgeBench contributors).
"""
import math


def median(values):
    """Median of a non-empty list of numbers (mean of the two middle values when even).

    The input list is not modified. An empty list raises ValueError.
    """
    if not values:
        raise ValueError("median of empty data")
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def moving_average(values, window):
    """Averages of every run of ``window`` consecutive values (full windows only).

    ``len(values) - window + 1`` results; ``[]`` when there are fewer values than
    ``window``. ``window`` below 1 raises ValueError.
    """
    if window < 1:
        raise ValueError("window must be >= 1")
    out = []
    running = sum(values[:window])
    for i in range(window, len(values) + 1):
        if i > window:
            running += values[i - 1] - values[i - 1 - window]
        out.append(running / window)
    return out


def percentile(values, p):
    """Nearest-rank percentile: the smallest value with at least ``p`` percent of data <= it.

    ``p`` is in 0..100 (``p == 0`` gives the minimum). Empty data or ``p`` out of
    range raises ValueError.
    """
    if not values:
        raise ValueError("percentile of empty data")
    if p < 0 or p > 100:
        raise ValueError("p must be within 0..100")
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]
