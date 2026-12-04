"""Tax policies. A policy turns discounted line amounts into a tax amount."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Iterable, Optional, Protocol, Sequence

from .errors import ValidationError
from .money import ZERO, Number, percent_of, sum_money, to_decimal

if TYPE_CHECKING:  # pragma: no cover
    from .customers import Customer


@dataclass(frozen=True)
class TaxableLine:
    """A cart line after its share of the order discount has been taken off."""

    sku: str
    category: str
    amount: Decimal


class TaxPolicy(Protocol):
    def tax(self, lines: Sequence[TaxableLine], customer: Optional["Customer"] = None) -> Decimal:
        ...


class NoTax:
    """Tax-free (export orders, tests)."""

    def tax(self, lines: Sequence[TaxableLine], customer: Optional["Customer"] = None) -> Decimal:
        return ZERO


class FlatTax:
    """One rate for every taxable line; some categories may be exempt."""

    def __init__(self, rate_percent: Number, exempt_categories: Iterable[str] = ()) -> None:
        rate = to_decimal(rate_percent)
        if rate < 0 or rate > 100:
            raise ValidationError(f"tax rate must be between 0 and 100, got {rate}")
        self.rate_percent = rate
        self.exempt_categories = frozenset(category.strip().lower() for category in exempt_categories)

    def tax(self, lines: Sequence[TaxableLine], customer: Optional["Customer"] = None) -> Decimal:
        taxable = sum_money(line.amount for line in lines if line.category not in self.exempt_categories)
        return percent_of(taxable, self.rate_percent)
