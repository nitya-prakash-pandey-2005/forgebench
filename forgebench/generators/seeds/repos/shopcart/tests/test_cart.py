from decimal import Decimal

import pytest

from shopcart.errors import NotFoundError, ValidationError


def test_add_creates_line_with_price_snapshot(cart):
    line = cart.add("tshirt-red", 2)
    assert (line.sku, line.quantity, line.unit_price, line.category) == (
        "TSHIRT-RED", 2, Decimal("19.99"), "apparel")
    assert line.line_total == Decimal("39.98")


def test_adding_the_same_sku_merges_lines(cart):
    cart.add("MUG-LOGO")
    cart.add("mug-logo", 3)
    assert len(cart) == 1
    assert cart.quantity_of("MUG-LOGO") == 4


def test_add_rejects_invalid_quantities(cart):
    for bad in (0, -1, 1.5, True, "2"):
        with pytest.raises(ValidationError):
            cart.add("MUG-LOGO", bad)
    assert cart.is_empty()


def test_add_rejects_inactive_and_unknown_products(cart):
    with pytest.raises(ValidationError):
        cart.add("POSTER-OLD")
    with pytest.raises(NotFoundError):
        cart.add("NOPE-1")


def test_quantity_per_line_is_capped(cart):
    cart.add("MUG-LOGO", 99)
    with pytest.raises(ValidationError):
        cart.add("MUG-LOGO")
    assert cart.quantity_of("MUG-LOGO") == 99


def test_subtotal_item_count_and_weight(cart):
    cart.add("TSHIRT-RED", 3)
    cart.add("BOOK-PY")
    cart.add("COFFEE-1KG", 2)
    assert cart.subtotal() == Decimal("146.97")
    assert cart.item_count() == 6
    assert cart.weight_grams() == 3 * 200 + 800 + 2 * 1000


def test_remove_line(cart):
    cart.add("BOOK-PY")
    removed = cart.remove("book-py")
    assert removed.sku == "BOOK-PY"
    assert cart.is_empty()
    with pytest.raises(NotFoundError):
        cart.remove("BOOK-PY")


def test_set_quantity_updates_the_line(cart):
    cart.add("MUG-LOGO", 2)
    assert cart.set_quantity("MUG-LOGO", 5).quantity == 5
    with pytest.raises(ValidationError):
        cart.set_quantity("MUG-LOGO", 100)
    with pytest.raises(NotFoundError):
        cart.set_quantity("BOOK-PY", 1)


def test_set_quantity_zero_removes_the_line(cart):
    cart.add("MUG-LOGO", 2)
    cart.add("BOOK-PY")
    assert cart.set_quantity("MUG-LOGO", 0) is None
    assert [line.sku for line in cart.lines] == ["BOOK-PY"]


def test_price_change_after_add_keeps_the_captured_price(cart, catalog):
    cart.add("HEADPHONES")
    catalog.set_price("HEADPHONES", Decimal("99.00"))
    assert cart.subtotal() == Decimal("89.00")


def test_lines_keep_insertion_order_and_clear_empties_the_cart(cart):
    cart.add("BOOK-PY")
    cart.add("MUG-LOGO")
    cart.add("TSHIRT-RED")
    assert [line.sku for line in cart.lines] == ["BOOK-PY", "MUG-LOGO", "TSHIRT-RED"]
    cart.clear()
    assert cart.is_empty()
    assert cart.subtotal() == Decimal("0.00")
    assert cart.item_count() == 0
