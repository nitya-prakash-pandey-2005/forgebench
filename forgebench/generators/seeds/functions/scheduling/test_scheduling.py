from datetime import date

import pytest

from scheduling import (add_business_days, bookings_overlap, count_business_days, days_in_month,
                        is_business_day, is_leap_year)

MON = date(2026, 3, 2)   # a Monday
FRI = date(2026, 3, 6)
SAT = date(2026, 3, 7)
SUN = date(2026, 3, 8)


def test_leap_years():
    assert is_leap_year(2024) and is_leap_year(2000)
    assert not is_leap_year(1900) and not is_leap_year(2023)


def test_days_in_month_regular():
    assert days_in_month(2026, 1) == 31
    assert days_in_month(2026, 4) == 30
    assert days_in_month(2026, 11) == 30
    assert days_in_month(2026, 12) == 31


def test_days_in_month_february():
    assert days_in_month(2024, 2) == 29
    assert days_in_month(2023, 2) == 28
    assert days_in_month(2000, 2) == 29
    assert days_in_month(2100, 2) == 28


def test_days_in_month_rejects_bad_month():
    with pytest.raises(ValueError):
        days_in_month(2026, 0)
    with pytest.raises(ValueError):
        days_in_month(2026, 13)


def test_is_business_day():
    assert is_business_day(MON) and is_business_day(FRI)
    assert not is_business_day(SAT) and not is_business_day(SUN)
    assert not is_business_day(MON, holidays={MON})


def test_add_business_days_within_week():
    assert add_business_days(MON, 1) == date(2026, 3, 3)
    assert add_business_days(MON, 4) == FRI


def test_add_business_days_skips_weekend():
    assert add_business_days(FRI, 1) == date(2026, 3, 9)
    assert add_business_days(MON, 5) == date(2026, 3, 9)
    assert add_business_days(SAT, 1) == date(2026, 3, 9)


def test_add_business_days_zero_is_identity():
    assert add_business_days(SAT, 0) == SAT
    assert add_business_days(MON, 0) == MON


def test_add_business_days_skips_holidays():
    holidays = {date(2026, 3, 3), date(2026, 3, 9)}
    assert add_business_days(MON, 1, holidays) == date(2026, 3, 4)
    assert add_business_days(FRI, 1, holidays) == date(2026, 3, 10)


def test_add_business_days_rejects_negative():
    with pytest.raises(ValueError):
        add_business_days(MON, -1)


def test_count_business_days_full_week():
    assert count_business_days(MON, date(2026, 3, 9)) == 5
    assert count_business_days(MON, date(2026, 3, 16)) == 10


def test_count_business_days_half_open():
    assert count_business_days(MON, MON) == 0
    assert count_business_days(MON, date(2026, 3, 3)) == 1
    assert count_business_days(FRI, date(2026, 3, 10)) == 2


def test_count_business_days_weekend_only():
    assert count_business_days(SAT, date(2026, 3, 9)) == 0


def test_count_business_days_with_holidays():
    assert count_business_days(MON, date(2026, 3, 9), holidays={date(2026, 3, 4)}) == 4


def test_count_business_days_rejects_reversed_range():
    with pytest.raises(ValueError):
        count_business_days(FRI, MON)


def test_overlap_partial():
    assert bookings_overlap(1, 5, 4, 8)
    assert bookings_overlap(4, 8, 1, 5)


def test_overlap_containment():
    assert bookings_overlap(1, 10, 3, 4)
    assert bookings_overlap(3, 4, 1, 10)
    assert bookings_overlap(2, 6, 2, 6)


def test_back_to_back_do_not_overlap():
    assert bookings_overlap(1, 5, 5, 9) is False
    assert bookings_overlap(5, 9, 1, 5) is False


def test_disjoint_do_not_overlap():
    assert bookings_overlap(1, 2, 7, 9) is False


def test_empty_booking_overlaps_nothing():
    assert bookings_overlap(3, 3, 1, 5) is False
    assert bookings_overlap(1, 5, 2, 2) is False


def test_overlap_rejects_reversed_booking():
    with pytest.raises(ValueError):
        bookings_overlap(5, 1, 2, 3)
    with pytest.raises(ValueError):
        bookings_overlap(1, 2, 9, 3)
