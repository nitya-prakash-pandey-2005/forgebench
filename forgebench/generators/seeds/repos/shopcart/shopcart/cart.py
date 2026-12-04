"""Shopping carts and line items."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Dict, List, Optional

from .catalog import Catalog, normalise_sku
from .errors import NotFoundError, ValidationError
from .money import quantize, sum_money


@dataclass
class LineItem:
    """One product line. ``unit_price`` is captured when the product is added."""

    sku: str
    name: str
    unit_price: Decimal
    quantity: int
    category: str
    weight_grams: int = 0

    @property
    def line_total(self) -> Decimal:
        return quantize(self.unit_price * self.quantity)


def _check_quantity(quantity: int) -> int:
    if isinstance(quantity, bool) or not isinstance(quantity, int):
        raise ValidationError(f"quantity must be an integer, got {quantity!r}")
    if quantity <= 0:
        raise ValidationError(f"quantity must be positive, got {quantity}")
    return quantity


class Cart:
    """A customer's shopping cart (one line per SKU, in the order items were added)."""

    MAX_QUANTITY_PER_LINE = 99

    def __init__(self, catalog: Catalog, customer_id: Optional[str] = None) -> None:
        self.catalog = catalog
        self.customer_id = customer_id
        self._lines: Dict[str, LineItem] = {}

    def add(self, sku: str, quantity: int = 1) -> LineItem:
        """Add ``quantity`` units of ``sku``; adding an existing SKU merges the lines."""
        qty = _check_quantity(quantity)
        product = self.catalog.get(sku)
        if not product.active:
            raise ValidationError(f"{product.sku} is no longer for sale")
        line = self._lines.get(product.sku)
        new_quantity = qty + (line.quantity if line else 0)
        if new_quantity > self.MAX_QUANTITY_PER_LINE:
            raise ValidationError(f"at most {self.MAX_QUANTITY_PER_LINE} units of {product.sku} per order")
        if line is None:
            line = LineItem(product.sku, product.name, product.price, new_quantity,
                            product.category, product.weight_grams)
            self._lines[product.sku] = line
        else:
            line.quantity = new_quantity
        return line

    def remove(self, sku: str) -> LineItem:
        key = normalise_sku(sku)
        try:
            return self._lines.pop(key)
        except KeyError:
            raise NotFoundError(f"{key} is not in the cart") from None

    def set_quantity(self, sku: str, quantity: int) -> Optional[LineItem]:
        """Change a line's quantity; ``0`` removes the line (returns ``None`` then)."""
        key = normalise_sku(sku)
        if key not in self._lines:
            raise NotFoundError(f"{key} is not in the cart")
        if quantity == 0 and not isinstance(quantity, bool):
            del self._lines[key]
            return None
        qty = _check_quantity(quantity)
        if qty > self.MAX_QUANTITY_PER_LINE:
            raise ValidationError(f"at most {self.MAX_QUANTITY_PER_LINE} units of {key} per order")
        self._lines[key].quantity = qty
        return self._lines[key]

    @property
    def lines(self) -> List[LineItem]:
        return list(self._lines.values())

    def quantity_of(self, sku: str) -> int:
        line = self._lines.get(normalise_sku(sku))
        return line.quantity if line else 0

    def subtotal(self) -> Decimal:
        return sum_money(line.line_total for line in self._lines.values())

    def item_count(self) -> int:
        return sum(line.quantity for line in self._lines.values())

    def weight_grams(self) -> int:
        return sum(line.weight_grams * line.quantity for line in self._lines.values())

    def is_empty(self) -> bool:
        return not self._lines

    def clear(self) -> None:
        self._lines.clear()

    def __len__(self) -> int:
        return len(self._lines)
