from decimal import Decimal

import pytest

from shopcart.cart import Cart
from shopcart.clock import utc
from shopcart.customers import Tier
from shopcart.errors import (
    InvalidTransitionError,
    NotFoundError,
    OutOfStockError,
    PaymentError,
    ValidationError,
)
from shopcart.orders import OrderStatus


def make_cart(catalog, customer_id=None, items=()):
    cart = Cart(catalog, customer_id)
    for sku, quantity in items:
        cart.add(sku, quantity)
    return cart


def test_place_order_creates_a_pending_order(service, catalog, inventory, clock):
    cart = make_cart(catalog, "alice", [("MUG-LOGO", 2), ("BOOK-PY", 1)])
    order = service.place_order(cart)
    assert order.id == "ORD-00001"
    assert order.status is OrderStatus.PENDING
    assert order.created_at == clock.now()
    assert order.quantities() == {"MUG-LOGO": 2, "BOOK-PY": 1}
    assert inventory.reserved("MUG-LOGO") == 2
    assert inventory.on_hand("MUG-LOGO") == 20
    assert cart.is_empty()


def test_order_total_comes_from_the_quote(service, catalog):
    order = service.place_order(make_cart(catalog, "alice", [("MUG-LOGO", 2), ("BOOK-PY", 1)]))
    assert order.quote.tax == Decimal("5.28")
    assert order.total == Decimal("74.28")


def test_empty_cart_cannot_be_ordered(service, catalog):
    with pytest.raises(ValidationError):
        service.place_order(Cart(catalog))


def test_out_of_stock_order_keeps_the_cart_and_the_next_id(service, catalog):
    cart = make_cart(catalog, None, [("HEADPHONES", 6)])
    with pytest.raises(OutOfStockError):
        service.place_order(cart)
    assert cart.quantity_of("HEADPHONES") == 6
    assert service.place_order(make_cart(catalog, None, [("MUG-LOGO", 1)])).id == "ORD-00001"


def test_order_ids_are_sequential(service, catalog):
    ids = [service.place_order(make_cart(catalog, None, [("MUG-LOGO", 1)])).id for _ in range(3)]
    assert ids == ["ORD-00001", "ORD-00002", "ORD-00003"]


def test_pay_commits_stock_and_marks_the_order_paid(service, catalog, inventory):
    order = service.place_order(make_cart(catalog, "alice", [("MUG-LOGO", 2)]))
    service.pay(order.id, order.total)
    assert order.status is OrderStatus.PAID
    assert order.paid_amount == order.total
    assert inventory.on_hand("MUG-LOGO") == 18
    assert inventory.reserved("MUG-LOGO") == 0


def test_payment_must_match_the_total(service, catalog):
    order = service.place_order(make_cart(catalog, None, [("MUG-LOGO", 1)]))
    with pytest.raises(PaymentError):
        service.pay(order.id, order.total - Decimal("0.01"))
    with pytest.raises(PaymentError):
        service.pay(order.id, order.total + Decimal("0.01"))
    assert order.status is OrderStatus.PENDING


def test_pay_records_customer_spend_and_upgrades_the_tier(service, catalog, customers):
    order = service.place_order(make_cart(catalog, "alice", [("HEADPHONES", 4), ("BOOK-PY", 5)]))
    service.pay(order.id, order.total)
    alice = customers.get("alice")
    assert alice.lifetime_spend == Decimal("551.00")
    assert alice.tier is Tier.SILVER


def test_ship_requires_payment_and_a_tracking_number(service, catalog):
    order = service.place_order(make_cart(catalog, None, [("MUG-LOGO", 1)]))
    with pytest.raises(InvalidTransitionError):
        service.ship(order.id, "TRK-1")
    service.pay(order.id, order.total)
    with pytest.raises(ValidationError):
        service.ship(order.id, "   ")
    service.ship(order.id, " TRK-1 ")
    assert order.status is OrderStatus.SHIPPED
    assert order.tracking_number == "TRK-1"


def test_full_lifecycle_history_uses_the_clock(service, catalog, clock):
    order = service.place_order(make_cart(catalog, None, [("MUG-LOGO", 1)]))
    clock.advance(minutes=5)
    service.pay(order.id, order.total)
    clock.advance(days=1)
    service.ship(order.id, "TRK-9")
    clock.advance(days=2)
    service.deliver(order.id)
    assert [change.status for change in order.history] == [
        OrderStatus.PENDING, OrderStatus.PAID, OrderStatus.SHIPPED, OrderStatus.DELIVERED]
    assert order.history[0].at == utc(2026, 3, 2, 9, 0)
    assert order.history[-1].at == utc(2026, 3, 5, 9, 5)


def test_cancel_pending_order_releases_the_reservation(service, catalog, inventory):
    order = service.place_order(make_cart(catalog, None, [("BOOK-PY", 2)]))
    service.cancel(order.id, "changed my mind")
    assert order.status is OrderStatus.CANCELLED
    assert inventory.available("BOOK-PY") == 10
    assert order.history[-1].note == "changed my mind"
    assert order.refunded_amount == Decimal("0.00")


def test_cancel_paid_order_refunds_and_restocks(service, catalog, inventory):
    order = service.place_order(make_cart(catalog, None, [("BOOK-PY", 2)]))
    service.pay(order.id, order.total)
    assert inventory.on_hand("BOOK-PY") == 8
    service.cancel(order.id)
    assert order.status is OrderStatus.CANCELLED
    assert order.refunded_amount == order.total
    assert inventory.on_hand("BOOK-PY") == 10


def test_shipped_orders_cannot_be_cancelled_but_can_be_refunded(service, catalog, inventory):
    order = service.place_order(make_cart(catalog, None, [("MUG-LOGO", 3)]))
    service.pay(order.id, order.total)
    service.ship(order.id, "TRK-2")
    with pytest.raises(InvalidTransitionError):
        service.cancel(order.id)
    service.refund(order.id, "damaged")
    assert order.status is OrderStatus.REFUNDED
    assert order.refunded_amount == order.paid_amount
    assert inventory.on_hand("MUG-LOGO") == 20


def test_terminal_states_allow_no_further_transitions(service, catalog):
    order = service.place_order(make_cart(catalog, None, [("MUG-LOGO", 1)]))
    service.cancel(order.id)
    with pytest.raises(InvalidTransitionError):
        service.pay(order.id, order.total)
    with pytest.raises(InvalidTransitionError):
        service.refund(order.id)


def test_orders_for_a_customer(service, catalog):
    first = service.place_order(make_cart(catalog, "alice", [("MUG-LOGO", 1)]))
    service.place_order(make_cart(catalog, "bob", [("MUG-LOGO", 1)]))
    third = service.place_order(make_cart(catalog, "alice", [("BOOK-PY", 1)]))
    assert [order.id for order in service.orders_for("alice")] == [first.id, third.id]
    with pytest.raises(NotFoundError):
        service.get("ORD-99999")


def test_unknown_customer_on_the_cart_is_rejected(service, catalog):
    with pytest.raises(NotFoundError):
        service.place_order(make_cart(catalog, "mallory", [("MUG-LOGO", 1)]))


def test_gold_customer_order_is_discounted(service, catalog):
    order = service.place_order(make_cart(catalog, "carol", [("HEADPHONES", 1), ("MUG-LOGO", 2)]))
    assert order.quote.adjustment("tier:gold").amount == Decimal("5.70")
    assert order.total == Decimal("122.23")
