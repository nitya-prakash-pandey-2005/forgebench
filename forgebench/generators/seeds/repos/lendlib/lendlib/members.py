"""Members and membership policies (how many items, for how long)."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Dict, Iterator, List

from .errors import NotFoundError, ValidationError


class MembershipType(str, Enum):
    STANDARD = "standard"
    STUDENT = "student"
    SENIOR = "senior"
    STAFF = "staff"


@dataclass(frozen=True)
class MembershipPolicy:
    max_loans: int
    loan_days: int


POLICIES: Dict[MembershipType, MembershipPolicy] = {
    MembershipType.STANDARD: MembershipPolicy(max_loans=5, loan_days=21),
    MembershipType.STUDENT: MembershipPolicy(max_loans=8, loan_days=28),
    MembershipType.SENIOR: MembershipPolicy(max_loans=5, loan_days=28),
    MembershipType.STAFF: MembershipPolicy(max_loans=10, loan_days=42),
}


@dataclass
class Member:
    id: str
    name: str
    membership: MembershipType = MembershipType.STANDARD
    active: bool = True

    def __post_init__(self) -> None:
        self.id = str(self.id).strip().upper()
        if not self.id:
            raise ValidationError("member id is required")
        self.name = str(self.name).strip()
        if not self.name:
            raise ValidationError("member name is required")
        self.membership = MembershipType(self.membership)

    @property
    def policy(self) -> MembershipPolicy:
        return POLICIES[self.membership]


class MemberRegistry:
    def __init__(self) -> None:
        self._members: Dict[str, Member] = {}

    def add(self, member: Member) -> Member:
        if member.id in self._members:
            raise ValidationError(f"duplicate member id: {member.id}")
        self._members[member.id] = member
        return member

    def get(self, member_id: str) -> Member:
        key = str(member_id).strip().upper()
        try:
            return self._members[key]
        except KeyError:
            raise NotFoundError(f"unknown member: {key}") from None

    def deactivate(self, member_id: str) -> Member:
        member = self.get(member_id)
        member.active = False
        return member

    def active_members(self) -> List[Member]:
        return [member for member in self if member.active]

    def __len__(self) -> int:
        return len(self._members)

    def __iter__(self) -> Iterator[Member]:
        return iter(sorted(self._members.values(), key=lambda member: member.id))
