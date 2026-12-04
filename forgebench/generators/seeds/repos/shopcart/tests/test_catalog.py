from decimal import Decimal

import pytest

from shopcart.catalog import Catalog, Product, normalise_sku
from shopcart.errors import NotFoundError, ValidationError


def test_product_normalises_its_fields():
    product = Product(" mug-blue ", "  Blue Mug ", "12.5", " Kitchen ", 300)
    assert (product.sku, product.name, product.price, product.category) == (
        "MUG-BLUE", "Blue Mug", Decimal("12.50"), "kitchen")


def test_invalid_skus_are_rejected():
    for bad in ("", "-ABC", "A", "HAS SPACE", "X" * 40):
        with pytest.raises(ValidationError):
            normalise_sku(bad)


def test_invalid_product_fields_are_rejected():
    with pytest.raises(ValidationError):
        Product("SKU-1", "Thing", "-1", "misc")
    with pytest.raises(ValidationError):
        Product("SKU-1", "  ", "1", "misc")
    with pytest.raises(ValidationError):
        Product("SKU-1", "Thing", "1", " ")
    with pytest.raises(ValidationError):
        Product("SKU-1", "Thing", "1", "misc", -5)


def test_duplicate_sku_is_rejected(catalog):
    with pytest.raises(ValidationError):
        catalog.add(Product("mug-logo", "Another Mug", "1", "kitchen"))


def test_get_is_case_insensitive_and_unknown_sku_raises(catalog):
    assert catalog.get("mug-logo").name == "Logo Mug"
    with pytest.raises(NotFoundError):
        catalog.get("NOPE-1")
    assert "tshirt-red" in catalog
    assert "NOPE-1" not in catalog
    assert "bad sku!" not in catalog


def test_iteration_is_sorted_by_sku(catalog):
    skus = [product.sku for product in catalog]
    assert skus == sorted(skus)
    assert len(catalog) == 6


def test_by_category_lists_active_products_sorted_by_name():
    catalog = Catalog([
        Product("B-2", "Zebra Book", "5", "books"),
        Product("B-1", "Alpha Book", "5", "books"),
        Product("B-3", "Hidden Book", "5", "books", active=False),
        Product("M-1", "Mug", "5", "kitchen"),
    ])
    assert [product.sku for product in catalog.by_category(" BOOKS ")] == ["B-1", "B-2"]


def test_search_matches_name_or_sku_case_insensitively(catalog):
    assert [product.sku for product in catalog.search("mug")] == ["MUG-LOGO"]
    assert [product.sku for product in catalog.search("BOOK-")] == ["BOOK-PY"]
    assert catalog.search("   ") == []
    assert catalog.search("poster") == []


def test_set_price_returns_the_updated_product(catalog):
    updated = catalog.set_price("BOOK-PY", Decimal("35"))
    assert updated.price == Decimal("35.00")
    assert catalog.get("BOOK-PY").price == Decimal("35.00")


def test_deactivate_hides_product_from_listings(catalog):
    catalog.deactivate("HEADPHONES")
    assert "HEADPHONES" not in [product.sku for product in catalog.active()]
    assert "electronics" not in catalog.categories()
    assert catalog.get("HEADPHONES").active is False
