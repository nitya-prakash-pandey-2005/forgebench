import pytest

from intervals import free_slots, merge_intervals, total_covered


def test_merge_overlapping():
    assert merge_intervals([(1, 4), (2, 6), (8, 10)]) == [(1, 6), (8, 10)]


def test_merge_touching():
    assert merge_intervals([(1, 3), (3, 5)]) == [(1, 5)]


def test_merge_unsorted_and_contained():
    assert merge_intervals([(8, 9), (1, 10), (2, 3)]) == [(1, 10)]
    assert merge_intervals([(5, 6), (1, 2)]) == [(1, 2), (5, 6)]
    assert merge_intervals([(6, 9), (1, 2), (5, 7)]) == [(1, 2), (5, 9)]


def test_merge_keeps_gap_of_one():
    assert merge_intervals([(1, 2), (3, 4)]) == [(1, 2), (3, 4)]


def test_merge_empty_and_single():
    assert merge_intervals([]) == []
    assert merge_intervals([(4, 4)]) == [(4, 4)]


def test_merge_does_not_modify_input():
    data = [(5, 6), (1, 2)]
    merge_intervals(data)
    assert data == [(5, 6), (1, 2)]


def test_merge_rejects_reversed_interval():
    with pytest.raises(ValueError):
        merge_intervals([(1, 2), (5, 3)])


def test_free_slots_basic():
    assert free_slots([(10, 11), (13, 14)], 9, 17) == [(9, 10), (11, 13), (14, 17)]


def test_free_slots_overlapping_busy():
    assert free_slots([(10, 12), (11, 13)], 9, 17) == [(9, 10), (13, 17)]


def test_free_slots_busy_outside_day_clipped():
    assert free_slots([(7, 10), (16, 20)], 9, 17) == [(10, 16)]
    assert free_slots([(1, 2), (20, 22)], 9, 17) == [(9, 17)]
    assert free_slots([(1, 2), (10, 11)], 9, 17) == [(9, 10), (11, 17)]


def test_free_slots_min_length():
    assert free_slots([(10, 11), (12, 14)], 9, 17, min_length=2) == [(14, 17)]
    assert free_slots([(10, 11), (13, 14)], 9, 17, min_length=2) == [(11, 13), (14, 17)]
    assert free_slots([(10, 15)], 9, 17, min_length=2) == [(15, 17)]


def test_free_slots_fully_booked_and_empty_calendar():
    assert free_slots([(8, 18)], 9, 17) == []
    assert free_slots([], 9, 17) == [(9, 17)]


def test_total_covered_counts_overlap_once():
    assert total_covered([(1, 5), (3, 7)]) == 6
    assert total_covered([(1, 2), (4, 6)]) == 3


def test_total_covered_empty():
    assert total_covered([]) == 0
