"""Shipping policies. A policy prices delivery for a cart."""
from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Protocol

from .errors import ValidationError
from .money import ZERO, Number, quantize

if TYPE_CHECKING:  # pragma: no cover
    from .cart import Cart


class ShippingPolicy(Protocol):
    def cost(self, cart: "Cart", discounted_subtotal: Decimal) -> Decimal:
        ...


class FlatRateShipping:
    """The same fee for every non-empty cart."""

    def __init__(self, fee: Number) -> None:
        amount = quantize(fee)
        if amount < 0:
            raise ValidationError("shipping fee must not be negative")
        self.fee = amount

    def cost(self, cart: "Cart", discounted_subtotal: Decimal) -> Decimal:
        return ZERO if cart.is_empty() else self.fee


class WeightBasedShipping:
    """A base fee covering the first kilogram plus a rate per started extra kilogram."""

    def __init__(self, base_fee: Number, per_kg: Number) -> None:
        self.base_fee = quantize(base_fee)
        self.per_kg = quantize(per_kg)
        if self.base_fee < 0 or self.per_kg < 0:
            raise ValidationError("shipping rates must not be negative")

    def cost(self, cart: "Cart", discounted_subtotal: Decimal) -> Decimal:
        if cart.is_empty():
            return ZERO
        grams = cart.weight_grams()
        kilos = max(1, -(-grams // 1000))
        return quantize(self.base_fee + self.per_kg * (kilos - 1))
