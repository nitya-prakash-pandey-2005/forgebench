import pytest

from grading import competition_ranks, letter_grade, weighted_average


def test_letter_boundaries_inclusive():
    assert letter_grade(90) == "A"
    assert letter_grade(80) == "B"
    assert letter_grade(70) == "C"
    assert letter_grade(60) == "D"


def test_letter_just_below_boundaries():
    assert letter_grade(89.9) == "B"
    assert letter_grade(79) == "C"
    assert letter_grade(69.5) == "D"
    assert letter_grade(59.99) == "F"


def test_letter_extremes():
    assert letter_grade(100) == "A"
    assert letter_grade(0) == "F"


def test_letter_rejects_out_of_range():
    with pytest.raises(ValueError):
        letter_grade(100.5)
    with pytest.raises(ValueError):
        letter_grade(-1)


def test_weighted_average_basic():
    assert weighted_average([80, 90], [1, 1]) == 85
    assert weighted_average([80, 90], [3, 1]) == 82.5


def test_weighted_average_rounds_to_two_decimals():
    assert weighted_average([70, 80, 95], [1, 1, 1]) == 81.67


def test_weighted_average_zero_weight_ignored():
    assert weighted_average([50, 100], [0, 2]) == 100


def test_weighted_average_rejects_bad_input():
    with pytest.raises(ValueError):
        weighted_average([1, 2], [1])
    with pytest.raises(ValueError):
        weighted_average([], [])
    with pytest.raises(ValueError):
        weighted_average([1, 2], [-1, 2])
    with pytest.raises(ValueError):
        weighted_average([1, 2], [0, 0])


def test_ranks_distinct_scores():
    assert competition_ranks({"ann": 70, "bob": 95, "cy": 80}) == [("bob", 1), ("cy", 2), ("ann", 3)]


def test_ranks_ties_share_and_skip():
    scores = {"ann": 90, "bob": 80, "cy": 90, "dee": 70}
    assert competition_ranks(scores) == [("ann", 1), ("cy", 1), ("bob", 3), ("dee", 4)]


def test_ranks_tie_in_middle():
    scores = {"a": 9, "b": 7, "c": 7, "d": 5}
    assert competition_ranks(scores) == [("a", 1), ("b", 2), ("c", 2), ("d", 4)]


def test_ranks_all_tied_and_empty():
    assert competition_ranks({"x": 1, "w": 1}) == [("w", 1), ("x", 1)]
    assert competition_ranks({}) == []
