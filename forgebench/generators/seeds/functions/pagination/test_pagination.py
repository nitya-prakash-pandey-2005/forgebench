import pytest

from pagination import page_count, page_window, paginate

ITEMS = list(range(1, 24))  # 23 items


def test_page_count_exact_and_partial():
    assert page_count(20, 10) == 2
    assert page_count(21, 10) == 3
    assert page_count(9, 10) == 1


def test_page_count_zero_items():
    assert page_count(0, 10) == 0


def test_page_count_per_page_one():
    assert page_count(7, 1) == 7


def test_page_count_rejects_bad_input():
    with pytest.raises(ValueError):
        page_count(10, 0)
    with pytest.raises(ValueError):
        page_count(-1, 10)


def test_paginate_first_page():
    p = paginate(ITEMS, 1, 10)
    assert p["items"] == list(range(1, 11))
    assert (p["page"], p["pages"], p["has_prev"], p["has_next"]) == (1, 3, False, True)


def test_paginate_middle_page():
    p = paginate(ITEMS, 2, 10)
    assert p["items"] == list(range(11, 21))
    assert (p["has_prev"], p["has_next"]) == (True, True)


def test_paginate_last_partial_page():
    p = paginate(ITEMS, 3, 10)
    assert p["items"] == [21, 22, 23]
    assert (p["has_prev"], p["has_next"]) == (True, False)


def test_paginate_beyond_last_page():
    p = paginate(ITEMS, 4, 10)
    assert p["items"] == []
    assert p["has_next"] is False and p["pages"] == 3


def test_paginate_empty_list():
    p = paginate([], 1, 5)
    assert p == {"items": [], "page": 1, "pages": 0, "has_prev": False, "has_next": False}


def test_paginate_rejects_bad_page():
    with pytest.raises(ValueError):
        paginate(ITEMS, 0, 10)
    with pytest.raises(ValueError):
        paginate(ITEMS, 1, 0)


def test_window_all_pages_when_few():
    assert page_window(2, 3) == [1, 2, 3]
    assert page_window(5, 5) == [1, 2, 3, 4, 5]


def test_window_centred():
    assert page_window(10, 20) == [8, 9, 10, 11, 12]
    assert page_window(4, 20, width=3) == [3, 4, 5]


def test_window_even_width_extra_page_right():
    assert page_window(10, 20, width=4) == [9, 10, 11, 12]


def test_window_clamped_at_edges():
    assert page_window(1, 20) == [1, 2, 3, 4, 5]
    assert page_window(2, 20) == [1, 2, 3, 4, 5]
    assert page_window(20, 20) == [16, 17, 18, 19, 20]
    assert page_window(19, 20) == [16, 17, 18, 19, 20]


def test_window_rejects_out_of_range():
    with pytest.raises(ValueError):
        page_window(0, 10)
    with pytest.raises(ValueError):
        page_window(11, 10)
