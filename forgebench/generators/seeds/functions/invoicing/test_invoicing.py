from decimal import Decimal

import pytest

from invoicing import apply_discount, invoice_total, line_total, split_evenly, to_cents


def test_to_cents_rounds_half_up():
    assert to_cents("2.345") == Decimal("2.35")
    assert to_cents("2.344") == Decimal("2.34")
    assert to_cents(3) == Decimal("3.00")


def test_line_total_multiplies():
    assert line_total(3, "19.99") == Decimal("59.97")


def test_line_total_rounds_half_up():
    assert line_total(1, "0.125") == Decimal("0.13")
    assert line_total(3, "0.335") == Decimal("1.01")


def test_line_total_single_unit():
    assert line_total(1, "7") == Decimal("7.00")


def test_line_total_free_item():
    assert line_total(2, "0") == Decimal("0.00")


def test_line_total_rejects_zero_quantity():
    with pytest.raises(ValueError):
        line_total(0, "1.00")


def test_line_total_rejects_negative_quantity():
    with pytest.raises(ValueError):
        line_total(-2, "1.00")


def test_line_total_rejects_fractional_quantity():
    with pytest.raises(ValueError):
        line_total(1.5, "1.00")


def test_line_total_rejects_negative_price():
    with pytest.raises(ValueError):
        line_total(1, "-0.01")


def test_discount_basic():
    assert apply_discount("200.00", 15) == Decimal("170.00")


def test_discount_rounds_to_cents():
    assert apply_discount("19.99", 10) == Decimal("17.99")
    assert apply_discount("0.05", 50) == Decimal("0.03")


def test_discount_zero_percent_keeps_amount():
    assert apply_discount("42.50", 0) == Decimal("42.50")


def test_discount_hundred_percent_is_free():
    assert apply_discount("42.50", 100) == Decimal("0.00")


def test_discount_rejects_out_of_range():
    with pytest.raises(ValueError):
        apply_discount("10", 101)
    with pytest.raises(ValueError):
        apply_discount("10", -1)


def test_discount_fractional_percent():
    assert apply_discount("100", "12.5") == Decimal("87.50")


def test_invoice_total_with_tax():
    subtotal, tax, total = invoice_total([(2, "10.00"), (1, "5.50")], "0.08")
    assert subtotal == Decimal("25.50")
    assert tax == Decimal("2.04")
    assert total == Decimal("27.54")


def test_invoice_total_sums_rounded_lines():
    subtotal, tax, total = invoice_total([(1, "0.125"), (1, "0.125")], "0")
    assert subtotal == Decimal("0.26")
    assert (tax, total) == (Decimal("0.00"), Decimal("0.26"))


def test_invoice_total_empty():
    assert invoice_total([], "0.2") == (Decimal("0"), Decimal("0"), Decimal("0"))


def test_invoice_total_rejects_negative_tax():
    with pytest.raises(ValueError):
        invoice_total([(1, "1")], "-0.01")


def test_invoice_total_propagates_bad_lines():
    with pytest.raises(ValueError):
        invoice_total([(0, "1")], "0.1")


def test_split_evenly_exact():
    assert split_evenly(900, 3) == [300, 300, 300]


def test_split_evenly_remainder_goes_first():
    assert split_evenly(1000, 3) == [334, 333, 333]
    assert split_evenly(1001, 3) == [334, 334, 333]


def test_split_evenly_sum_preserved():
    shares = split_evenly(12345, 7)
    assert sum(shares) == 12345 and len(shares) == 7
    assert max(shares) - min(shares) <= 1


def test_split_evenly_more_people_than_cents():
    assert split_evenly(2, 4) == [1, 1, 0, 0]


def test_split_evenly_single_payer():
    assert split_evenly(77, 1) == [77]


def test_split_evenly_zero_total():
    assert split_evenly(0, 2) == [0, 0]


def test_split_evenly_rejects_bad_input():
    with pytest.raises(ValueError):
        split_evenly(100, 0)
    with pytest.raises(ValueError):
        split_evenly(-1, 2)
