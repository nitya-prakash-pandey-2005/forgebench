import pytest

from inventory import low_stock, merge_shipments, reorder_quantity, reserve_stock


def test_reserve_reduces_stock():
    stock = {"A1": 10, "B2": 3}
    assert reserve_stock(stock, "A1", 4) == 6
    assert stock == {"A1": 6, "B2": 3}


def test_reserve_everything_leaves_zero():
    stock = {"A1": 3}
    assert reserve_stock(stock, "A1", 3) == 0
    assert stock["A1"] == 0


def test_reserve_too_much_is_rejected_without_change():
    stock = {"A1": 3}
    with pytest.raises(ValueError):
        reserve_stock(stock, "A1", 4)
    assert stock == {"A1": 3}


def test_reserve_unknown_sku():
    with pytest.raises(KeyError):
        reserve_stock({"A1": 3}, "ZZ", 1)


def test_reserve_rejects_non_positive_quantity():
    stock = {"A1": 3}
    with pytest.raises(ValueError):
        reserve_stock(stock, "A1", 0)
    with pytest.raises(ValueError):
        reserve_stock(stock, "A1", -2)
    assert stock == {"A1": 3}


def test_reorder_nothing_when_target_reached():
    assert reorder_quantity(on_hand=50, daily_usage=5, lead_time_days=10) == 0
    assert reorder_quantity(on_hand=60, daily_usage=5, lead_time_days=10) == 0


def test_reorder_shortfall():
    assert reorder_quantity(on_hand=20, daily_usage=5, lead_time_days=10) == 30
    assert reorder_quantity(on_hand=49, daily_usage=5, lead_time_days=10) == 1


def test_reorder_includes_safety_stock():
    assert reorder_quantity(on_hand=20, daily_usage=5, lead_time_days=10, safety_stock=15) == 45


def test_reorder_rounds_up_to_packs():
    assert reorder_quantity(on_hand=20, daily_usage=5, lead_time_days=10, pack_size=12) == 36
    assert reorder_quantity(on_hand=26, daily_usage=5, lead_time_days=10, pack_size=12) == 24
    assert reorder_quantity(on_hand=14, daily_usage=5, lead_time_days=10, pack_size=12) == 36


def test_reorder_rejects_bad_pack_size():
    with pytest.raises(ValueError):
        reorder_quantity(1, 1, 1, pack_size=0)


def test_low_stock_default_threshold():
    assert low_stock({"a": 5, "b": 6, "c": 0}) == ["c", "a"]


def test_low_stock_custom_thresholds():
    stock = {"a": 5, "b": 6, "c": 9}
    assert low_stock(stock, {"b": 6, "c": 8}) == ["a", "b"]


def test_low_stock_custom_default():
    assert low_stock({"a": 5, "b": 2}, default_threshold=2) == ["b"]


def test_low_stock_ties_sorted_by_sku():
    assert low_stock({"zeta": 1, "alpha": 1, "mid": 0}) == ["mid", "alpha", "zeta"]


def test_low_stock_none():
    assert low_stock({"a": 50}) == []
    assert low_stock({}) == []


def test_merge_adds_quantities():
    assert merge_shipments({"a": 1}, [("a", 4), ("b", 2), ("a", 1)]) == {"a": 6, "b": 2}


def test_merge_does_not_modify_input():
    stock = {"a": 1}
    merge_shipments(stock, [("a", 4)])
    assert stock == {"a": 1}


def test_merge_zero_and_empty():
    assert merge_shipments({"a": 1}, []) == {"a": 1}
    assert merge_shipments({}, [("x", 0)]) == {"x": 0}


def test_merge_rejects_negative():
    with pytest.raises(ValueError):
        merge_shipments({"a": 1}, [("a", -1)])
