"""LendLib - a small library-loans backend.

* :mod:`lendlib.catalogue` titles and physical copies
* :mod:`lendlib.members`   members and membership policies
* :mod:`lendlib.loans`     checkout, return and renewal
* :mod:`lendlib.fines`     late-return fines and the fine ledger
* :mod:`lendlib.holds`     first-come-first-served holds on titles

Time always comes from an injectable clock (:mod:`lendlib.clock`).
"""
from .catalogue import Catalogue, Copy, CopyStatus, Media, Title
from .clock import ManualClock, utc
from .errors import HoldError, LendLibError, LoanError, NotFoundError, ValidationError
from .fines import DailyFine, FineLedger, days_overdue
from .holds import Hold, HoldQueue
from .loans import Loan, LoanService
from .members import Member, MembershipType, MemberRegistry

__version__ = "0.9.0"

__all__ = [
    "Catalogue", "Copy", "CopyStatus", "DailyFine", "FineLedger", "Hold", "HoldError", "HoldQueue",
    "LendLibError", "Loan", "LoanError", "LoanService", "ManualClock", "Media", "Member", "MemberRegistry",
    "MembershipType", "NotFoundError", "Title", "ValidationError", "days_overdue", "utc",
]
