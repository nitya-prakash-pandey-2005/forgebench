"""Exception hierarchy for LendLib."""
from __future__ import annotations


class LendLibError(Exception):
    """Base class for every deliberate LendLib error."""


class ValidationError(LendLibError, ValueError):
    """Malformed input (bad ISBN, blank name, negative amount, ...)."""


class NotFoundError(LendLibError, LookupError):
    """Unknown title, copy, member or loan."""


class LoanError(LendLibError):
    """A checkout, return or renewal is not allowed."""


class HoldError(LendLibError):
    """A hold cannot be placed or cancelled."""
