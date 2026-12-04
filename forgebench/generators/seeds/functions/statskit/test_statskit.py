import pytest

from statskit import median, moving_average, percentile


def test_median_odd():
    assert median([3, 1, 2]) == 2
    assert median([7]) == 7


def test_median_even():
    assert median([4, 1, 3, 2]) == 2.5
    assert median([10, 20]) == 15


def test_median_negative_and_duplicates():
    assert median([-5, -1, -3]) == -3
    assert median([2, 2, 9, 9]) == 5.5


def test_median_does_not_modify_input():
    data = [3, 1, 2]
    median(data)
    assert data == [3, 1, 2]


def test_median_rejects_empty():
    with pytest.raises(ValueError):
        median([])


def test_moving_average_basic():
    assert moving_average([1, 2, 3, 4, 5], 2) == [1.5, 2.5, 3.5, 4.5]
    assert moving_average([1, 2, 3, 4, 5], 3) == [2.0, 3.0, 4.0]


def test_moving_average_window_one_and_full():
    assert moving_average([4, 8], 1) == [4.0, 8.0]
    assert moving_average([2, 4, 9], 3) == [5.0]


def test_moving_average_uneven_values():
    assert moving_average([10, 0, 5, 1], 2) == [5.0, 2.5, 3.0]


def test_moving_average_too_few_values():
    assert moving_average([1, 2], 3) == []
    assert moving_average([], 1) == []


def test_moving_average_rejects_bad_window():
    with pytest.raises(ValueError):
        moving_average([1, 2], 0)


def test_percentile_nearest_rank():
    data = [15, 20, 35, 40, 50]
    assert percentile(data, 30) == 20
    assert percentile(data, 40) == 20
    assert percentile(data, 50) == 35
    assert percentile(data, 100) == 50


def test_percentile_unsorted_input():
    assert percentile([50, 15, 40, 20, 35], 75) == 40


def test_percentile_extremes():
    assert percentile([3, 1, 2], 0) == 1
    assert percentile([3, 1, 2], 1) == 1
    assert percentile([9], 99) == 9


def test_percentile_rejects_bad_input():
    with pytest.raises(ValueError):
        percentile([], 50)
    with pytest.raises(ValueError):
        percentile([1], 101)
    with pytest.raises(ValueError):
        percentile([1], -1)
