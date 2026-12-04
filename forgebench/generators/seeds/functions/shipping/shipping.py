"""Parcel pricing rules for a web shop's checkout. Money is integer cents.

Part of the ForgeBench seed library (MIT licence, ForgeBench contributors).
"""
import math

# zone -> (price of the first kg, price of each additional started kg)
RATES = {
    "domestic": (500, 120),
    "regional": (900, 200),
    "international": (2000, 450),
}


def shipping_cost(weight_kg, zone):
    """Price in cents of a parcel weighing ``weight_kg`` sent to ``zone``.

    The first kilogram costs the zone's base price; every additional *started*
    kilogram costs the zone's per-kg price (1.2 kg -> one extra kg). A weight
    that is not positive or an unknown zone raises ValueError.
    """
    if weight_kg <= 0:
        raise ValueError("weight must be positive")
    if zone not in RATES:
        raise ValueError(f"unknown zone {zone!r}")
    base, per_kg = RATES[zone]
    extra_kg = max(0, math.ceil(weight_kg) - 1)
    return base + extra_kg * per_kg


def billable_weight(actual_kg, length_cm, width_cm, height_cm, divisor=5000):
    """The weight carriers charge for: the larger of actual and volumetric weight.

    Volumetric weight is ``length * width * height / divisor`` rounded UP to the
    next 0.5 kg. Any non-positive dimension raises ValueError.
    """
    if min(length_cm, width_cm, height_cm) <= 0:
        raise ValueError("dimensions must be positive")
    volumetric = length_cm * width_cm * height_cm / divisor
    volumetric = math.ceil(volumetric * 2) / 2
    return max(actual_kg, volumetric)


def qualifies_for_free_shipping(subtotal_cents, zone, member=False):
    """Free-shipping rules.

    * domestic: free from 5000 cents, or always for members;
    * regional: free from 10000 cents for members only;
    * international: never free.
    An unknown zone raises ValueError.
    """
    if zone == "domestic":
        return member or subtotal_cents >= 5000
    if zone == "regional":
        return member and subtotal_cents >= 10000
    if zone == "international":
        return False
    raise ValueError(f"unknown zone {zone!r}")
