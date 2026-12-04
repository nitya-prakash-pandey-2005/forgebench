from decimal import Decimal

import pytest

from shopcart.errors import ValidationError
from shopcart.pricing import Adjustment, PricingEngine, TierDiscountRule
from shopcart.shipping import FlatRateShipping, WeightBasedShipping
from shopcart.tax import FlatTax, NoTax


class HugeDiscount:
    def adjustments(self, context):
        return [Adjustment("promo:huge", "Too generous", Decimal("1000.00"))]


class NonPositiveDiscounts:
    def adjustments(self, context):
        return [Adjustment("promo:zero", "Nothing", Decimal("0.00")),
                Adjustment("promo:negative", "Negative", Decimal("-3.00"))]


def test_quote_for_a_guest(cart, engine):
    cart.add("TSHIRT-RED", 2)
    cart.add("COFFEE-1KG")
    quote = engine.quote(cart)
    assert quote.subtotal == Decimal("63.98")
    assert quote.adjustments == ()
    assert quote.discount_total == Decimal("0.00")
    assert quote.tax == Decimal("3.30")
    assert quote.shipping == Decimal("5.00")
    assert quote.total == Decimal("72.28")


def test_empty_cart_quotes_zero(cart, engine):
    quote = engine.quote(cart)
    assert (quote.subtotal, quote.tax, quote.shipping, quote.total) == (Decimal("0.00"),) * 4


def test_gold_customer_gets_five_percent_off(cart, engine, customers):
    cart.add("HEADPHONES")
    cart.add("MUG-LOGO", 2)
    quote = engine.quote(cart, customers.get("carol"))
    assert quote.adjustment("tier:gold").amount == Decimal("5.70")
    assert quote.discounted_subtotal == Decimal("108.30")
    assert quote.tax == Decimal("8.93")
    assert quote.total == Decimal("122.23")


def test_silver_customer_gets_two_percent_and_standard_customer_nothing(cart, engine, customers):
    cart.add("BOOK-PY", 2)
    assert engine.quote(cart, customers.get("bob")).adjustment("tier:silver").amount == Decimal("1.56")
    assert engine.quote(cart, customers.get("alice")).adjustments == ()


def test_discount_is_spread_over_lines_before_tax(cart, customers, clock):
    engine = PricingEngine(FlatTax("10", exempt_categories=["grocery"]), FlatRateShipping("0"), clock,
                           rules=[TierDiscountRule()])
    cart.add("COFFEE-1KG")
    cart.add("TSHIRT-RED")
    quote = engine.quote(cart, customers.get("carol"))
    assert quote.discount_total == Decimal("2.20")
    assert quote.tax == Decimal("1.90")


def test_discounts_never_exceed_the_subtotal(cart, clock):
    engine = PricingEngine(FlatTax("8.25"), FlatRateShipping("5.00"), clock, rules=[HugeDiscount()])
    cart.add("MUG-LOGO")
    quote = engine.quote(cart)
    assert quote.discount_total == Decimal("12.50")
    assert quote.tax == Decimal("0.00")
    assert quote.total == Decimal("5.00")


def test_non_positive_adjustments_are_ignored(cart, clock):
    engine = PricingEngine(NoTax(), FlatRateShipping("5.00"), clock, rules=[NonPositiveDiscounts()])
    cart.add("MUG-LOGO")
    quote = engine.quote(cart)
    assert quote.adjustments == ()
    assert quote.total == Decimal("17.50")


def test_flat_tax_validates_its_rate():
    with pytest.raises(ValidationError):
        FlatTax("-1")
    with pytest.raises(ValidationError):
        FlatTax("101")


def test_flat_rate_shipping_is_free_for_an_empty_cart(cart):
    policy = FlatRateShipping("4.99")
    assert policy.cost(cart, Decimal("0")) == Decimal("0.00")
    cart.add("MUG-LOGO")
    assert policy.cost(cart, cart.subtotal()) == Decimal("4.99")


def test_weight_based_shipping_includes_the_first_kilogram(cart):
    policy = WeightBasedShipping("4.00", "1.50")
    cart.add("BOOK-PY")
    assert policy.cost(cart, cart.subtotal()) == Decimal("4.00")
    cart.remove("BOOK-PY")
    cart.add("COFFEE-1KG", 2)
    assert policy.cost(cart, cart.subtotal()) == Decimal("5.50")


def test_weight_based_shipping_charges_every_started_kilogram(cart):
    policy = WeightBasedShipping("4.00", "1.50")
    cart.add("COFFEE-1KG", 2)
    cart.add("MUG-LOGO")
    assert policy.cost(cart, cart.subtotal()) == Decimal("7.00")
