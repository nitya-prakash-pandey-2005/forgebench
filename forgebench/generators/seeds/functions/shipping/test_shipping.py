import pytest

from shipping import billable_weight, qualifies_for_free_shipping, shipping_cost


def test_cost_first_kg_is_base_price():
    assert shipping_cost(0.3, "domestic") == 500
    assert shipping_cost(1, "domestic") == 500


def test_cost_started_kilograms():
    assert shipping_cost(1.2, "domestic") == 620
    assert shipping_cost(2, "domestic") == 620
    assert shipping_cost(2.01, "domestic") == 740


def test_cost_per_zone():
    assert shipping_cost(3, "regional") == 1300
    assert shipping_cost(3, "international") == 2900


def test_cost_rejects_bad_weight():
    with pytest.raises(ValueError):
        shipping_cost(0, "domestic")
    with pytest.raises(ValueError):
        shipping_cost(-1, "domestic")


def test_cost_rejects_unknown_zone():
    with pytest.raises(ValueError):
        shipping_cost(1, "moon")


def test_billable_actual_weight_wins():
    assert billable_weight(5, 10, 10, 10) == 5


def test_billable_volumetric_wins():
    # 50 * 40 * 30 / 5000 = 12 kg
    assert billable_weight(3, 50, 40, 30) == 12


def test_billable_volumetric_rounds_up_to_half_kg():
    # 30 * 30 * 30 / 5000 = 5.4 -> 5.5
    assert billable_weight(1, 30, 30, 30) == 5.5
    # 10 * 10 * 26 / 5000 = 0.52 -> 1.0
    assert billable_weight(0.2, 10, 10, 26) == 1.0
    # exact half stays
    assert billable_weight(0.2, 25, 10, 10) == 0.5
    # a 1 cm dimension is valid: 1 * 10 * 10 / 5000 = 0.02 -> 0.5
    assert billable_weight(0.1, 1, 10, 10) == 0.5


def test_billable_custom_divisor():
    assert billable_weight(1, 50, 40, 30, divisor=6000) == 10


def test_billable_rejects_bad_dimensions():
    with pytest.raises(ValueError):
        billable_weight(1, 0, 10, 10)
    with pytest.raises(ValueError):
        billable_weight(1, 10, -5, 10)
    with pytest.raises(ValueError):
        billable_weight(1, 10, 10, 0)


def test_free_domestic_threshold():
    assert qualifies_for_free_shipping(5000, "domestic") is True
    assert qualifies_for_free_shipping(4999, "domestic") is False


def test_free_domestic_members():
    assert qualifies_for_free_shipping(100, "domestic", member=True) is True


def test_free_regional_members_only():
    assert qualifies_for_free_shipping(10000, "regional", member=True) is True
    assert qualifies_for_free_shipping(9999, "regional", member=True) is False
    assert qualifies_for_free_shipping(50000, "regional") is False


def test_free_never_international():
    assert qualifies_for_free_shipping(10 ** 6, "international", member=True) is False


def test_free_rejects_unknown_zone():
    with pytest.raises(ValueError):
        qualifies_for_free_shipping(100, "mars")
