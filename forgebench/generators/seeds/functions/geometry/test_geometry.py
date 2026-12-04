import pytest

from geometry import bounding_box, path_length, point_in_rect, polygon_area


def test_area_unit_square():
    assert polygon_area([(0, 0), (1, 0), (1, 1), (0, 1)]) == 1


def test_area_rectangle_and_triangle():
    assert polygon_area([(0, 0), (4, 0), (4, 3), (0, 3)]) == 12
    assert polygon_area([(0, 0), (4, 0), (0, 3)]) == 6
    assert polygon_area([(0, 0), (1, 0), (0, 1)]) == 0.5


def test_area_clockwise_is_positive():
    assert polygon_area([(0, 0), (0, 3), (4, 3), (4, 0)]) == 12


def test_area_offset_polygon():
    assert polygon_area([(2, 1), (5, 1), (5, 4), (2, 4)]) == 9
    assert polygon_area([(1, 1), (3, 1), (3, 2), (2, 3), (1, 2)]) == 3


def test_area_rejects_too_few_points():
    with pytest.raises(ValueError):
        polygon_area([(0, 0), (1, 1)])


def test_bbox_basic():
    assert bounding_box([(1, 5), (-2, 3), (4, -1)]) == (-2, -1, 4, 5)


def test_bbox_single_point():
    assert bounding_box([(3, 7)]) == (3, 7, 3, 7)


def test_bbox_rejects_empty():
    with pytest.raises(ValueError):
        bounding_box([])


def test_point_inside():
    assert point_in_rect((2, 3), (0, 0, 5, 5)) is True


def test_point_on_border_counts():
    assert point_in_rect((0, 3), (0, 0, 5, 5)) is True
    assert point_in_rect((5, 5), (0, 0, 5, 5)) is True
    assert point_in_rect((2, 0), (0, 0, 5, 5)) is True


def test_point_outside():
    assert point_in_rect((6, 3), (0, 0, 5, 5)) is False
    assert point_in_rect((3, -1), (0, 0, 5, 5)) is False
    assert point_in_rect((-1, 3), (0, 0, 5, 5)) is False
    assert point_in_rect((3, 6), (0, 0, 5, 5)) is False


def test_non_square_rect():
    assert point_in_rect((2, 15), (0, 10, 4, 20)) is True
    assert point_in_rect((5, 15), (0, 10, 4, 20)) is False
    assert point_in_rect((2, 9), (0, 10, 4, 20)) is False
    assert point_in_rect((2, 15), (4, 20, 0, 10)) is True


def test_rect_corners_in_any_order():
    assert point_in_rect((2, 3), (5, 5, 0, 0)) is True
    assert point_in_rect((2, 3), (5, 0, 0, 5)) is True
    assert point_in_rect((6, 3), (5, 5, 0, 0)) is False


def test_path_length_straight():
    assert path_length([(0, 0), (3, 4)]) == 5.0


def test_path_length_multiple_segments():
    assert path_length([(0, 0), (3, 4), (3, 10), (0, 10)]) == 14.0


def test_path_length_degenerate():
    assert path_length([]) == 0.0
    assert path_length([(5, 5)]) == 0.0


def test_path_length_negative_coordinates():
    assert path_length([(-3, -4), (0, 0)]) == 5.0
