"""Holds: members queue up for a title, first come first served."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional

from .catalogue import normalise_isbn
from .clock import Clock
from .errors import HoldError


@dataclass(frozen=True)
class Hold:
    member_id: str
    isbn: str
    placed_at: datetime


class HoldQueue:
    """One FIFO queue of holds per title."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self._queues: Dict[str, List[Hold]] = {}

    def place(self, member_id: str, isbn: str) -> Hold:
        key = normalise_isbn(isbn)
        member = str(member_id).strip().upper()
        queue = self._queues.setdefault(key, [])
        if any(hold.member_id == member for hold in queue):
            raise HoldError(f"{member} already holds {key}")
        hold = Hold(member, key, self.clock.now())
        queue.append(hold)
        return hold

    def cancel(self, member_id: str, isbn: str) -> Hold:
        key = normalise_isbn(isbn)
        member = str(member_id).strip().upper()
        queue = self._queues.get(key, [])
        for index, hold in enumerate(queue):
            if hold.member_id == member:
                return queue.pop(index)
        raise HoldError(f"{member} has no hold on {key}")

    def queue(self, isbn: str) -> List[Hold]:
        return list(self._queues.get(normalise_isbn(isbn), []))

    def position(self, member_id: str, isbn: str) -> Optional[int]:
        """1-based place in the queue, or ``None`` without a hold."""
        member = str(member_id).strip().upper()
        for index, hold in enumerate(self.queue(isbn), start=1):
            if hold.member_id == member:
                return index
        return None

    def has_holds(self, isbn: str) -> bool:
        return bool(self._queues.get(normalise_isbn(isbn)))

    def next_hold(self, isbn: str) -> Optional[Hold]:
        queue = self._queues.get(normalise_isbn(isbn))
        return queue[0] if queue else None

    def pop_next(self, isbn: str) -> Optional[Hold]:
        queue = self._queues.get(normalise_isbn(isbn))
        return queue.pop(0) if queue else None

    def holds_for(self, member_id: str) -> List[Hold]:
        member = str(member_id).strip().upper()
        found = [hold for queue in self._queues.values() for hold in queue if hold.member_id == member]
        return sorted(found, key=lambda hold: (hold.placed_at, hold.isbn))
