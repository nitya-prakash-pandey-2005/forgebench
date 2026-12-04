"""Stock levels and reservations.

``on_hand`` is what is physically in the warehouse. A reservation holds stock
for a pending order; ``available = on_hand - reserved``. Paying an order
commits its reservation (the stock leaves the warehouse); cancelling a pending
order releases it.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Mapping

from .catalog import normalise_sku
from .clock import Clock
from .errors import NotFoundError, OutOfStockError, ValidationError


@dataclass
class Reservation:
    """Stock held for one pending order."""

    id: str
    items: Dict[str, int]
    created_at: datetime


def _positive(quantity: int) -> int:
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
        raise ValidationError(f"quantity must be a positive integer, got {quantity!r}")
    return quantity


class Inventory:
    """Warehouse stock per SKU plus the open reservations."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self._on_hand: Dict[str, int] = {}
        self._reservations: Dict[str, Reservation] = {}

    def receive(self, sku: str, quantity: int) -> int:
        """Book delivered stock; returns the new on-hand level."""
        key = normalise_sku(sku)
        self._on_hand[key] = self._on_hand.get(key, 0) + _positive(quantity)
        return self._on_hand[key]

    def on_hand(self, sku: str) -> int:
        return self._on_hand.get(normalise_sku(sku), 0)

    def reserved(self, sku: str) -> int:
        key = normalise_sku(sku)
        return sum(reservation.items.get(key, 0) for reservation in self._reservations.values())

    def available(self, sku: str) -> int:
        return self.on_hand(sku) - self.reserved(sku)

    def reserve(self, reservation_id: str, items: Mapping[str, int]) -> Reservation:
        """Hold stock for every item, all or nothing.

        Raises :class:`OutOfStockError` listing every shortage; nothing is held then.
        """
        if reservation_id in self._reservations:
            raise ValidationError(f"reservation {reservation_id} already exists")
        wanted: Dict[str, int] = {}
        for sku, quantity in items.items():
            key = normalise_sku(sku)
            wanted[key] = wanted.get(key, 0) + _positive(quantity)
        if not wanted:
            raise ValidationError("nothing to reserve")
        shortages = {sku: quantity - self.available(sku)
                     for sku, quantity in wanted.items() if quantity > self.available(sku)}
        if shortages:
            raise OutOfStockError(shortages)
        reservation = Reservation(reservation_id, dict(sorted(wanted.items())), self.clock.now())
        self._reservations[reservation_id] = reservation
        return reservation

    def get_reservation(self, reservation_id: str) -> Reservation:
        try:
            return self._reservations[reservation_id]
        except KeyError:
            raise NotFoundError(f"unknown reservation: {reservation_id}") from None

    def release(self, reservation_id: str) -> Reservation:
        """Drop a reservation; its stock becomes available again."""
        reservation = self.get_reservation(reservation_id)
        del self._reservations[reservation_id]
        return reservation

    def commit(self, reservation_id: str) -> Reservation:
        """Turn a reservation into a sale: the reserved units leave the warehouse."""
        reservation = self.release(reservation_id)
        for sku, quantity in reservation.items.items():
            self._on_hand[sku] = self._on_hand.get(sku, 0) - quantity
        return reservation

    def restock(self, items: Mapping[str, int]) -> None:
        """Put returned or cancelled goods back on the shelf."""
        for sku, quantity in sorted(items.items()):
            self.receive(sku, quantity)

    def reservations(self) -> List[Reservation]:
        return [self._reservations[key] for key in sorted(self._reservations)]
