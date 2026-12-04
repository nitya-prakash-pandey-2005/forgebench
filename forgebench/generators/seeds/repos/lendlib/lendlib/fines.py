"""Late-return fines and the per-member fine ledger."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Dict, List, Mapping, Optional, Union

from .catalogue import Media
from .errors import ValidationError

if TYPE_CHECKING:  # pragma: no cover
    from .members import Member

Number = Union[int, str, Decimal]
CENT = Decimal("0.01")
ZERO = Decimal("0.00")
SECONDS_PER_DAY = 24 * 60 * 60

DEFAULT_DAILY_RATES: Dict[Media, Decimal] = {
    Media.BOOK: Decimal("0.25"),
    Media.DVD: Decimal("1.00"),
    Media.AUDIOBOOK: Decimal("0.50"),
    Media.MAGAZINE: Decimal("0.10"),
}


def money(value: Number) -> Decimal:
    """Decimal rounded half-up to cents (floats rejected)."""
    if isinstance(value, float):
        raise TypeError("use str or Decimal for money, not float")
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def days_overdue(due_at: datetime, returned_at: datetime) -> int:
    """Started days between ``due_at`` and ``returned_at`` (0 when returned on time).

    One hour late counts as one day; exactly 24 hours late is still one day.
    """
    if returned_at <= due_at:
        return 0
    seconds = int((returned_at - due_at).total_seconds())
    return -(-seconds // SECONDS_PER_DAY)


class DailyFine:
    """A fixed fee per started day overdue, depending on the media type."""

    def __init__(self, rates: Optional[Mapping[Media, Number]] = None) -> None:
        table = dict(DEFAULT_DAILY_RATES)
        for media, rate in (rates or {}).items():
            table[Media(media)] = money(rate)
        if any(rate < 0 for rate in table.values()):
            raise ValidationError("fine rates must not be negative")
        self.rates = table

    def rate_for(self, media: Media) -> Decimal:
        return self.rates[Media(media)]

    def fine_for(self, media: Media, due_at: datetime, returned_at: datetime,
                 member: Optional["Member"] = None) -> Decimal:
        return money(self.rate_for(media) * days_overdue(due_at, returned_at))


@dataclass(frozen=True)
class LedgerEntry:
    """A charge (positive amount) or a payment (negative amount)."""

    member_id: str
    amount: Decimal
    reason: str


class FineLedger:
    """What every member owes."""

    def __init__(self) -> None:
        self._entries: List[LedgerEntry] = []

    def charge(self, member_id: str, amount: Number, reason: str) -> Decimal:
        value = money(amount)
        if value <= 0:
            raise ValidationError("a charge must be positive")
        self._entries.append(LedgerEntry(member_id, value, reason))
        return self.balance(member_id)

    def pay(self, member_id: str, amount: Number) -> Decimal:
        """Record a payment; paying more than is owed is rejected. Returns the new balance."""
        value = money(amount)
        if value <= 0:
            raise ValidationError("a payment must be positive")
        if value > self.balance(member_id):
            raise ValidationError(f"payment {value} exceeds the balance {self.balance(member_id)}")
        self._entries.append(LedgerEntry(member_id, -value, "payment"))
        return self.balance(member_id)

    def balance(self, member_id: str) -> Decimal:
        return money(sum((entry.amount for entry in self._entries if entry.member_id == member_id), ZERO))

    def entries(self, member_id: str) -> List[LedgerEntry]:
        return [entry for entry in self._entries if entry.member_id == member_id]
