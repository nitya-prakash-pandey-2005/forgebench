"""Warehouse stock bookkeeping: reservations, reorder sizing and low-stock alerts.

``stock`` is a dict mapping SKU strings to integer quantities on hand.
Part of the ForgeBench seed library (MIT licence, ForgeBench contributors).
"""


def reserve_stock(stock, sku, quantity):
    """Reserve ``quantity`` units of ``sku`` and return the units left.

    ``quantity`` must be positive (ValueError); an unknown SKU raises KeyError;
    reserving more than is on hand raises ValueError and leaves ``stock``
    unchanged. Reserving exactly what is on hand leaves 0.
    """
    if quantity <= 0:
        raise ValueError("quantity must be positive")
    if sku not in stock:
        raise KeyError(sku)
    available = stock[sku]
    if quantity > available:
        raise ValueError(f"only {available} units of {sku} left")
    stock[sku] = available - quantity
    return stock[sku]


def reorder_quantity(on_hand, daily_usage, lead_time_days, safety_stock=0, pack_size=1):
    """How many units to order so stock covers the supplier lead time.

    The target level is ``daily_usage * lead_time_days + safety_stock``. When
    ``on_hand`` already reaches the target nothing is ordered (0); otherwise the
    shortfall is rounded *up* to a whole number of packs of ``pack_size`` units.
    ``pack_size`` below 1 raises ValueError.
    """
    if pack_size < 1:
        raise ValueError("pack size must be at least 1")
    target = daily_usage * lead_time_days + safety_stock
    if on_hand >= target:
        return 0
    shortfall = target - on_hand
    packs = -(-shortfall // pack_size)
    return packs * pack_size


def low_stock(stock, thresholds=None, default_threshold=5):
    """SKUs whose quantity is at or below their alert threshold.

    The threshold comes from ``thresholds`` (dict) and falls back to
    ``default_threshold``. Result: list of SKUs, emptiest first, ties by SKU name.
    """
    if thresholds is None:
        thresholds = {}
    flagged = []
    for sku, qty in stock.items():
        limit = thresholds.get(sku, default_threshold)
        if qty <= limit:
            flagged.append((qty, sku))
    flagged.sort()
    return [sku for _, sku in flagged]


def merge_shipments(stock, shipments):
    """Return a NEW stock dict with every ``(sku, quantity)`` shipment added.

    Unknown SKUs are created; the input ``stock`` is not modified. A negative
    shipment quantity raises ValueError.
    """
    merged = dict(stock)
    for sku, qty in shipments:
        if qty < 0:
            raise ValueError("shipment quantity cannot be negative")
        merged[sku] = merged.get(sku, 0) + qty
    return merged
