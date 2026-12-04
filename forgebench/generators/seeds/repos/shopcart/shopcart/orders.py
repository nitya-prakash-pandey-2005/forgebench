"""Order lifecycle.

::

    pending --pay--> paid --ship--> shipped --deliver--> delivered
       |              |                |                    |
       +--cancel--> cancelled <-cancel-+  (paid only)       |
                                       +--refund--> refunded <+

Placing an order prices the cart, reserves stock and empties the cart. Paying
commits the reservation; cancelling a pending order releases it; cancelling a
paid order (not yet shipped) refunds the payment and restocks the goods.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Dict, FrozenSet, List, Optional, Tuple

from .cart import Cart
from .catalog import Catalog
from .clock import Clock
from .customers import CustomerDirectory
from .errors import InvalidTransitionError, NotFoundError, PaymentError, ValidationError
from .ids import SequentialIds
from .inventory import Inventory
from .money import ZERO, Number, quantize
from .pricing import PricingEngine, Quote


class OrderStatus(str, Enum):
    PENDING = "pending"
    PAID = "paid"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"


#: The order state machine: status -> statuses it may move to.
TRANSITIONS: Dict[OrderStatus, FrozenSet[OrderStatus]] = {
    OrderStatus.PENDING: frozenset({OrderStatus.PAID, OrderStatus.CANCELLED}),
    OrderStatus.PAID: frozenset({OrderStatus.SHIPPED, OrderStatus.CANCELLED}),
    OrderStatus.SHIPPED: frozenset({OrderStatus.DELIVERED, OrderStatus.REFUNDED}),
    OrderStatus.DELIVERED: frozenset({OrderStatus.REFUNDED}),
    OrderStatus.CANCELLED: frozenset(),
    OrderStatus.REFUNDED: frozenset(),
}


@dataclass(frozen=True)
class OrderLine:
    sku: str
    name: str
    unit_price: Decimal
    quantity: int
    category: str

    @property
    def line_total(self) -> Decimal:
        return quantize(self.unit_price * self.quantity)


@dataclass(frozen=True)
class StatusChange:
    at: datetime
    status: "OrderStatus"
    note: str = ""


@dataclass
class Order:
    id: str
    customer_id: Optional[str]
    lines: Tuple[OrderLine, ...]
    quote: Quote
    created_at: datetime
    status: OrderStatus = OrderStatus.PENDING
    reservation_id: Optional[str] = None
    paid_amount: Decimal = ZERO
    refunded_amount: Decimal = ZERO
    tracking_number: Optional[str] = None
    history: List[StatusChange] = field(default_factory=list)

    @property
    def total(self) -> Decimal:
        return self.quote.total

    def can_move_to(self, status: OrderStatus) -> bool:
        return status in TRANSITIONS[self.status]

    def quantities(self) -> Dict[str, int]:
        return {line.sku: line.quantity for line in self.lines}


class OrderService:
    """Places orders and drives them through their lifecycle."""

    def __init__(self, catalog: Catalog, inventory: Inventory, pricing: PricingEngine, clock: Clock,
                 customers: Optional[CustomerDirectory] = None,
                 ids: Optional[SequentialIds] = None) -> None:
        self.catalog = catalog
        self.inventory = inventory
        self.pricing = pricing
        self.clock = clock
        self.customers = customers
        self.ids = ids or SequentialIds("ORD")
        self._orders: Dict[str, Order] = {}

    # ------------------------------------------------------------------ placing
    def place_order(self, cart: Cart) -> Order:
        """Price the cart, reserve its stock and create a pending order; empties the cart."""
        if cart.is_empty():
            raise ValidationError("cannot place an order for an empty cart")
        customer = None
        if self.customers is not None and cart.customer_id:
            customer = self.customers.get(cart.customer_id)
        quote = self.pricing.quote(cart, customer)
        order_id = self.ids.peek()
        reservation = self.inventory.reserve(order_id, {line.sku: line.quantity for line in cart.lines})
        self.ids.next()
        lines = tuple(OrderLine(line.sku, line.name, line.unit_price, line.quantity, line.category)
                      for line in cart.lines)
        order = Order(id=order_id, customer_id=cart.customer_id, lines=lines, quote=quote,
                      created_at=self.clock.now(), reservation_id=reservation.id)
        order.history.append(StatusChange(order.created_at, OrderStatus.PENDING, "order placed"))
        self._orders[order_id] = order
        cart.clear()
        return order

    def get(self, order_id: str) -> Order:
        try:
            return self._orders[order_id]
        except KeyError:
            raise NotFoundError(f"unknown order: {order_id}") from None

    def orders_for(self, customer_id: str) -> List[Order]:
        return [order for key, order in sorted(self._orders.items()) if order.customer_id == customer_id]

    # ---------------------------------------------------------------- lifecycle
    def pay(self, order_id: str, amount: Number) -> Order:
        """Take payment for the exact order total and commit the stock."""
        order = self.get(order_id)
        self._require(order, OrderStatus.PAID)
        paid = quantize(amount)
        if paid != order.total:
            raise PaymentError(f"payment of {paid} does not match the order total {order.total}")
        if order.reservation_id is not None:
            self.inventory.commit(order.reservation_id)
        order.paid_amount = paid
        if self.customers is not None and order.customer_id:
            self.customers.record_spend(order.customer_id, order.quote.discounted_subtotal)
        self._move(order, OrderStatus.PAID, f"paid {paid}")
        return order

    def ship(self, order_id: str, tracking_number: str) -> Order:
        order = self.get(order_id)
        self._require(order, OrderStatus.SHIPPED)
        tracking = tracking_number.strip()
        if not tracking:
            raise ValidationError("a tracking number is required to ship")
        order.tracking_number = tracking
        self._move(order, OrderStatus.SHIPPED, f"shipped ({tracking})")
        return order

    def deliver(self, order_id: str) -> Order:
        order = self.get(order_id)
        self._require(order, OrderStatus.DELIVERED)
        self._move(order, OrderStatus.DELIVERED, "delivered")
        return order

    def cancel(self, order_id: str, reason: str = "") -> Order:
        """Cancel a pending order (release stock) or a paid one (refund + restock)."""
        order = self.get(order_id)
        self._require(order, OrderStatus.CANCELLED)
        if order.status is OrderStatus.PENDING:
            if order.reservation_id is not None:
                self.inventory.release(order.reservation_id)
        else:
            self.inventory.restock(order.quantities())
            order.refunded_amount = order.paid_amount
        self._move(order, OrderStatus.CANCELLED, reason or "cancelled")
        return order

    def refund(self, order_id: str, reason: str = "") -> Order:
        """Refund a shipped or delivered order in full; the returned goods are restocked."""
        order = self.get(order_id)
        self._require(order, OrderStatus.REFUNDED)
        self.inventory.restock(order.quantities())
        order.refunded_amount = order.paid_amount
        self._move(order, OrderStatus.REFUNDED, reason or "refunded")
        return order

    # ------------------------------------------------------------------ helpers
    def _require(self, order: Order, target: OrderStatus) -> None:
        if not order.can_move_to(target):
            raise InvalidTransitionError(
                f"order {order.id} cannot go from {order.status.value} to {target.value}")

    def _move(self, order: Order, status: OrderStatus, note: str) -> None:
        order.status = status
        order.history.append(StatusChange(self.clock.now(), status, note))
