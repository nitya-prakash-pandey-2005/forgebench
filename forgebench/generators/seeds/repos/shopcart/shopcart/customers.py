"""Customers and loyalty tiers."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Dict, Iterable, Iterator, Optional, Tuple

from .errors import NotFoundError, ValidationError
from .money import ZERO, Number, quantize


class Tier(str, Enum):
    """Loyalty tier, earned through lifetime spend."""

    STANDARD = "standard"
    SILVER = "silver"
    GOLD = "gold"

    @property
    def rank(self) -> int:
        return _TIER_RANK[self]


_TIER_RANK = {Tier.STANDARD: 0, Tier.SILVER: 1, Tier.GOLD: 2}

#: Lifetime spend needed for each tier, highest tier first.
TIER_THRESHOLDS: Tuple[Tuple[Decimal, Tier], ...] = (
    (Decimal("2000.00"), Tier.GOLD),
    (Decimal("500.00"), Tier.SILVER),
)

#: Percentage taken off the subtotal for members of each tier.
TIER_DISCOUNT_PERCENT: Dict[Tier, Decimal] = {
    Tier.STANDARD: Decimal("0"),
    Tier.SILVER: Decimal("2"),
    Tier.GOLD: Decimal("5"),
}

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
REGION_PATTERN = re.compile(r"^[A-Z]{2}(-[A-Z0-9]{1,3})?$")


def tier_for_spend(lifetime_spend: Number) -> Tier:
    """The tier earned by ``lifetime_spend`` (thresholds are inclusive)."""
    spend = quantize(lifetime_spend)
    for threshold, tier in TIER_THRESHOLDS:
        if spend >= threshold:
            return tier
    return Tier.STANDARD


@dataclass
class Customer:
    """A registered customer. ``region`` is an ISO-style code such as ``US-CA`` or ``DE``."""

    id: str
    name: str
    email: str
    tier: Tier = Tier.STANDARD
    region: str = "US-CA"
    lifetime_spend: Decimal = ZERO

    def __post_init__(self) -> None:
        self.id = str(self.id).strip()
        if not self.id:
            raise ValidationError("customer id is required")
        self.name = str(self.name).strip()
        if not self.name:
            raise ValidationError("customer name is required")
        email = str(self.email).strip().lower()
        if not EMAIL_PATTERN.match(email):
            raise ValidationError(f"invalid email: {self.email!r}")
        self.email = email
        region = str(self.region).strip().upper()
        if not REGION_PATTERN.match(region):
            raise ValidationError(f"invalid region: {self.region!r}")
        self.region = region
        self.tier = Tier(self.tier)
        self.lifetime_spend = quantize(self.lifetime_spend)


class CustomerDirectory:
    """Registered customers, unique by id and by e-mail address."""

    def __init__(self, customers: Iterable[Customer] = ()) -> None:
        self._by_id: Dict[str, Customer] = {}
        for customer in customers:
            self.add(customer)

    def add(self, customer: Customer) -> Customer:
        if customer.id in self._by_id:
            raise ValidationError(f"duplicate customer id: {customer.id}")
        if self.find_by_email(customer.email) is not None:
            raise ValidationError(f"email already registered: {customer.email}")
        self._by_id[customer.id] = customer
        return customer

    def get(self, customer_id: str) -> Customer:
        try:
            return self._by_id[customer_id]
        except KeyError:
            raise NotFoundError(f"unknown customer: {customer_id}") from None

    def find_by_email(self, email: str) -> Optional[Customer]:
        wanted = email.strip().lower()
        for customer in self._by_id.values():
            if customer.email == wanted:
                return customer
        return None

    def record_spend(self, customer_id: str, amount: Number) -> Customer:
        """Add ``amount`` to the lifetime spend and upgrade the tier when a threshold is crossed.

        Tiers never downgrade.
        """
        customer = self.get(customer_id)
        value = quantize(amount)
        if value < 0:
            raise ValidationError("spend must not be negative")
        customer.lifetime_spend = quantize(customer.lifetime_spend + value)
        earned = tier_for_spend(customer.lifetime_spend)
        if earned.rank > customer.tier.rank:
            customer.tier = earned
        return customer

    def __len__(self) -> int:
        return len(self._by_id)

    def __iter__(self) -> Iterator[Customer]:
        return iter(sorted(self._by_id.values(), key=lambda customer: customer.id))
