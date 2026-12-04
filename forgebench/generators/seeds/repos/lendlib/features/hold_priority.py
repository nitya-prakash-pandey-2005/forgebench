"""Feature pack: priority holds for LendLib.

Some membership types go to the front of a title's hold queue (first come,
first served within each class), members may hold only a few titles at once,
and stale holds can expire. Knobs: priority classes, the per-member cap, expiry.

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
    replace_once,
)

NAME = "hold_priority"
TITLE = "Priority holds"
REPO = "lendlib"
DOMAIN = "library-loans"

PRIORITY = {"staff": ["STAFF"], "staff+senior": ["SENIOR", "STAFF"], "student": ["STUDENT"]}
MEMBER_OF = {"STANDARD": "M001", "STUDENT": "M002", "SENIOR": "M003", "STAFF": "M004"}
PARAM_SPACE: Dict[str, List[Any]] = {
    "priority": sorted(PRIORITY),
    "max_holds": [None, 2, 3],
    "expiry_days": [None, 7, 14],
}
ISBNS = ["9780000000011", "9780000000028", "9780000000035", "9780000000042"]


def sample_params(rng: random.Random) -> Dict[str, Any]:
    return {knob: rng.choice(values) for knob, values in sorted(PARAM_SPACE.items())}


def normalise_params(params: Dict[str, Any]) -> Dict[str, Any]:
    p = {"priority": "staff", "max_holds": None, "expiry_days": None}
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
    classes = ", ".join(f"MembershipType.{c}" for c in PRIORITY[p["priority"]])
    cap = p["max_holds"]
    days = p["expiry_days"]
    cap_init = f"        self.max_holds = {cap}\n" if cap else ""
    cap_check = ('''        if len(self.holds_for(member)) >= self.max_holds:
            raise HoldError(f"{member} has reached the limit of {self.max_holds} holds")
''' if cap else "")
    purge_call = "        self._purge(key)\n" if days else ""
    purge_fn = (f'''
    def _purge(self, key: str) -> None:
        """Drop holds placed more than HOLD_DAYS days ago (a hold is valid for exactly that long)."""
        queue = self._queues.get(key)
        if queue:
            cutoff = self.clock.now() - timedelta(days=HOLD_DAYS)
            queue[:] = [hold for hold in queue if hold.placed_at >= cutoff]
''' if days else "")
    expiry_const = f"\n#: Holds lapse when unfilled for longer than this many days.\nHOLD_DAYS = {days}\n" if days else ""
    src = files["lendlib/holds.py"]
    src = replace_once(src, '"""Holds: members queue up for a title, first come first served."""\n',
                       '"""Holds: members queue up for a title.\n\n'
                       'Priority members (see ``PRIORITY_MEMBERSHIPS``) go ahead of everybody else;\n'
                       'within each class it is first come, first served.\n"""\n', where="holds.py")
    src = replace_once(src, "from datetime import datetime\nfrom typing import Dict, List, Optional\n",
                       "from datetime import datetime" + (", timedelta" if days else "") +
                       "\nfrom typing import Dict, List, Optional\n", where="holds.py")
    src = replace_once(src, "from .errors import HoldError\n",
                       "from .errors import HoldError\nfrom .members import MemberRegistry, MembershipType\n\n"
                       f"#: Membership types whose holds jump the queue.\nPRIORITY_MEMBERSHIPS = frozenset({{{classes}}})\n"
                       + expiry_const, where="holds.py")
    src = replace_once(src, "    placed_at: datetime\n", "    placed_at: datetime\n    priority: bool = False\n",
                       where="holds.py")
    src = replace_once(src, '''    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self._queues: Dict[str, List[Hold]] = {}
''', f'''    def __init__(self, clock: Clock, members: Optional[MemberRegistry] = None) -> None:
        self.clock = clock
        self.members = members
        self._queues: Dict[str, List[Hold]] = {{}}
{cap_init}
    def _is_priority(self, member_id: str) -> bool:
        if self.members is None:
            return False
        return self.members.get(member_id).membership in PRIORITY_MEMBERSHIPS
{purge_fn}''', where="holds.py")
    src = replace_once(src, '''        queue = self._queues.setdefault(key, [])
        if any(hold.member_id == member for hold in queue):
            raise HoldError(f"{member} already holds {key}")
        hold = Hold(member, key, self.clock.now())
        queue.append(hold)
        return hold
''', f'''{purge_call}        queue = self._queues.setdefault(key, [])
        if any(hold.member_id == member for hold in queue):
            raise HoldError(f"{{member}} already holds {{key}}")
{cap_check}        hold = Hold(member, key, self.clock.now(), self._is_priority(member))
        if hold.priority:
            index = sum(1 for existing in queue if existing.priority)
            queue.insert(index, hold)
        else:
            queue.append(hold)
        return hold
''', where="holds.py")
    if days:
        src = replace_once(src, '''    def queue(self, isbn: str) -> List[Hold]:
        return list(self._queues.get(normalise_isbn(isbn), []))
''', '''    def queue(self, isbn: str) -> List[Hold]:
        key = normalise_isbn(isbn)
        self._purge(key)
        return list(self._queues.get(key, []))
''', where="holds.py")
        src = replace_once(src, '''    def has_holds(self, isbn: str) -> bool:
        return bool(self._queues.get(normalise_isbn(isbn)))

    def next_hold(self, isbn: str) -> Optional[Hold]:
        queue = self._queues.get(normalise_isbn(isbn))
        return queue[0] if queue else None

    def pop_next(self, isbn: str) -> Optional[Hold]:
        queue = self._queues.get(normalise_isbn(isbn))
        return queue.pop(0) if queue else None
''', '''    def has_holds(self, isbn: str) -> bool:
        return bool(self.queue(isbn))

    def next_hold(self, isbn: str) -> Optional[Hold]:
        queue = self.queue(isbn)
        return queue[0] if queue else None

    def pop_next(self, isbn: str) -> Optional[Hold]:
        key = normalise_isbn(isbn)
        self._purge(key)
        queue = self._queues.get(key)
        return queue.pop(0) if queue else None
''', where="holds.py")
        src = replace_once(src, '''        member = str(member_id).strip().upper()
        found = [hold for queue in self._queues.values() for hold in queue if hold.member_id == member]
''', '''        member = str(member_id).strip().upper()
        for key in list(self._queues):
            self._purge(key)
        found = [hold for queue in self._queues.values() for hold in queue if hold.member_id == member]
''', where="holds.py")
    return {"lendlib/holds.py": src}


TEST_HEADER = '''
"""Hidden acceptance tests: priority holds (test_acN_* checks criterion N)."""
from datetime import timedelta

import pytest

from lendlib.errors import HoldError
from lendlib.holds import HoldQueue

ISBN = "9780000000028"


def _queue(clock, members):
    return HoldQueue(clock, members)


def _order(queue, isbn=ISBN):
    return [hold.member_id for hold in queue.queue(isbn)]
'''


def _criteria(p: Dict[str, Any]) -> List[Criterion]:
    prio = PRIORITY[p["priority"]]
    prio_members = [MEMBER_OF[c] for c in prio]
    others = [m for c, m in sorted(MEMBER_OF.items(), key=lambda kv: kv[1]) if c not in prio]
    arrival = sorted(MEMBER_OF.values())            # M001, M002, M003, M004 place holds in this order
    expected = [m for m in arrival if m in prio_members] + [m for m in arrival if m not in prio_members]
    names = " and ".join(c.lower() for c in prio)
    crit: List[Criterion] = []
    crit.append(Criterion(
        f"Given `HoldQueue(clock, members)` and holds placed one hour apart by members M001 (standard), M002 "
        f"(student), M003 (senior) and M004 (staff), when the queue is read, then {names} members come first and "
        f"everyone keeps first-come-first-served order within their class: {', '.join(expected)}; each `Hold` "
        f"records `priority=True` or `False`.",
        [TestCase("priority_members_go_first", _fill('''
            queue = _queue(clock, members)
            for member in ("M001", "M002", "M003", "M004"):
                queue.place(member, ISBN)
                clock.advance(hours=1)
            assert _order(queue) == __EXP__
            assert [hold.priority for hold in queue.queue(ISBN)] == __FLAGS__
            ''', EXP=repr(expected), FLAGS=repr([m in prio_members for m in expected])), args="clock, members")],
        key="priority"))
    late = prio_members[0]
    crit.append(Criterion(
        f"Given a queue with two non-priority holds, when a priority member ({late}) places a hold later, then "
        f"`position`, `next_hold` and `pop_next` treat {late} as first in line.",
        [TestCase("position_next_and_pop_follow_priority", _fill('''
            queue = _queue(clock, members)
            queue.place("__A__", ISBN)
            queue.place("__B__", ISBN)
            clock.advance(days=1)
            queue.place("__LATE__", ISBN)
            assert queue.position("__LATE__", ISBN) == 1
            assert queue.position("__A__", ISBN) == 2
            assert queue.next_hold(ISBN).member_id == "__LATE__"
            assert queue.pop_next(ISBN).member_id == "__LATE__"
            assert queue.pop_next(ISBN).member_id == "__A__"
            ''', A=others[0], B=others[1], LATE=late), args="clock, members")], key="api"))
    crit.append(Criterion(
        "Given a `HoldQueue(clock)` created without a member registry, when holds are placed, then the queue is "
        "plain first come, first served as before (no hold is a priority hold).",
        [TestCase("no_registry_means_fifo", '''
            queue = HoldQueue(clock)
            for member in ("M004", "M001", "M003"):
                queue.place(member, ISBN)
            assert _order(queue) == ["M004", "M001", "M003"]
            assert not any(hold.priority for hold in queue.queue(ISBN))
            ''', args="clock")], key="compat"))
    if p["max_holds"]:
        cap = p["max_holds"]
        crit.append(Criterion(
            f"Given a member already holding {cap} titles, when they place another hold, then `HoldError` mentioning "
            f"the 'limit' is raised; after cancelling one of their holds they can place a new one.",
            [TestCase("hold_limit_per_member", _fill('''
                queue = _queue(clock, members)
                isbns = __ISBNS__
                for isbn in isbns[:__CAP__]:
                    queue.place("M001", isbn)
                with pytest.raises(HoldError, match="limit"):
                    queue.place("M001", isbns[__CAP__])
                queue.cancel("M001", isbns[0])
                queue.place("M001", isbns[__CAP__])
                assert len(queue.holds_for("M001")) == __CAP__
                ''', ISBNS=repr(ISBNS), CAP=str(cap)), args="clock, members")], key="cap"))
    else:
        crit.append(Criterion(
            "Given there is no cap on holds per member, when one member holds four different titles, then all four "
            "holds are accepted and listed by `holds_for` in the order they were placed.",
            [TestCase("no_hold_limit", _fill('''
                queue = _queue(clock, members)
                for isbn in __ISBNS__:
                    queue.place("M002", isbn)
                    clock.advance(hours=1)
                assert [hold.isbn for hold in queue.holds_for("M002")] == __ISBNS__
                ''', ISBNS=repr(ISBNS)), args="clock, members")], key="cap"))
    if p["expiry_days"]:
        days = p["expiry_days"]
        crit.append(Criterion(
            f"Given holds expire when unfilled for more than {days} days, when the queue is read exactly {days} days "
            f"after a hold was placed, then it is still there; one minute later it has been dropped from `queue`, "
            f"`position`, `next_hold` and `holds_for`, and the member may place a fresh hold.",
            [TestCase("stale_holds_expire", _fill('''
                queue = _queue(clock, members)
                queue.place("M001", ISBN)
                clock.advance(days=__DAYS__)
                assert _order(queue) == ["M001"]
                clock.advance(minutes=1)
                assert _order(queue) == []
                assert queue.position("M001", ISBN) is None
                assert queue.next_hold(ISBN) is None
                assert queue.holds_for("M001") == []
                queue.place("M001", ISBN)
                assert _order(queue) == ["M001"]
                ''', DAYS=str(days)), args="clock, members")], key="expiry"))
    else:
        crit.append(Criterion(
            "Given a hold placed months ago, when the queue is read, then it is still there (holds do not expire).",
            [TestCase("holds_do_not_expire", '''
                queue = _queue(clock, members)
                queue.place("M001", ISBN)
                clock.advance(days=120)
                assert _order(queue) == ["M001"]
                assert queue.next_hold(ISBN).priority is False
                ''', args="clock, members")], key="expiry"))
    return crit


def render(params: Dict[str, Any], files: Dict[str, str]) -> FeatureSpec:
    p = normalise_params(params)
    names = " and ".join(c.lower() for c in PRIORITY[p["priority"]])
    api = '''
# lendlib/holds.py
PRIORITY_MEMBERSHIPS: FrozenSet[MembershipType]
@dataclass(frozen=True)
class Hold:
    member_id: str
    isbn: str
    placed_at: datetime
    priority: bool = False
class HoldQueue:
    def __init__(self, clock: Clock, members: Optional[MemberRegistry] = None) -> None
    # place / cancel / queue / position / next_hold / pop_next / holds_for keep their signatures
'''
    extra = []
    if p["max_holds"]:
        extra.append(f"a member may hold at most {p['max_holds']} titles at a time")
    if p["expiry_days"]:
        extra.append(f"holds unfilled for more than {p['expiry_days']} days lapse")
    summary = (f"As the head librarian I want {names} members to go to the front of hold queues (first come, first "
               f"served within each group) so that course and staff needs are met first."
               + (" Also, " + " and ".join(extra) + "." if extra else ""))
    return FeatureSpec(
        title=f"Priority holds for {names} members",
        summary=summary,
        criteria=_criteria(p),
        api=api,
        reference=_reference(p, files),
        test_header=TEST_HEADER,
        notes=["Membership types come from the `MemberRegistry` given to the queue.",
               "All times come from the injectable clock."],
        tags=["holds", "queues"],
        knobs=dict(p),
        entrypoint="lendlib/holds.py",
    )
