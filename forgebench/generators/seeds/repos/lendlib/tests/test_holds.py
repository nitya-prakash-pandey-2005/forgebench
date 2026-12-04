import pytest

from lendlib.errors import HoldError


def test_holds_are_first_come_first_served(holds, clock):
    holds.place("M001", "9780000000011")
    clock.advance(hours=1)
    holds.place("m002", "978-0-00-000001-1")
    assert [hold.member_id for hold in holds.queue("9780000000011")] == ["M001", "M002"]
    assert holds.next_hold("9780000000011").member_id == "M001"


def test_a_hold_records_when_it_was_placed(holds, clock):
    hold = holds.place("M003", "9780000000042")
    assert hold.placed_at == clock.now()
    assert hold.isbn == "9780000000042"


def test_duplicate_hold_is_rejected(holds):
    holds.place("M001", "9780000000011")
    with pytest.raises(HoldError):
        holds.place("M001", "9780000000011")


def test_cancel_and_position(holds):
    for member in ("M001", "M002", "M003"):
        holds.place(member, "9780000000028")
    holds.cancel("M002", "9780000000028")
    assert holds.position("M003", "9780000000028") == 2
    assert holds.position("M002", "9780000000028") is None
    with pytest.raises(HoldError):
        holds.cancel("M002", "9780000000028")


def test_pop_next_and_has_holds(holds):
    holds.place("M001", "9780000000035")
    assert holds.has_holds("9780000000035")
    assert holds.pop_next("9780000000035").member_id == "M001"
    assert not holds.has_holds("9780000000035")
    assert holds.pop_next("9780000000035") is None


def test_holds_for_a_member_are_sorted_by_time(holds, clock):
    holds.place("M004", "9780000000042")
    clock.advance(minutes=30)
    holds.place("M004", "9780000000011")
    assert [hold.isbn for hold in holds.holds_for("m004")] == ["9780000000042", "9780000000011"]
    assert holds.holds_for("M001") == []
