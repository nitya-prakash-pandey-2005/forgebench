"""Feature pack: renewal limits for LendLib loans.

Members may renew a loan only a limited number of times, waiting holds can
block a renewal, and the new due date is counted from the old due date or from
today. Knobs: the limit, holds blocking, the renewal base, unlimited staff.

Original code, MIT licence, ForgeBench contributors.
"""
from __future__ import annotations

import random
import textwrap
from typing import Any, Dict, List

from forgebench.generators.repo_feature import (
    Criterion,
    FeatureSpec,
    FeatureTemplateError,
    TestCase,
    insert_after,
    replace_once,
)

NAME = "renewal_limits"
TITLE = "Renewal limits"
REPO = "lendlib"
DOMAIN = "library-loans"

PARAM_SPACE: Dict[str, List[Any]] = {
    "max_renewals": [1, 2, 3],
    "holds_block": [True, False],
    "renew_from": ["due", "now"],
    "staff_unlimited": [False, True],
}


def sample_params(rng: random.Random) -> Dict[str, Any]:
    return {knob: rng.choice(values) for knob, values in sorted(PARAM_SPACE.items())}


def normalise_params(params: Dict[str, Any]) -> Dict[str, Any]:
    p = {"max_renewals": 2, "holds_block": True, "renew_from": "due", "staff_unlimited": False}
    p.update(params)
    for knob, values in PARAM_SPACE.items():
        if p[knob] not in values:
            raise FeatureTemplateError(f"{knob}={p[knob]!r} not in {values}")
    return p


def _fill(template: str, **values: str) -> str:
    text = textwrap.dedent(template)
    for key, value in values.items():
        text = text.replace(f"__{key}__", value)
    return text


def _reference(p: Dict[str, Any], files: Dict[str, str]) -> Dict[str, str]:
    n = p["max_renewals"]
    members = files["lendlib/members.py"]
    members = replace_once(members, "from typing import Dict, Iterator, List\n",
                           "from typing import Dict, Iterator, List, Optional\n", where="members.py")
    members = replace_once(members, "    max_loans: int\n    loan_days: int\n",
                           f"    max_loans: int\n    loan_days: int\n    max_renewals: Optional[int] = {n}"
                           "   # None = unlimited\n", where="members.py")
    if p["staff_unlimited"]:
        members = replace_once(members, "MembershipPolicy(max_loans=10, loan_days=42)",
                               "MembershipPolicy(max_loans=10, loan_days=42, max_renewals=None)", where="members.py")
    loans = files["lendlib/loans.py"]
    hold_block = ""
    if p["holds_block"]:
        loans = insert_after(loans, "from .fines import ZERO, DailyFine, FineLedger\n",
                             "from .holds import HoldQueue\n", where="loans.py")
        loans = replace_once(loans, "                 ids: Optional[SequentialIds] = None) -> None:\n",
                             "                 ids: Optional[SequentialIds] = None, holds: Optional[HoldQueue] = None) -> None:\n",
                             where="loans.py")
        loans = insert_after(loans, "        self.ids = ids or SequentialIds(\"LN\")\n", "        self.holds = holds\n",
                             where="loans.py")
        hold_block = '''        if self.holds is not None:
            waiting = [hold for hold in self.holds.queue(loan.isbn) if hold.member_id != loan.member_id]
            if waiting:
                raise LoanError(f"loan {loan.id} cannot be renewed: another member has a hold on {loan.isbn}")
'''
    base = "loan.due_at" if p["renew_from"] == "due" else "self.clock.now()"
    doc = ("Extend an active, not overdue loan by another loan period (counted from the due date)."
           if p["renew_from"] == "due" else
           "Extend an active, not overdue loan: the new due date is one loan period from today.")
    loans = replace_once(loans, '''    def renew(self, loan_id: str) -> Loan:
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
''', f'''    def renew(self, loan_id: str) -> Loan:
        """{doc}"""
        loan = self.get(loan_id)
        if not loan.is_active:
            raise LoanError(f"loan {{loan.id}} has already been returned")
        if loan.is_overdue(self.clock.now()):
            raise LoanError(f"loan {{loan.id}} is overdue and cannot be renewed")
        member = self.members.get(loan.member_id)
        if self.renewals_left(loan.id) == 0:
            raise LoanError(f"loan {{loan.id}} has reached the renewal limit of {{member.policy.max_renewals}}")
{hold_block}        loan.due_at = {base} + timedelta(days=member.policy.loan_days)
        loan.renewals += 1
        return loan

    def renewals_left(self, loan_id: str) -> Optional[int]:
        """How many more times the loan may be renewed (``None`` = no limit)."""
        loan = self.get(loan_id)
        limit = self.members.get(loan.member_id).policy.max_renewals
        if limit is None:
            return None
        return max(0, limit - loan.renewals)
''', where="loans.py")
    return {"lendlib/members.py": members, "lendlib/loans.py": loans}


TEST_HEADER = '''
"""Hidden acceptance tests: renewal limits (test_acN_* checks criterion N)."""
from datetime import timedelta

import pytest

from lendlib.errors import LoanError
from lendlib.fines import DailyFine
from lendlib.loans import LoanService
from lendlib.members import MembershipPolicy

LIMIT = __LIMIT__
'''


def _criteria(p: Dict[str, Any]) -> List[Criterion]:
    n = p["max_renewals"]
    crit: List[Criterion] = []
    crit.append(Criterion(
        f"Given a standard member's active loan, when it is renewed {n} time(s), then every renewal succeeds; the "
        f"next renewal raises `LoanError` mentioning the renewal 'limit' and leaves the due date unchanged.",
        [TestCase("renewal_limit_is_enforced", '''
            loan = service.checkout("M001", "C0001")
            for _ in range(LIMIT):
                service.renew(loan.id)
            assert loan.renewals == LIMIT
            due = loan.due_at
            with pytest.raises(LoanError, match="limit"):
                service.renew(loan.id)
            assert loan.due_at == due
            assert loan.renewals == LIMIT
            ''', args="service")], key="limit"))
    crit.append(Criterion(
        f"Given `MembershipPolicy`, then it has a `max_renewals` field (default {n}) and "
        f"`LoanService.renewals_left(loan_id)` reports the renewals still allowed ({n} for a new loan, one less after "
        f"each renewal, never negative).",
        [TestCase("renewals_left_counts_down", '''
            assert MembershipPolicy(max_loans=3, loan_days=14).max_renewals == LIMIT
            loan = service.checkout("M002", "C0003")
            assert service.renewals_left(loan.id) == LIMIT
            service.renew(loan.id)
            assert service.renewals_left(loan.id) == LIMIT - 1
            ''', args="service")], key="left"))
    if p["renew_from"] == "due":
        text = ("Given a loan renewed 5 days after checkout, when it is renewed, then the new due date is the old due "
                "date plus one loan period (21 days for a standard member).")
        body = '''
            loan = service.checkout("M001", "C0001")
            old_due = loan.due_at
            clock.advance(days=5)
            service.renew(loan.id)
            assert loan.due_at == old_due + timedelta(days=21)
            assert service.renewals_left(loan.id) == LIMIT - 1
            '''
    else:
        text = ("Given a loan renewed 5 days after checkout, when it is renewed, then the new due date is one loan "
                "period from the moment of renewal (now + 21 days for a standard member), not from the old due date.")
        body = '''
            loan = service.checkout("M001", "C0001")
            clock.advance(days=5)
            service.renew(loan.id)
            assert loan.due_at == clock.now() + timedelta(days=21)
            '''
    crit.append(Criterion(text, [TestCase("new_due_date", body, args="service, clock")], key="due"))
    if p["holds_block"]:
        crit.append(Criterion(
            "Given `LoanService(..., holds=hold_queue)` and another member holding the loaned title, when the "
            "borrower tries to renew, then `LoanError` mentioning the 'hold' is raised; the borrower's own hold on "
            "the same title does not block the renewal.",
            [TestCase("holds_block_renewal", '''
                service = LoanService(catalogue, members, clock, DailyFine(), ledger, holds=holds)
                own = service.checkout("M001", "C0004")
                holds.place("M001", "9780000000035")
                service.renew(own.id)
                assert own.renewals == 1
                loan = service.checkout("M003", "C0001")
                holds.place("M002", "9780000000011")
                due = loan.due_at
                with pytest.raises(LoanError, match="hold"):
                    service.renew(loan.id)
                assert loan.due_at == due
                ''', args="catalogue, members, clock, ledger, holds")], key="holds"))
    else:
        crit.append(Criterion(
            "Given other members hold the loaned title, when the borrower renews, then holds do not block the "
            "renewal (only the renewal limit does).",
            [TestCase("holds_do_not_block_renewal", '''
                loan = service.checkout("M001", "C0004")
                holds.place("M002", "9780000000035")
                service.renew(loan.id)
                assert loan.renewals == 1
                assert service.renewals_left(loan.id) == LIMIT - 1
                ''', args="service, holds")], key="holds"))
    if p["staff_unlimited"]:
        crit.append(Criterion(
            f"Given a staff member, when they renew a loan more than {n} times, then every renewal succeeds "
            f"(staff have no renewal limit) and `renewals_left` returns `None`.",
            [TestCase("staff_renew_without_limit", '''
                loan = service.checkout("M004", "C0005")
                for _ in range(LIMIT + 2):
                    service.renew(loan.id)
                assert loan.renewals == LIMIT + 2
                assert service.renewals_left(loan.id) is None
                ''', args="service")], key="staff"))
    else:
        crit.append(Criterion(
            f"Given a staff member, then the same limit of {n} renewal(s) applies to them as to every other "
            f"membership type.",
            [TestCase("staff_have_the_same_limit", '''
                loan = service.checkout("M004", "C0005")
                for _ in range(LIMIT):
                    service.renew(loan.id)
                with pytest.raises(LoanError, match="limit"):
                    service.renew(loan.id)
                assert service.renewals_left(loan.id) == 0
                ''', args="service")], key="staff"))
    return crit


def _superseded(p: Dict[str, Any]) -> List[str]:
    """Existing tests whose behaviour this configuration changes on purpose."""
    out = []
    if p["renew_from"] == "now":
        out.append("tests/test_loans.py::test_renewal_extends_from_the_due_date")
    if p["max_renewals"] < 2:
        out.append("tests/test_loans.py::test_renewals_are_counted")
    return out


def render(params: Dict[str, Any], files: Dict[str, str]) -> FeatureSpec:
    p = normalise_params(params)
    n = p["max_renewals"]
    holds_sig = ", holds: Optional[HoldQueue] = None" if p["holds_block"] else ""
    api = f'''
# lendlib/members.py
@dataclass(frozen=True)
class MembershipPolicy:
    max_loans: int
    loan_days: int
    max_renewals: Optional[int] = {n}      # None = unlimited

# lendlib/loans.py
LoanService(catalogue, members, clock, fine_policy=None, ledger=None, ids=None{holds_sig})
LoanService.renew(self, loan_id: str) -> Loan            # LoanError when not allowed
LoanService.renewals_left(self, loan_id: str) -> Optional[int]
'''
    base = "from the old due date" if p["renew_from"] == "due" else "from the day of renewal"
    summary = (f"As the circulation manager I want to cap renewals at {n} per loan"
               + (" (staff excepted)" if p["staff_unlimited"] else "")
               + f" so that popular items come back. A renewal extends the loan by one loan period counted {base}."
               + (" A loan cannot be renewed while another member is waiting for the title." if p["holds_block"]
                  else ""))
    return FeatureSpec(
        title=f"Limit loan renewals to {n}",
        summary=summary,
        criteria=_criteria(p),
        api=api,
        reference=_reference(p, files),
        test_header=_fill(TEST_HEADER, LIMIT=str(n)),
        notes=["Existing rules stay: returned or overdue loans cannot be renewed.",
               "All times come from the injectable clock."],
        tags=["loans", "policy"],
        superseded=_superseded(p),
        knobs=dict(p),
        entrypoint="lendlib/loans.py",
    )
