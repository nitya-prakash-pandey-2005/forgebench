import pytest

from lendlib.errors import NotFoundError, ValidationError
from lendlib.members import POLICIES, Member, MembershipPolicy, MembershipType


def test_member_normalises_id_and_validates_name():
    member = Member(" m010 ", " Zoe ", "student")
    assert (member.id, member.name, member.membership) == ("M010", "Zoe", MembershipType.STUDENT)
    with pytest.raises(ValidationError):
        Member("M011", "  ")
    with pytest.raises(ValidationError):
        Member(" ", "Zed")


def test_membership_policies():
    assert POLICIES[MembershipType.STANDARD] == MembershipPolicy(max_loans=5, loan_days=21)
    assert Member("M020", "Kim", "staff").policy.loan_days == 42


def test_registry_add_get_and_duplicates(members):
    assert members.get("m002").name == "Ben Osei"
    with pytest.raises(ValidationError):
        members.add(Member("M001", "Again"))
    with pytest.raises(NotFoundError):
        members.get("M999")


def test_deactivate_removes_member_from_active_list(members):
    members.deactivate("M003")
    assert [member.id for member in members.active_members()] == ["M001", "M002", "M004"]
    assert len(members) == 4


def test_registry_iterates_in_id_order(members):
    members.add(Member("M000", "First"))
    assert [member.id for member in members] == ["M000", "M001", "M002", "M003", "M004"]
