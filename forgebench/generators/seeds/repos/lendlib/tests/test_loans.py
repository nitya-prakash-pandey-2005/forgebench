from datetime import timedelta
from decimal import Decimal

import pytest

from lendlib.catalogue import CopyStatus
from lendlib.errors import LoanError, NotFoundError
from lendlib.loans import LoanService


def test_checkout_sets_the_due_date_from_the_membership(service, clock):
    loan = service.checkout("M001", "C0001")
    assert loan.id == "LN-0001"
    assert loan.borrowed_at == clock.now()
    assert loan.due_at == clock.now() + timedelta(days=21)
    student_loan = service.checkout("M002", "C0003")
    assert student_loan.due_at == clock.now() + timedelta(days=28)


def test_staff_loan_period(service, clock):
    assert service.checkout("M004", "C0005").due_at == clock.now() + timedelta(days=42)


def test_checkout_marks_the_copy_on_loan(service, catalogue):
    service.checkout("M001", "c0001")
    assert catalogue.copy("C0001").status is CopyStatus.ON_LOAN
    with pytest.raises(LoanError):
        service.checkout("M002", "C0001")


def test_unknown_member_or_copy_raises(service):
    with pytest.raises(NotFoundError):
        service.checkout("M999", "C0001")
    with pytest.raises(NotFoundError):
        service.checkout("M001", "C9999")


def test_inactive_members_cannot_borrow(service, members):
    members.deactivate("M001")
    with pytest.raises(LoanError):
        service.checkout("M001", "C0001")


def test_lost_copies_cannot_be_borrowed(service, catalogue):
    catalogue.mark_lost("C0002")
    with pytest.raises(LoanError):
        service.checkout("M001", "C0002")


def test_member_at_the_loan_limit_cannot_borrow_more(service):
    for barcode in ("C0010", "C0011", "C0012", "C0013", "C0014"):
        service.checkout("M001", barcode)
    with pytest.raises(LoanError):
        service.checkout("M001", "C0015")
    assert len(service.active_loans("M001")) == 5


def test_loan_limit_depends_on_the_membership(service):
    for barcode in ("C0010", "C0011", "C0012", "C0013", "C0014", "C0015"):
        service.checkout("M002", barcode)
    assert len(service.active_loans("M002")) == 6


def test_checkin_returns_the_copy_and_closes_the_loan(service, catalogue, clock):
    loan = service.checkout("M001", "C0001")
    clock.advance(days=3)
    returned = service.checkin("C0001")
    assert returned is loan
    assert loan.returned_at == clock.now()
    assert not loan.is_active
    assert catalogue.copy("C0001").status is CopyStatus.AVAILABLE
    assert loan.fine == Decimal("0.00")
    with pytest.raises(LoanError):
        service.checkin("C0001")


def test_checkin_without_a_fine_policy_never_fines(catalogue, members, clock):
    service = LoanService(catalogue, members, clock)
    loan = service.checkout("M001", "C0004")
    clock.advance(days=40)
    assert service.checkin("C0004").fine == Decimal("0.00")
    assert loan.returned_at == clock.now()


def test_renewal_extends_from_the_due_date(service, clock):
    loan = service.checkout("M001", "C0001")
    original_due = loan.due_at
    clock.advance(days=5)
    service.renew(loan.id)
    assert loan.due_at == original_due + timedelta(days=21)


def test_renewals_are_counted(service):
    loan = service.checkout("M001", "C0001")
    service.renew(loan.id)
    service.renew(loan.id)
    assert loan.renewals == 2


def test_overdue_or_returned_loans_cannot_be_renewed(service, clock):
    loan = service.checkout("M001", "C0001")
    clock.advance(days=22)
    with pytest.raises(LoanError):
        service.renew(loan.id)
    service.checkin("C0001")
    with pytest.raises(LoanError):
        service.renew(loan.id)
    with pytest.raises(NotFoundError):
        service.renew("LN-9999")


def test_active_loans_overdue_and_history(service, clock):
    first = service.checkout("M001", "C0001")
    clock.advance(days=10)
    second = service.checkout("M001", "C0003")
    service.checkout("M002", "C0004")
    clock.advance(days=12)
    assert [loan.id for loan in service.active_loans("M001")] == [first.id, second.id]
    assert [loan.id for loan in service.overdue()] == [first.id]
    service.checkin("C0001")
    assert [loan.id for loan in service.history("M001")] == [first.id, second.id]
    assert [loan.id for loan in service.active_loans("M001")] == [second.id]
