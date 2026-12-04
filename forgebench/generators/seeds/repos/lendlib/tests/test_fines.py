from datetime import timedelta
from decimal import Decimal

import pytest

from lendlib.catalogue import Media
from lendlib.clock import utc
from lendlib.errors import ValidationError
from lendlib.fines import DailyFine, days_overdue, money


def test_on_time_return_is_not_overdue():
    due = utc(2026, 2, 1, 12, 0)
    assert days_overdue(due, due) == 0
    assert days_overdue(due, due - timedelta(days=2)) == 0


def test_whole_days_overdue():
    due = utc(2026, 2, 1, 12, 0)
    assert days_overdue(due, due + timedelta(days=3)) == 3


def test_partial_days_count_as_started_days():
    due = utc(2026, 2, 1, 12, 0)
    assert days_overdue(due, due + timedelta(hours=1)) == 1
    assert days_overdue(due, due + timedelta(days=2, minutes=1)) == 3


def test_daily_rates_depend_on_the_media():
    policy = DailyFine()
    due = utc(2026, 2, 1)
    late = due + timedelta(days=4)
    assert policy.fine_for(Media.BOOK, due, late) == Decimal("1.00")
    assert policy.fine_for(Media.DVD, due, late) == Decimal("4.00")
    assert DailyFine({Media.BOOK: "0.30"}).fine_for(Media.BOOK, due, late) == Decimal("1.20")


def test_late_checkin_charges_the_ledger(service, ledger, clock):
    loan = service.checkout("M001", "C0004")
    clock.advance(days=24)
    service.checkin("C0004")
    assert loan.fine == Decimal("3.00")
    assert ledger.balance("M001") == Decimal("3.00")
    assert ledger.entries("M001")[0].reason.startswith("late return of C0004")


def test_paying_fines_reduces_the_balance(ledger):
    ledger.charge("M001", "2.50", "late")
    assert ledger.pay("M001", "1.00") == Decimal("1.50")
    with pytest.raises(ValidationError):
        ledger.pay("M001", "5.00")
    with pytest.raises(ValidationError):
        ledger.pay("M001", "0")
    with pytest.raises(ValidationError):
        ledger.charge("M001", "-1", "oops")


def test_balances_are_kept_per_member(ledger):
    ledger.charge("M001", "1.00", "late")
    ledger.charge("M002", "4.00", "late")
    assert ledger.balance("M001") == Decimal("1.00")
    assert ledger.balance("M003") == Decimal("0.00")


def test_fine_policy_rejects_negative_rates_and_float_money():
    with pytest.raises(ValidationError):
        DailyFine({Media.DVD: "-1"})
    with pytest.raises(TypeError):
        money(0.5)


def test_money_rounds_half_up():
    assert money("0.125") == Decimal("0.13")
    assert money(2) == Decimal("2.00")
