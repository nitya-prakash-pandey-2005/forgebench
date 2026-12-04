"""Calendar helpers for a booking / delivery-scheduling service.

Business days are Monday-Friday, minus an optional collection of holiday dates.
Part of the ForgeBench seed library (MIT licence, ForgeBench contributors).
"""
from datetime import date, timedelta


def is_leap_year(year):
    """Gregorian leap year: divisible by 4, except centuries not divisible by 400."""
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def days_in_month(year, month):
    """Number of days in ``month`` (1-12) of ``year``; ValueError for a bad month."""
    if month < 1 or month > 12:
        raise ValueError("month must be in 1..12")
    if month == 2:
        return 29 if is_leap_year(year) else 28
    if month in (4, 6, 9, 11):
        return 30
    return 31


def is_business_day(day, holidays=()):
    """True for Monday-Friday dates that are not in ``holidays``."""
    return day.weekday() < 5 and day not in holidays


def add_business_days(start, days, holidays=()):
    """Return the date ``days`` business days after ``start``.

    Weekends and ``holidays`` are skipped. ``days == 0`` returns ``start``
    unchanged; a negative ``days`` raises ValueError.
    """
    if days < 0:
        raise ValueError("days must not be negative")
    current = start
    remaining = days
    while remaining > 0:
        current += timedelta(days=1)
        if is_business_day(current, holidays):
            remaining -= 1
    return current


def count_business_days(start, end, holidays=()):
    """Count business days in the half-open range ``[start, end)``.

    ``start == end`` gives 0; ``end`` before ``start`` raises ValueError.
    """
    if end < start:
        raise ValueError("end is before start")
    count = 0
    day = start
    while day < end:
        if is_business_day(day, holidays):
            count += 1
        day += timedelta(days=1)
    return count


def bookings_overlap(a_start, a_end, b_start, b_end):
    """True when the half-open bookings ``[a_start, a_end)`` and ``[b_start, b_end)`` overlap.

    Back-to-back bookings (one ends when the other starts) do not overlap and an
    empty booking (start == end) overlaps nothing. A booking that ends before it
    starts raises ValueError.
    """
    if a_end < a_start or b_end < b_start:
        raise ValueError("a booking cannot end before it starts")
    if a_start == a_end or b_start == b_end:
        return False
    return a_start < b_end and b_start < a_end
