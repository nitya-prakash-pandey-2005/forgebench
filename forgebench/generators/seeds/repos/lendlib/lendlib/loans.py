"""Lending: checkout, return (with fines) and renewal."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Dict, List, Optional

from .catalogue import Catalogue, CopyStatus, normalise_barcode
from .clock import Clock
from .errors import LoanError, NotFoundError
from .fines import ZERO, DailyFine, FineLedger
from .ids import SequentialIds
from .members import MemberRegistry


@dataclass
class Loan:
    id: str
    barcode: str
    isbn: str
    member_id: str
    borrowed_at: datetime
    due_at: datetime
    returned_at: Optional[datetime] = None
    renewals: int = 0
    fine: Decimal = ZERO

    @property
    def is_active(self) -> bool:
        return self.returned_at is None

    def is_overdue(self, now: datetime) -> bool:
        return self.is_active and now > self.due_at


class LoanService:
    """Lends copies to members and takes them back."""

    def __init__(self, catalogue: Catalogue, members: MemberRegistry, clock: Clock,
                 fine_policy: Optional[DailyFine] = None, ledger: Optional[FineLedger] = None,
                 ids: Optional[SequentialIds] = None) -> None:
        self.catalogue = catalogue
        self.members = members
        self.clock = clock
        self.fine_policy = fine_policy
        self.ledger = ledger
        self.ids = ids or SequentialIds("LN")
        self._loans: Dict[str, Loan] = {}

    def checkout(self, member_id: str, barcode: str) -> Loan:
        """Lend a copy; the due date depends on the membership type."""
        member = self.members.get(member_id)
        if not member.active:
            raise LoanError(f"member {member.id} is not active")
        copy = self.catalogue.copy(barcode)
        if copy.status is not CopyStatus.AVAILABLE:
            raise LoanError(f"copy {copy.barcode} is not available ({copy.status.value})")
        if len(self.active_loans(member.id)) >= member.policy.max_loans:
            raise LoanError(f"member {member.id} already has {member.policy.max_loans} items on loan")
        now = self.clock.now()
        loan = Loan(self.ids.next(), copy.barcode, copy.isbn, member.id, now,
                    now + timedelta(days=member.policy.loan_days))
        copy.status = CopyStatus.ON_LOAN
        self._loans[loan.id] = loan
        return loan

    def checkin(self, barcode: str) -> Loan:
        """Take a copy back; late returns are fined (and charged to the ledger)."""
        loan = self.active_loan_for(barcode)
        now = self.clock.now()
        loan.returned_at = now
        self.catalogue.copy(loan.barcode).status = CopyStatus.AVAILABLE
        if self.fine_policy is not None:
            media = self.catalogue.title(loan.isbn).media
            loan.fine = self.fine_policy.fine_for(media, loan.due_at, now, self.members.get(loan.member_id))
            if loan.fine > 0 and self.ledger is not None:
                self.ledger.charge(loan.member_id, loan.fine, f"late return of {loan.barcode} ({loan.id})")
        return loan

    def renew(self, loan_id: str) -> Loan:
        """Extend an active, not overdue loan by another loan period (counted from the due date)."""
        loan = self.get(loan_id)
        if not loan.is_active:
            raise LoanError(f"loan {loan.id} has already been returned")
        if loan.is_overdue(self.clock.now()):
            raise LoanError(f"loan {loan.id} is overdue and cannot be renewed")
        member = self.members.get(loan.member_id)
        loan.due_at = loan.due_at + timedelta(days=member.policy.loan_days)
        loan.renewals += 1
        return loan

    def get(self, loan_id: str) -> Loan:
        try:
            return self._loans[loan_id]
        except KeyError:
            raise NotFoundError(f"unknown loan: {loan_id}") from None

    def active_loan_for(self, barcode: str) -> Loan:
        code = normalise_barcode(barcode)
        for loan in self._loans.values():
            if loan.barcode == code and loan.is_active:
                return loan
        raise LoanError(f"copy {code} is not on loan")

    def active_loans(self, member_id: str) -> List[Loan]:
        key = self.members.get(member_id).id
        found = [loan for loan in self._loans.values() if loan.member_id == key and loan.is_active]
        return sorted(found, key=lambda loan: (loan.due_at, loan.id))

    def overdue(self) -> List[Loan]:
        now = self.clock.now()
        found = [loan for loan in self._loans.values() if loan.is_overdue(now)]
        return sorted(found, key=lambda loan: (loan.due_at, loan.id))

    def history(self, member_id: str) -> List[Loan]:
        key = self.members.get(member_id).id
        found = [loan for loan in self._loans.values() if loan.member_id == key]
        return sorted(found, key=lambda loan: (loan.borrowed_at, loan.id))
