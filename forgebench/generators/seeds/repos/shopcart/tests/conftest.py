"""Shared fixtures: a small catalog, stocked warehouse, three customers and a pricing engine."""
from __future__ import annotations

from decimal import Decimal

import pytest

from shopcart.cart import Cart
from shopcart.catalog import Catalog, Product
from shopcart.clock import ManualClock, utc
from shopcart.customers import Customer, CustomerDirectory, Tier
from shopcart.inventory import Inventory
from shopcart.orders import OrderService
from shopcart.pricing import PricingEngine, TierDiscountRule
from shopcart.shipping import FlatRateShipping
from shopcart.tax import FlatTax

STOCK = {"TSHIRT-RED": 50, "MUG-LOGO": 20, "BOOK-PY": 10, "HEADPHONES": 5, "COFFEE-1KG": 30}


@pytest.fixture
def clock() -> ManualClock:
    return ManualClock(utc(2026, 3, 2, 9, 0))


@pytest.fixture
def catalog() -> Catalog:
    return Catalog([
        Product("TSHIRT-RED", "Red T-Shirt", Decimal("19.99"), "apparel", 200),
        Product("MUG-LOGO", "Logo Mug", Decimal("12.50"), "kitchen", 350),
        Product("BOOK-PY", "Python Patterns", Decimal("39.00"), "books", 800),
        Product("HEADPHONES", "Wireless Headphones", Decimal("89.00"), "electronics", 250),
        Product("COFFEE-1KG", "Coffee Beans 1kg", Decimal("24.00"), "grocery", 1000),
        Product("POSTER-OLD", "Retro Poster", Decimal("9.00"), "decor", 100, active=False),
    ])


@pytest.fixture
def customers() -> CustomerDirectory:
    return CustomerDirectory([
        Customer("alice", "Alice", "alice@example.com"),
        Customer("bob", "Bob", "bob@example.com", tier=Tier.SILVER, region="US-NY"),
        Customer("carol", "Carol", "carol@example.com", tier=Tier.GOLD, region="US-TX"),
    ])


@pytest.fixture
def inventory(clock: ManualClock) -> Inventory:
    stock = Inventory(clock)
    for sku, quantity in STOCK.items():
        stock.receive(sku, quantity)
    return stock


@pytest.fixture
def engine(clock: ManualClock) -> PricingEngine:
    return PricingEngine(FlatTax("8.25", exempt_categories=["grocery"]), FlatRateShipping("5.00"), clock,
                         rules=[TierDiscountRule()])


@pytest.fixture
def cart(catalog: Catalog) -> Cart:
    return Cart(catalog)


@pytest.fixture
def service(catalog, inventory, engine, clock, customers) -> OrderService:
    return OrderService(catalog, inventory, engine, clock, customers)
