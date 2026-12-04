"""Exception hierarchy. Every error raised on purpose derives from :class:`ShopCartError`."""
from __future__ import annotations

from typing import Dict


class ShopCartError(Exception):
    """Base class for all ShopCart errors."""


class ValidationError(ShopCartError, ValueError):
    """Invalid input: bad quantity, malformed SKU, unknown region, ..."""


class NotFoundError(ShopCartError, LookupError):
    """Unknown SKU, customer, order or reservation."""


class OutOfStockError(ShopCartError):
    """Not enough stock to reserve; ``shortages`` maps SKU -> missing units."""

    def __init__(self, shortages: Dict[str, int]) -> None:
        self.shortages = dict(sorted(shortages.items()))
        detail = ", ".join(f"{sku} (short {missing})" for sku, missing in self.shortages.items())
        super().__init__(f"insufficient stock: {detail}")


class InvalidTransitionError(ShopCartError):
    """An order cannot move to the requested status."""


class PaymentError(ShopCartError):
    """A payment or refund was rejected."""
