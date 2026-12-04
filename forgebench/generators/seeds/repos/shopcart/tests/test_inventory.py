import pytest

from shopcart.errors import NotFoundError, OutOfStockError, ValidationError


def test_receive_and_stock_levels(inventory):
    assert inventory.on_hand("MUG-LOGO") == 20
    assert inventory.available("mug-logo") == 20
    assert inventory.receive("MUG-LOGO", 5) == 25
    assert inventory.on_hand("UNKNOWN-1") == 0


def test_reserve_holds_stock_without_removing_it(inventory, clock):
    reservation = inventory.reserve("R-1", {"MUG-LOGO": 3, "BOOK-PY": 1})
    assert reservation.items == {"BOOK-PY": 1, "MUG-LOGO": 3}
    assert reservation.created_at == clock.now()
    assert inventory.on_hand("MUG-LOGO") == 20
    assert inventory.reserved("MUG-LOGO") == 3
    assert inventory.available("MUG-LOGO") == 17


def test_reserve_is_all_or_nothing(inventory):
    with pytest.raises(OutOfStockError) as info:
        inventory.reserve("R-1", {"MUG-LOGO": 2, "HEADPHONES": 9, "BOOK-PY": 11})
    assert info.value.shortages == {"BOOK-PY": 1, "HEADPHONES": 4}
    assert inventory.available("MUG-LOGO") == 20
    assert inventory.reservations() == []


def test_reserving_exactly_the_available_stock_succeeds(inventory):
    inventory.reserve("R-1", {"HEADPHONES": 5})
    assert inventory.available("HEADPHONES") == 0


def test_reservation_ids_are_unique_and_quantities_positive(inventory):
    inventory.reserve("R-1", {"MUG-LOGO": 1})
    with pytest.raises(ValidationError):
        inventory.reserve("R-1", {"MUG-LOGO": 1})
    with pytest.raises(ValidationError):
        inventory.reserve("R-2", {"MUG-LOGO": 0})
    with pytest.raises(ValidationError):
        inventory.reserve("R-3", {})


def test_release_makes_stock_available_again(inventory):
    inventory.reserve("R-1", {"MUG-LOGO": 4})
    inventory.release("R-1")
    assert inventory.available("MUG-LOGO") == 20
    with pytest.raises(NotFoundError):
        inventory.release("R-1")


def test_commit_removes_stock_from_the_warehouse(inventory):
    inventory.reserve("R-1", {"MUG-LOGO": 4})
    inventory.commit("R-1")
    assert inventory.on_hand("MUG-LOGO") == 16
    assert inventory.reserved("MUG-LOGO") == 0
    assert inventory.available("MUG-LOGO") == 16


def test_restock_adds_returned_goods(inventory):
    inventory.restock({"BOOK-PY": 2, "MUG-LOGO": 1})
    assert inventory.on_hand("BOOK-PY") == 12
    assert inventory.on_hand("MUG-LOGO") == 21
