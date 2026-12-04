from decimal import Decimal

import pytest

from shopcart.money import allocate, format_money, percent_of, quantize, sum_money, to_decimal


def test_quantize_rounds_to_cents():
    assert quantize("2.346") == Decimal("2.35")
    assert quantize("2.344") == Decimal("2.34")
    assert quantize(7) == Decimal("7.00")


def test_quantize_rounds_half_cents_up():
    assert quantize("0.125") == Decimal("0.13")
    assert quantize("2.345") == Decimal("2.35")


def test_to_decimal_accepts_int_str_and_decimal():
    assert to_decimal(3) == Decimal("3")
    assert to_decimal(" 4.50 ") == Decimal("4.50")
    assert to_decimal(Decimal("1.1")) == Decimal("1.1")


def test_to_decimal_rejects_float_and_bool():
    with pytest.raises(TypeError):
        to_decimal(0.1)
    with pytest.raises(TypeError):
        to_decimal(True)


def test_to_decimal_rejects_garbage_and_non_finite_values():
    for bad in ("ten", "NaN", "Infinity", ""):
        with pytest.raises(ValueError):
            to_decimal(bad)


def test_percent_of_rounds_to_cents():
    assert percent_of("80.00", 15) == Decimal("12.00")
    assert percent_of("19.99", "8.25") == Decimal("1.65")


def test_sum_money_rounds_once():
    assert sum_money(["0.333", "0.333", "0.334"]) == Decimal("1.00")
    assert sum_money([]) == Decimal("0.00")


def test_allocate_even_split_gives_leftover_cent_to_first_part():
    assert allocate("10.00", [1, 1, 1]) == [Decimal("3.34"), Decimal("3.33"), Decimal("3.33")]


def test_allocate_is_proportional_and_exact():
    assert allocate("100.00", [1, 3]) == [Decimal("25.00"), Decimal("75.00")]
    assert sum(allocate("7.01", [3, 5, 9])) == Decimal("7.01")


def test_allocate_leftover_goes_to_largest_remainder():
    assert allocate("1.00", [1, 2]) == [Decimal("0.33"), Decimal("0.67")]


def test_allocate_zero_weights_split_evenly():
    assert allocate("0.05", [0, 0]) == [Decimal("0.03"), Decimal("0.02")]


def test_allocate_rejects_bad_input():
    with pytest.raises(ValueError):
        allocate("-1.00", [1])
    with pytest.raises(ValueError):
        allocate("1.00", [1, -1])
    with pytest.raises(ValueError):
        allocate("1.00", [])
    assert allocate("0.00", []) == []


def test_format_money():
    assert format_money("1234.5") == "$1,234.50"
    assert format_money("-0.5", symbol="EUR ") == "-EUR 0.50"
    assert format_money(0) == "$0.00"
