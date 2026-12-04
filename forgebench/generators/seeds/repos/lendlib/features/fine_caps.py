"""Feature pack: fine caps, grace periods and amnesty for LendLib.

Late fines are capped (by amount or by chargeable days), the first days late
may be free, and the library can declare a fine amnesty. Knobs: cap kind and
size, grace days and how grace works, and whether amnesty exists.

Original code, MIT licence, ForgeBench contributors.
"""
from __future__ import annotations

import random
import textwrap
from decimal import Decimal
from typing import Any, Dict, List, Optional

from forgebench.generators.repo_feature import (
    Criterion,
    FeatureSpec,
    FeatureTemplateError,
    TestCase,
    money_text,
    q,
    replace_once,
)

NAME = "fine_caps"
TITLE = "Fine caps, grace period and amnesty"
REPO = "lendlib"
DOMAIN = "library-loans"

PARAM_SPACE: Dict[str, List[Any]] = {
    "cap_kind": ["amount", "days"],
    "max_fine": ["2.50", "5.00", "10.00"],
    "max_days": [5, 10, 14],
    "grace_days": [0, 1, 2],
    "grace_mode": ["forgive", "deduct"],
    "amnesty": [False, True],
}
RATES = {"book": Decimal("0.25"), "dvd": Decimal("1.00"), "audiobook": Decimal("0.50"), "magazine": Decimal("0.10")}


def sample_params(rng: random.Random) -> Dict[str, Any]:
    return {knob: rng.choice(values) for knob, values in sorted(PARAM_SPACE.items())}


def normalise_params(params: Dict[str, Any]) -> Dict[str, Any]:
    p = {"cap_kind": "amount", "max_fine": "5.00", "max_days": 10, "grace_days": 0, "grace_mode": "deduct",
         "amnesty": False}
    p.update(params)
    if p["cap_kind"] == "amount":
        p["max_fine"] = money_text(p["max_fine"] or "5.00")
        p["max_days"] = None
    else:
        p["max_days"] = int(p["max_days"] or 10)
        p["max_fine"] = None
    if p["grace_days"] == 0:
        p["grace_mode"] = "deduct"
    for knob, values in PARAM_SPACE.items():
        if p[knob] is None and knob in ("max_fine", "max_days"):
            continue
        if p[knob] not in values:
            raise FeatureTemplateError(f"{knob}={p[knob]!r} not in {values}")
    return p


def _fill(template: str, **values: str) -> str:
    text = textwrap.dedent(template)
    for key, value in values.items():
        text = text.replace(f"__{key}__", value)
    return text


def fine(p: Dict[str, Any], media: str, days: int) -> Decimal:
    grace = p["grace_days"]
    if days <= grace:
        charged = 0
    elif p["grace_mode"] == "deduct":
        charged = days - grace
    else:
        charged = days
    if p["max_days"]:
        charged = min(charged, p["max_days"])
    amount = q(RATES[media] * charged)
    if p["max_fine"]:
        amount = min(amount, Decimal(p["max_fine"]))
    return amount


def _ctor(p: Dict[str, Any], **over: Any) -> str:
    args = []
    if p["cap_kind"] == "amount":
        args.append(f'max_fine={over.get("max_fine", repr(p["max_fine"]))}')
    else:
        args.append(f'max_days={over.get("max_days", p["max_days"])}')
    if p["grace_days"] or "grace_days" in over:
        args.append(f'grace_days={over.get("grace_days", p["grace_days"])}')
    return "DailyFine(" + ", ".join(args) + ")"


def _reference(p: Dict[str, Any], files: Dict[str, str]) -> Dict[str, str]:
    amount = p["cap_kind"] == "amount"
    cap_sig = "max_fine: Optional[Number] = None" if amount else "max_days: Optional[int] = None"
    cap_init = ('''        self.max_fine = money(max_fine) if max_fine is not None else None
        if self.max_fine is not None and self.max_fine < 0:
            raise ValidationError("max_fine must not be negative")
''' if amount else '''        if max_days is not None and (isinstance(max_days, bool) or not isinstance(max_days, int) or max_days < 1):
            raise ValidationError(f"max_days must be a positive integer, got {max_days!r}")
        self.max_days = max_days
''')
    if p["grace_mode"] == "forgive":
        grace_doc = "Returns within ``grace_days`` of the due date are free; later returns pay for every day."
        grace_code = '''        if days <= self.grace_days:
            return money(0)
'''
    else:
        grace_doc = "The first ``grace_days`` days late are never charged."
        grace_code = '''        days = max(0, days - self.grace_days)
'''
    day_cap = "" if amount else '''        if self.max_days is not None:
            days = min(days, self.max_days)
'''
    amount_cap = '''        if self.max_fine is not None:
            amount = min(amount, self.max_fine)
''' if amount else ""
    src = files["lendlib/fines.py"]
    src = replace_once(src, '''class DailyFine:
    """A fixed fee per started day overdue, depending on the media type."""

    def __init__(self, rates: Optional[Mapping[Media, Number]] = None) -> None:
        table = dict(DEFAULT_DAILY_RATES)
        for media, rate in (rates or {}).items():
            table[Media(media)] = money(rate)
        if any(rate < 0 for rate in table.values()):
            raise ValidationError("fine rates must not be negative")
        self.rates = table
''', f'''class DailyFine:
    """A fixed fee per started day overdue, depending on the media type.

    {grace_doc} A fine is capped {"at ``max_fine`` per item" if amount else "at ``max_days`` chargeable days"}.
    """

    def __init__(self, rates: Optional[Mapping[Media, Number]] = None, {cap_sig},
                 grace_days: int = 0) -> None:
        table = dict(DEFAULT_DAILY_RATES)
        for media, rate in (rates or {{}}).items():
            table[Media(media)] = money(rate)
        if any(rate < 0 for rate in table.values()):
            raise ValidationError("fine rates must not be negative")
        self.rates = table
{cap_init}        if isinstance(grace_days, bool) or not isinstance(grace_days, int) or grace_days < 0:
            raise ValidationError(f"grace_days must be a non-negative integer, got {{grace_days!r}}")
        self.grace_days = grace_days
''', where="fines.py")
    src = replace_once(src, '''        return money(self.rate_for(media) * days_overdue(due_at, returned_at))
''', f'''        days = days_overdue(due_at, returned_at)
{grace_code}{day_cap}        amount = money(self.rate_for(media) * days)
{amount_cap}        return amount
''', where="fines.py")
    if p["amnesty"]:
        src = src.rstrip("\n") + '''

    def amnesty(self, reason: str) -> Dict[str, Decimal]:
        """Waive every outstanding balance; returns ``{member_id: amount waived}`` (sorted, owing members only)."""
        waived: Dict[str, Decimal] = {}
        for member_id in sorted({entry.member_id for entry in self._entries}):
            owed = self.balance(member_id)
            if owed > 0:
                self._entries.append(LedgerEntry(member_id, -owed, f"amnesty: {reason}"))
                waived[member_id] = owed
        return waived
'''
    return {"lendlib/fines.py": src}


TEST_HEADER = '''
"""Hidden acceptance tests: fine caps, grace period and amnesty (test_acN_* checks criterion N)."""
from datetime import timedelta
from decimal import Decimal

import pytest

from lendlib.catalogue import Media
from lendlib.clock import utc
from lendlib.errors import ValidationError
from lendlib.fines import DailyFine, FineLedger
from lendlib.loans import LoanService

DUE = utc(2026, 2, 1, 12, 0)


def _late(days, hours=0):
    return DUE + timedelta(days=days, hours=hours)
'''


def _criteria(p: Dict[str, Any]) -> List[Criterion]:
    ctor = _ctor(p)
    crit: List[Criterion] = []
    long_fine = fine(p, "dvd", 30)
    if p["cap_kind"] == "amount":
        text = (f"Given `{ctor}`, when a DVD ($1.00/day) comes back 30 days late, then the fine is capped at "
                f"${p['max_fine']} per item: ${money_text(long_fine)}.")
    else:
        text = (f"Given `{ctor}`, when a DVD ($1.00/day) comes back 30 days late, then at most {p['max_days']} days "
                f"are charged: ${money_text(long_fine)}.")
    crit.append(Criterion(text, [TestCase("long_overdue_fine_is_capped", _fill('''
            policy = __CTOR__
            assert policy.fine_for(Media.DVD, DUE, _late(30)) == Decimal("__F__")
            assert policy.fine_for(Media.DVD, DUE, _late(300)) == Decimal("__F__")
            ''', CTOR=ctor, F=money_text(long_fine)))], key="cap"))
    short = fine(p, "book", 4)
    crit.append(Criterion(
        f"Given the same policy, when a book ($0.25/day) comes back 4 days late, then the cap does not bite and the "
        f"fine is ${money_text(short)}; the default `DailyFine()` stays uncapped.",
        [TestCase("short_delays_are_unaffected", _fill('''
            assert __CTOR__.fine_for(Media.BOOK, DUE, _late(4)) == Decimal("__F__")
            assert DailyFine().fine_for(Media.DVD, DUE, _late(30)) == Decimal("30.00")
            ''', CTOR=ctor, F=money_text(short)))], key="uncapped"))
    g = p["grace_days"]
    if g:
        at, after = fine(p, "dvd", g), fine(p, "dvd", g + 1)
        mode = ("then returns up to the end of the grace period are free, but a later return pays for every day late "
                "(the grace days included)" if p["grace_mode"] == "forgive" else
                "then the first grace days are never charged, also for later returns")
        crit.append(Criterion(
            f"Given a grace period of {g} day(s), when a DVD comes back {g} day(s) late it costs "
            f"${money_text(at)} and {g} day(s) and one hour late it costs ${money_text(after)}: {mode}.",
            [TestCase("grace_period", _fill('''
                policy = __CTOR__
                assert policy.fine_for(Media.DVD, DUE, _late(__G__)) == Decimal("__AT__")
                assert policy.fine_for(Media.DVD, DUE, _late(__G__, hours=1)) == Decimal("__AFTER__")
                ''', CTOR=ctor, G=str(g), AT=money_text(at), AFTER=money_text(after)))], key="grace"))
    else:
        crit.append(Criterion(
            "Given no grace period (`grace_days=0`, the default), when an item is one hour late, then a full day is "
            "charged ($1.00 for a DVD).",
            [TestCase("no_grace_period", _fill('''
                assert __CTOR__.fine_for(Media.DVD, DUE, _late(0, hours=1)) == Decimal("1.00")
                assert __CTOR__.grace_days == 0
                ''', CTOR=ctor))], key="grace"))
    integ = fine(p, "dvd", 30)
    crit.append(Criterion(
        f"Given `LoanService(..., fine_policy={ctor}, ledger=ledger)`, when a member returns a DVD 30 days after its "
        f"due date, then `loan.fine` and the member's ledger balance are both ${money_text(integ)}.",
        [TestCase("checkin_charges_the_capped_fine", _fill('''
            service = LoanService(catalogue, members, clock, __CTOR__, ledger)
            loan = service.checkout("M001", "C0004")
            clock.advance(days=21 + 30)
            service.checkin("C0004")
            assert loan.fine == Decimal("__F__")
            assert ledger.balance("M001") == Decimal("__F__")
            ''', CTOR=ctor, F=money_text(integ)), args="catalogue, members, clock, ledger")], key="loans"))
    bad = "max_fine=\"-1.00\"" if p["cap_kind"] == "amount" else "max_days=0"
    crit.append(Criterion(
        f"Given an invalid policy ({'a negative `max_fine`' if p['cap_kind'] == 'amount' else '`max_days` below 1'} "
        f"or a negative `grace_days`), when `DailyFine` is created, then `ValidationError` is raised.",
        [TestCase("invalid_policies_are_rejected", _fill('''
            with pytest.raises(ValidationError):
                DailyFine(__BAD__)
            with pytest.raises(ValidationError):
                DailyFine(grace_days=-1)
            ''', BAD=bad))], key="validation"))
    if p["amnesty"]:
        crit.append(Criterion(
            "Given members with outstanding fines, when `ledger.amnesty(reason)` is declared, then every positive "
            "balance is waived by a credit entry whose reason starts with 'amnesty', the waived amounts are returned "
            "as `{member_id: Decimal}` (members owing nothing are left out) and all balances become $0.00.",
            [TestCase("amnesty_waives_balances", '''
                ledger = FineLedger()
                ledger.charge("M001", "3.50", "late DVD")
                ledger.charge("M002", "1.25", "late book")
                ledger.charge("M003", "2.00", "late book")
                ledger.pay("M003", "2.00")
                assert ledger.amnesty("library centenary") == {"M001": Decimal("3.50"), "M002": Decimal("1.25")}
                assert [ledger.balance(m) for m in ("M001", "M002", "M003")] == [Decimal("0.00")] * 3
                assert ledger.entries("M001")[-1].reason.startswith("amnesty")
                assert ledger.amnesty("again") == {}
                ''')], key="amnesty"))
    return crit


def render(params: Dict[str, Any], files: Dict[str, str]) -> FeatureSpec:
    p = normalise_params(params)
    cap_sig = "max_fine: Optional[Number] = None" if p["cap_kind"] == "amount" else "max_days: Optional[int] = None"
    api = f'''
# lendlib/fines.py
class DailyFine:
    def __init__(self, rates: Optional[Mapping[Media, Number]] = None, {cap_sig},
                 grace_days: int = 0) -> None
    def fine_for(self, media, due_at, returned_at, member=None) -> Decimal
''' + ("class FineLedger:\n    def amnesty(self, reason: str) -> Dict[str, Decimal]\n" if p["amnesty"] else "")
    cap = (f"capped at ${p['max_fine']} per item" if p["cap_kind"] == "amount"
           else f"capped at {p['max_days']} chargeable days")
    grace = ""
    if p["grace_days"]:
        grace = (f" Items returned within {p['grace_days']} day(s) of the due date are not fined."
                 if p["grace_mode"] == "forgive" else f" The first {p['grace_days']} day(s) late are never charged.")
    summary = (f"As the library board we want fairer late fines: a fine is {cap}.{grace}"
               + (" The board must also be able to declare a fine amnesty that clears every balance." if p["amnesty"]
                  else ""))
    return FeatureSpec(
        title=f"Fair fines: {cap}" + (f", {p['grace_days']}-day grace" if p["grace_days"] else ""),
        summary=summary,
        criteria=_criteria(p),
        api=api,
        reference=_reference(p, files),
        test_header=TEST_HEADER,
        notes=["Days overdue are still counted as started days (`days_overdue`).",
               "`DailyFine()` with no new arguments must behave exactly as before."],
        tags=["fines", "policy"],
        knobs=dict(p),
        entrypoint="lendlib/fines.py",
    )
