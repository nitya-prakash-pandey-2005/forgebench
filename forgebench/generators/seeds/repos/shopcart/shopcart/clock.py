"""Injectable clocks.

Library code never reads the wall clock. Services receive a :class:`Clock` and
call ``clock.now()``; production wires a real clock at the application edge,
tests and simulations use :class:`ManualClock`.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional, Protocol, runtime_checkable


@runtime_checkable
class Clock(Protocol):
    """Anything with a ``now()`` that returns a timezone-aware datetime."""

    def now(self) -> datetime:
        ...


class ManualClock:
    """A clock that only moves when told to (tests, replays, simulations)."""

    def __init__(self, start: datetime) -> None:
        if start.tzinfo is None:
            raise ValueError("ManualClock needs a timezone-aware datetime")
        self._now = start

    def now(self) -> datetime:
        return self._now

    def advance(self, delta: Optional[timedelta] = None, **kwargs: float) -> datetime:
        """Move forward by ``delta`` or by ``timedelta(**kwargs)``; returns the new time."""
        step = delta if delta is not None else timedelta(**kwargs)
        if step < timedelta(0):
            raise ValueError("clocks do not run backwards")
        self._now = self._now + step
        return self._now

    def set(self, moment: datetime) -> None:
        """Jump to ``moment`` (must be timezone-aware and not in the past)."""
        if moment.tzinfo is None:
            raise ValueError("moment must be timezone-aware")
        if moment < self._now:
            raise ValueError("clocks do not run backwards")
        self._now = moment


def utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0) -> datetime:
    """Shorthand for a UTC datetime."""
    return datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)
