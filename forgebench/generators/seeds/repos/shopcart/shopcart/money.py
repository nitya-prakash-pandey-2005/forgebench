"""Money helpers.

Every monetary amount in ShopCart is a :class:`decimal.Decimal` rounded to whole
cents with ``ROUND_HALF_UP`` - the rounding customers expect on a receipt.
Floats are rejected on purpose: ``0.1 + 0.2`` must never reach an invoice.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Iterable, List, Sequence, Union

Number = Union[int, str, Decimal]

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
HUNDRED = Decimal("100")


def to_decimal(value: Number) -> Decimal:
    """Convert ``value`` to a finite :class:`Decimal`.

    Accepts ``int``, ``str`` and ``Decimal``. ``float`` and ``bool`` raise
    :class:`TypeError`; malformed or non-finite values raise :class:`ValueError`.
    """
    if isinstance(value, (bool, float)):
        raise TypeError(f"money must be int, str or Decimal, not {type(value).__name__}")
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, (int, str)):
        try:
            result = Decimal(str(value).strip())
        except InvalidOperation:
            raise ValueError(f"not a number: {value!r}") from None
    else:
        raise TypeError(f"money must be int, str or Decimal, not {type(value).__name__}")
    if not result.is_finite():
        raise ValueError(f"not a finite number: {value!r}")
    return result


def quantize(value: Number) -> Decimal:
    """Round ``value`` to cents, half up: ``quantize("2.345") == Decimal("2.35")``."""
    return to_decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def percent_of(amount: Number, percent: Number) -> Decimal:
    """Return ``percent`` % of ``amount`` rounded to cents.

    >>> percent_of("80.00", 15)
    Decimal('12.00')
    """
    return quantize(to_decimal(amount) * to_decimal(percent) / HUNDRED)


def sum_money(amounts: Iterable[Number]) -> Decimal:
    """Add amounts exactly, then round once to cents."""
    total = Decimal(0)
    for amount in amounts:
        total += to_decimal(amount)
    return quantize(total)


def allocate(total: Number, weights: Sequence[Number]) -> List[Decimal]:
    """Split ``total`` across ``weights`` in proportion, in whole cents.

    The parts always add up to ``total`` exactly (largest-remainder method: each
    leftover cent goes to the part with the largest fractional share, earliest
    part first on ties). All-zero weights split the total evenly.

    >>> allocate("10.00", [1, 1, 1])
    [Decimal('3.34'), Decimal('3.33'), Decimal('3.33')]
    """
    amount = quantize(total)
    if amount < 0:
        raise ValueError("cannot allocate a negative amount")
    parts = [to_decimal(weight) for weight in weights]
    if not parts:
        if amount:
            raise ValueError("cannot allocate a non-zero amount over no weights")
        return []
    if any(weight < 0 for weight in parts):
        raise ValueError("weights must be non-negative")
    weight_sum = sum(parts)
    if weight_sum == 0:
        parts = [Decimal(1)] * len(parts)
        weight_sum = Decimal(len(parts))
    cents = int(amount / CENT)
    exact = [Decimal(cents) * weight / weight_sum for weight in parts]
    shares = [int(value) for value in exact]
    leftover = cents - sum(shares)
    by_remainder = sorted(range(len(parts)), key=lambda i: (-(exact[i] - shares[i]), i))
    for index in by_remainder[:leftover]:
        shares[index] += 1
    return [Decimal(share) * CENT for share in shares]


def format_money(value: Number, symbol: str = "$") -> str:
    """Format an amount for display: ``format_money("-1234.5") == "-$1,234.50"``."""
    amount = quantize(value)
    sign = "-" if amount < 0 else ""
    return f"{sign}{symbol}{abs(amount):,.2f}"
