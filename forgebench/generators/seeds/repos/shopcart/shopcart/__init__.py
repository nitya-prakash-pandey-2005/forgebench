"""ShopCart - a small, dependency-free order-management backend.

* :mod:`shopcart.catalog`   products, SKUs and categories
* :mod:`shopcart.customers` customers and loyalty tiers
* :mod:`shopcart.cart`      shopping carts and line items
* :mod:`shopcart.pricing`   pricing pipeline: subtotal -> discounts -> tax -> shipping -> total
* :mod:`shopcart.tax`, :mod:`shopcart.shipping`  pluggable tax and shipping policies
* :mod:`shopcart.inventory` stock levels and reservations
* :mod:`shopcart.orders`    order lifecycle (pending -> paid -> shipped -> delivered, cancel, refund)

Money is always :class:`decimal.Decimal` rounded half-up to cents (:mod:`shopcart.money`);
time always comes from an injectable :class:`shopcart.clock.Clock`.
"""
from .cart import Cart, LineItem
from .catalog import Catalog, Product
from .clock import Clock, ManualClock, utc
from .customers import Customer, CustomerDirectory, Tier
from .errors import (
    InvalidTransitionError,
    NotFoundError,
    OutOfStockError,
    PaymentError,
    ShopCartError,
    ValidationError,
)
from .inventory import Inventory, Reservation
from .orders import Order, OrderService, OrderStatus
from .pricing import Adjustment, PricingContext, PricingEngine, Quote, TierDiscountRule
from .shipping import FlatRateShipping, WeightBasedShipping
from .tax import FlatTax, NoTax

__version__ = "1.4.0"

__all__ = [
    "Adjustment", "Cart", "Catalog", "Clock", "Customer", "CustomerDirectory", "FlatRateShipping",
    "FlatTax", "InvalidTransitionError", "Inventory", "LineItem", "ManualClock", "NoTax", "NotFoundError",
    "Order", "OrderService", "OrderStatus", "OutOfStockError", "PaymentError", "PricingContext",
    "PricingEngine", "Product", "Quote", "Reservation", "ShopCartError", "Tier", "TierDiscountRule",
    "ValidationError", "WeightBasedShipping", "utc",
]
