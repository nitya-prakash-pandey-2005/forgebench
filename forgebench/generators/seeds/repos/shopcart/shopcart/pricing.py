"""The pricing pipeline: subtotal -> discounts -> tax -> shipping -> total.

A :class:`PricingEngine` asks every :class:`PricingRule` for :class:`Adjustment`
objects (reductions of the subtotal), spreads the discount over the cart lines
so category-dependent tax rules see discounted amounts, then adds tax and
shipping. All amounts are Decimal cents (see :mod:`shopcart.money`).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import List, Optional, Protocol, Sequence, Tuple

from .cart import Cart
from .clock import Clock
from .customers import TIER_DISCOUNT_PERCENT, Customer
from .money import allocate, percent_of, quantize, sum_money
from .shipping import ShippingPolicy
from .tax import TaxableLine, TaxPolicy


@dataclass(frozen=True)
class Adjustment:
    """A reduction of the order subtotal; ``amount`` is positive and in cents."""

    source: str
    description: str
    amount: Decimal


@dataclass(frozen=True)
class Quote:
    """The priced breakdown of a cart."""

    subtotal: Decimal
    adjustments: Tuple[Adjustment, ...]
    discount_total: Decimal
    tax: Decimal
    shipping: Decimal
    total: Decimal

    @property
    def discounted_subtotal(self) -> Decimal:
        return quantize(self.subtotal - self.discount_total)

    def adjustment(self, source: str) -> Optional[Adjustment]:
        """The first adjustment produced by ``source`` (e.g. ``"tier:gold"``), if any."""
        for adjustment in self.adjustments:
            if adjustment.source == source:
                return adjustment
        return None


@dataclass(frozen=True)
class PricingContext:
    """Everything a pricing rule may look at."""

    cart: Cart
    customer: Optional[Customer]
    now: datetime


class PricingRule(Protocol):
    def adjustments(self, context: PricingContext) -> List[Adjustment]:
        ...


class TierDiscountRule:
    """Silver and gold customers get a percentage off the subtotal."""

    def adjustments(self, context: PricingContext) -> List[Adjustment]:
        customer = context.customer
        if customer is None:
            return []
        percent = TIER_DISCOUNT_PERCENT.get(customer.tier, Decimal(0))
        amount = percent_of(context.cart.subtotal(), percent)
        if amount <= 0:
            return []
        label = customer.tier.value
        return [Adjustment(f"tier:{label}", f"{label.title()} member discount ({percent}%)", amount)]


def taxable_lines(cart: Cart, discount_total: Decimal) -> List[TaxableLine]:
    """Spread ``discount_total`` over the cart lines in proportion to their totals."""
    lines = cart.lines
    if not lines:
        return []
    shares = allocate(discount_total, [line.line_total for line in lines])
    return [TaxableLine(sku=line.sku, category=line.category, amount=quantize(line.line_total - share))
            for line, share in zip(lines, shares)]


class PricingEngine:
    """Prices carts. Rules run in the order given; discounts never exceed the subtotal."""

    def __init__(self, tax_policy: TaxPolicy, shipping_policy: ShippingPolicy, clock: Clock,
                 rules: Sequence[PricingRule] = ()) -> None:
        self.tax_policy = tax_policy
        self.shipping_policy = shipping_policy
        self.clock = clock
        self.rules = list(rules)

    def quote(self, cart: Cart, customer: Optional[Customer] = None) -> Quote:
        context = PricingContext(cart=cart, customer=customer, now=self.clock.now())
        subtotal = cart.subtotal()
        adjustments = self._adjustments(context)
        discount_total = min(sum_money(adjustment.amount for adjustment in adjustments), subtotal)
        discounted = quantize(subtotal - discount_total)
        tax = self.tax_policy.tax(taxable_lines(cart, discount_total), customer)
        shipping = self.shipping_policy.cost(cart, discounted)
        return Quote(subtotal=subtotal, adjustments=tuple(adjustments), discount_total=discount_total,
                     tax=tax, shipping=shipping, total=quantize(discounted + tax + shipping))

    def _adjustments(self, context: PricingContext) -> List[Adjustment]:
        found: List[Adjustment] = []
        for rule in self.rules:
            for adjustment in rule.adjustments(context):
                if adjustment.amount > 0:
                    found.append(adjustment)
        return found
