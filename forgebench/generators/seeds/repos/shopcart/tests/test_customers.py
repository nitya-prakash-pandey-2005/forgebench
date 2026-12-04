from decimal import Decimal

import pytest

from shopcart.customers import Customer, Tier, tier_for_spend
from shopcart.errors import NotFoundError, ValidationError


def test_customer_normalises_email_and_region():
    customer = Customer("c-1", " Dana ", " Dana@Example.COM ", region="us-ny")
    assert (customer.name, customer.email, customer.region, customer.tier) == (
        "Dana", "dana@example.com", "US-NY", Tier.STANDARD)


def test_invalid_customer_fields_are_rejected():
    with pytest.raises(ValidationError):
        Customer("c-1", "Dana", "not-an-email")
    with pytest.raises(ValidationError):
        Customer("c-1", "Dana", "d@example.com", region="California")
    with pytest.raises(ValidationError):
        Customer(" ", "Dana", "d@example.com")


def test_tier_for_spend_thresholds():
    assert tier_for_spend("0") is Tier.STANDARD
    assert tier_for_spend("499.99") is Tier.STANDARD
    assert tier_for_spend("1999.99") is Tier.SILVER
    assert tier_for_spend("2500.00") is Tier.GOLD


def test_tier_thresholds_are_inclusive():
    assert tier_for_spend("500.00") is Tier.SILVER
    assert tier_for_spend("2000.00") is Tier.GOLD


def test_directory_rejects_duplicate_ids_and_emails(customers):
    with pytest.raises(ValidationError):
        customers.add(Customer("alice", "Other", "other@example.com"))
    with pytest.raises(ValidationError):
        customers.add(Customer("zed", "Zed", "ALICE@example.com"))
    with pytest.raises(NotFoundError):
        customers.get("nobody")


def test_find_by_email_is_case_insensitive(customers):
    assert customers.find_by_email(" Bob@Example.com ").id == "bob"
    assert customers.find_by_email("nobody@example.com") is None


def test_record_spend_upgrades_tier(customers):
    customer = customers.record_spend("alice", "450.00")
    assert customer.tier is Tier.STANDARD
    customer = customers.record_spend("alice", "60.00")
    assert customer.tier is Tier.SILVER
    assert customer.lifetime_spend == Decimal("510.00")


def test_tiers_never_downgrade_and_spend_must_not_be_negative(customers):
    carol = customers.record_spend("carol", "1.00")
    assert carol.tier is Tier.GOLD
    with pytest.raises(ValidationError):
        customers.record_spend("carol", "-5")
