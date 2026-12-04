"""Product catalog: SKUs, prices, categories and shipping weights."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Dict, Iterable, Iterator, List

from .errors import NotFoundError, ValidationError
from .money import quantize

SKU_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9-]{1,31}$")


def normalise_sku(sku: str) -> str:
    """Upper-case and validate a SKU (``"mug-logo " -> "MUG-LOGO"``)."""
    value = str(sku).strip().upper()
    if not SKU_PATTERN.match(value):
        raise ValidationError(f"invalid SKU: {sku!r}")
    return value


@dataclass(frozen=True)
class Product:
    """A sellable item. Prices are rounded to cents, categories are lower-case."""

    sku: str
    name: str
    price: Decimal
    category: str
    weight_grams: int = 0
    active: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "sku", normalise_sku(self.sku))
        name = str(self.name).strip()
        if not name:
            raise ValidationError("product name is required")
        object.__setattr__(self, "name", name)
        price = quantize(self.price)
        if price < 0:
            raise ValidationError(f"price must not be negative: {price}")
        object.__setattr__(self, "price", price)
        category = str(self.category).strip().lower()
        if not category:
            raise ValidationError("product category is required")
        object.__setattr__(self, "category", category)
        if self.weight_grams < 0:
            raise ValidationError("weight must not be negative")


class Catalog:
    """All products, indexed by SKU."""

    def __init__(self, products: Iterable[Product] = ()) -> None:
        self._products: Dict[str, Product] = {}
        for product in products:
            self.add(product)

    def add(self, product: Product) -> None:
        if product.sku in self._products:
            raise ValidationError(f"duplicate SKU: {product.sku}")
        self._products[product.sku] = product

    def get(self, sku: str) -> Product:
        key = normalise_sku(sku)
        try:
            return self._products[key]
        except KeyError:
            raise NotFoundError(f"unknown SKU: {key}") from None

    def __contains__(self, sku: object) -> bool:
        try:
            return normalise_sku(str(sku)) in self._products
        except ValidationError:
            return False

    def __len__(self) -> int:
        return len(self._products)

    def __iter__(self) -> Iterator[Product]:
        return iter(sorted(self._products.values(), key=lambda product: product.sku))

    def active(self) -> List[Product]:
        """Products that are currently for sale, sorted by SKU."""
        return [product for product in self if product.active]

    def by_category(self, category: str) -> List[Product]:
        """Active products in ``category``, sorted by name."""
        wanted = category.strip().lower()
        matches = [product for product in self.active() if product.category == wanted]
        return sorted(matches, key=lambda product: (product.name.lower(), product.sku))

    def categories(self) -> List[str]:
        return sorted({product.category for product in self.active()})

    def search(self, text: str) -> List[Product]:
        """Active products whose name or SKU contains ``text`` (case-insensitive)."""
        needle = text.strip().lower()
        if not needle:
            return []
        return [product for product in self.active()
                if needle in product.name.lower() or needle in product.sku.lower()]

    def set_price(self, sku: str, price: Decimal) -> Product:
        """Change a price. Carts keep the price captured when the item was added."""
        updated = replace(self.get(sku), price=price)
        self._products[updated.sku] = updated
        return updated

    def deactivate(self, sku: str) -> Product:
        """Stop selling a product (it stays in the catalog for order history)."""
        updated = replace(self.get(sku), active=False)
        self._products[updated.sku] = updated
        return updated
