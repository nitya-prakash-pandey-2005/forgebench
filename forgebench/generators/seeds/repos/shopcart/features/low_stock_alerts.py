"""Feature pack: low-stock alerts for the ShopCart inventory.

The warehouse team wants an alert when a SKU drops to a re-order threshold.
Knobs: the threshold, whether it watches *available* stock (reservations count)
or *on-hand* stock (only committed sales count), and per-SKU overrides.

Original code, MIT licence, ForgeBench contributors.
"""
from __future__ import annotations

import random
import textwrap
from typing import Any, Dict, List

from forgebench.generators.repo_feature import (
    Criterion,
    FeatureSpec,
    FeatureTemplateError,
    TestCase,
    insert_after,
    replace_once,
)

NAME = "low_stock_alerts"
TITLE = "Low-stock alerts"
REPO = "shopcart"
DOMAIN = "e-commerce"

PARAM_SPACE: Dict[str, List[Any]] = {
    "threshold": [2, 3, 5],
    "measure": ["available", "on_hand"],
    "overrides": [False, True],
}


def sample_params(rng: random.Random) -> Dict[str, Any]:
    return {knob: rng.choice(values) for knob, values in sorted(PARAM_SPACE.items())}


def normalise_params(params: Dict[str, Any]) -> Dict[str, Any]:
    p = {"threshold": 3, "measure": "available", "overrides": False}
    p.update(params)
    for knob, values in PARAM_SPACE.items():
        if p[knob] not in values:
            raise FeatureTemplateError(f"{knob}={p[knob]!r} not in {values}")
    return p


def _fill(template: str, **values: str) -> str:
    text = textwrap.dedent(template)
    for key, value in values.items():
        text = text.replace(f"__{key}__", value)
    return text


def _reference(p: Dict[str, Any], files: Dict[str, str]) -> Dict[str, str]:
    inv = files["shopcart/inventory.py"]
    inv = replace_once(inv, "from typing import Dict, List, Mapping\n", "from typing import Dict, Iterable, List, Mapping, Optional\n",
                       where="inventory.py")
    inv = insert_after(inv, "    items: Dict[str, int]\n    created_at: datetime\n", '''

@dataclass(frozen=True)
class LowStockAlert:
    """Raised once each time a SKU's stock level falls to its low-stock threshold or below."""

    sku: str
    level: int
    threshold: int
    at: datetime
''', where="inventory.py")
    measure_doc = ("available stock (on hand minus reserved)" if p["measure"] == "available"
                   else "on-hand stock (reservations do not count until they are committed)")
    inv = replace_once(inv, '''    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self._on_hand: Dict[str, int] = {}
        self._reservations: Dict[str, Reservation] = {}
''', f'''    def __init__(self, clock: Clock, low_stock_threshold: Optional[int] = None) -> None:
        self.clock = clock
        self._on_hand: Dict[str, int] = {{}}
        self._reservations: Dict[str, Reservation] = {{}}
        self.low_stock_threshold = _threshold(low_stock_threshold)
        self._thresholds: Dict[str, int] = {{}}
        self.alerts: List[LowStockAlert] = []
''', where="inventory.py")
    inv = insert_before_first_method(inv)
    override_methods = '''
    def set_low_stock_threshold(self, sku: str, threshold: int) -> None:
        """Override the shop-wide low-stock threshold for one SKU."""
        self._thresholds[normalise_sku(sku)] = _threshold(threshold)
''' if p["overrides"] else ""
    threshold_for = ('''        return self._thresholds.get(normalise_sku(sku), self.low_stock_threshold)
''' if p["overrides"] else '''        normalise_sku(sku)
        return self.low_stock_threshold
''')
    level_expr = "self.available(sku)" if p["measure"] == "available" else "self.on_hand(sku)"
    inv = replace_once(inv, '''    def receive(self, sku: str, quantity: int) -> int:
        """Book delivered stock; returns the new on-hand level."""
        key = normalise_sku(sku)
        self._on_hand[key] = self._on_hand.get(key, 0) + _positive(quantity)
        return self._on_hand[key]
''', f'''    # ------------------------------------------------------------ low stock
    def threshold_for(self, sku: str) -> Optional[int]:
        """The low-stock threshold that applies to ``sku`` (``None`` = no alerts)."""
{threshold_for}{override_methods}
    def stock_level(self, sku: str) -> int:
        """The level watched for low-stock alerts: {measure_doc}."""
        return {level_expr}

    def low_stock(self) -> List[str]:
        """SKUs whose stock level is at or below their threshold, sorted."""
        found = []
        for sku in sorted(self._on_hand):
            limit = self.threshold_for(sku)
            if limit is not None and self.stock_level(sku) <= limit:
                found.append(sku)
        return found

    def _levels(self, skus: Iterable[str]) -> Dict[str, int]:
        return {{sku: self.stock_level(sku) for sku in skus}}

    def _check(self, before: Mapping[str, int]) -> None:
        for sku in sorted(before):
            limit = self.threshold_for(sku)
            if limit is None:
                continue
            after = self.stock_level(sku)
            if before[sku] > limit >= after:
                self.alerts.append(LowStockAlert(sku, after, limit, self.clock.now()))

    # ---------------------------------------------------------------- stock
    def receive(self, sku: str, quantity: int) -> int:
        """Book delivered stock; returns the new on-hand level."""
        key = normalise_sku(sku)
        before = self._levels([key])
        self._on_hand[key] = self._on_hand.get(key, 0) + _positive(quantity)
        self._check(before)
        return self._on_hand[key]
''', where="inventory.py")
    inv = replace_once(inv, '''        reservation = Reservation(reservation_id, dict(sorted(wanted.items())), self.clock.now())
        self._reservations[reservation_id] = reservation
        return reservation
''', '''        before = self._levels(wanted)
        reservation = Reservation(reservation_id, dict(sorted(wanted.items())), self.clock.now())
        self._reservations[reservation_id] = reservation
        self._check(before)
        return reservation
''', where="inventory.py")
    inv = replace_once(inv, '''        reservation = self.release(reservation_id)
        for sku, quantity in reservation.items.items():
            self._on_hand[sku] = self._on_hand.get(sku, 0) - quantity
        return reservation
''', '''        before = self._levels(self.get_reservation(reservation_id).items)
        reservation = self.release(reservation_id)
        for sku, quantity in reservation.items.items():
            self._on_hand[sku] = self._on_hand.get(sku, 0) - quantity
        self._check(before)
        return reservation
''', where="inventory.py")
    init = files["shopcart/__init__.py"]
    init = replace_once(init, "from .inventory import Inventory, Reservation\n",
                        "from .inventory import Inventory, LowStockAlert, Reservation\n", where="__init__")
    init = replace_once(init, '"LineItem", ', '"LineItem", "LowStockAlert", ', where="__init__")
    return {"shopcart/inventory.py": inv, "shopcart/__init__.py": init}


def insert_before_first_method(inv: str) -> str:
    """Add the module-level threshold validator next to ``_positive``."""
    return insert_after(inv, '''        raise ValidationError(f"quantity must be a positive integer, got {quantity!r}")
    return quantity
''', '''

def _threshold(value: Optional[int]) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValidationError(f"low-stock threshold must be a non-negative integer, got {value!r}")
    return value
''', where="inventory.py")


TEST_HEADER = '''
"""Hidden acceptance tests: low-stock alerts (test_acN_* checks criterion N)."""
from datetime import timedelta

import pytest

from shopcart.errors import ValidationError
from shopcart.inventory import Inventory

T = __T__


def _inventory(clock, threshold=T):
    return Inventory(clock, low_stock_threshold=threshold)


def _sell(inv, order_id, sku, quantity):
    inv.reserve(order_id, {sku: quantity})
    inv.commit(order_id)
'''


def _criteria(p: Dict[str, Any]) -> List[Criterion]:
    t = int(p["threshold"])
    available = p["measure"] == "available"
    level_name = "available stock (on hand minus reserved)" if available else "on-hand stock"
    crit: List[Criterion] = []
    crit.append(Criterion(
        f"Given `Inventory(clock, low_stock_threshold={t})`, when `low_stock()` is called, then it returns, sorted, "
        f"every received SKU whose {level_name} is at or below {t} (exactly {t} counts as low; {t + 1} does not).",
        [TestCase("low_stock_lists_skus_at_or_below_threshold", _fill('''
            inv = _inventory(clock)
            inv.receive("MUG-LOGO", __T1__)
            inv.receive("BOOK-PY", __T__)
            inv.receive("COFFEE-1KG", 1)
            assert inv.low_stock() == ["BOOK-PY", "COFFEE-1KG"]
            ''', T=str(t), T1=str(t + 1)), args="clock")], key="list"))
    crit.append(Criterion(
        f"Given 10 units of a SKU, when sales take its {level_name} down to {t}, then exactly one `LowStockAlert` is "
        f"appended to `inventory.alerts` with `sku`, `level` ({t}), `threshold` ({t}) and `at` (the clock time of the "
        f"operation that crossed the threshold).",
        [TestCase("alert_when_threshold_is_reached", _fill('''
            inv = _inventory(clock)
            inv.receive("MUG-LOGO", 10)
            clock.advance(hours=2)
            _sell(inv, "ORD-1", "MUG-LOGO", 10 - T)
            assert len(inv.alerts) == 1
            alert = inv.alerts[0]
            assert (alert.sku, alert.level, alert.threshold) == ("MUG-LOGO", T, T)
            assert alert.at == clock.now()
            '''), args="clock")], key="alert"))
    if available:
        text = (f"Given the threshold watches available stock, when a reservation (not yet paid) takes the available "
                f"level to {t}, then the alert is raised at reservation time and the SKU is listed by `low_stock()`; "
                f"committing that reservation raises no second alert.")
        body = '''
            inv = _inventory(clock)
            inv.receive("MUG-LOGO", 10)
            inv.reserve("ORD-1", {"MUG-LOGO": 10 - T})
            assert [a.sku for a in inv.alerts] == ["MUG-LOGO"]
            assert inv.low_stock() == ["MUG-LOGO"]
            inv.commit("ORD-1")
            assert len(inv.alerts) == 1
            '''
    else:
        text = (f"Given the threshold watches on-hand stock, when a reservation (not yet paid) would take the "
                f"available level to {t}, then no alert is raised and `low_stock()` stays empty; the alert comes when "
                f"the reservation is committed.")
        body = '''
            inv = _inventory(clock)
            inv.receive("MUG-LOGO", 10)
            inv.reserve("ORD-1", {"MUG-LOGO": 10 - T})
            assert inv.alerts == []
            assert inv.low_stock() == []
            inv.commit("ORD-1")
            assert [a.sku for a in inv.alerts] == ["MUG-LOGO"]
            assert inv.low_stock() == ["MUG-LOGO"]
            '''
    crit.append(Criterion(text, [TestCase("reservations_and_the_watched_level", body, args="clock")], key="measure"))
    crit.append(Criterion(
        f"Given a SKU already at or below the threshold, when it sells further, then no new alert is raised; once a "
        f"delivery lifts it above {t} again, the next fall to or below {t} raises a new alert.",
        [TestCase("one_alert_per_crossing", '''
            inv = _inventory(clock)
            inv.receive("MUG-LOGO", 10)
            _sell(inv, "ORD-1", "MUG-LOGO", 10 - T)
            _sell(inv, "ORD-2", "MUG-LOGO", 1)
            assert len(inv.alerts) == 1
            inv.receive("MUG-LOGO", 5)
            assert len(inv.alerts) == 1
            _sell(inv, "ORD-3", "MUG-LOGO", 5)
            assert [a.level for a in inv.alerts] == [T, T - 1]
            ''', args="clock")], key="rearm"))
    crit.append(Criterion(
        "Given an inventory created without a threshold (`Inventory(clock)`), when stock runs down to zero, then no "
        "alert is ever raised and `low_stock()` is empty; a negative or non-integer threshold raises `ValidationError`.",
        [TestCase("no_threshold_means_no_alerts", '''
            inv = Inventory(clock)
            inv.receive("MUG-LOGO", 3)
            _sell(inv, "ORD-1", "MUG-LOGO", 3)
            assert inv.alerts == []
            assert inv.low_stock() == []
            ''', args="clock"),
         TestCase("invalid_threshold_is_rejected", '''
            with pytest.raises(ValidationError):
                Inventory(clock, low_stock_threshold=-1)
            with pytest.raises(ValidationError):
                Inventory(clock, low_stock_threshold="3")
            ''', args="clock")], key="default"))
    if p["overrides"]:
        crit.append(Criterion(
            "Given `set_low_stock_threshold('BOOK-PY', 8)`, when book stock falls from 10 to 8, then a `LowStockAlert` "
            f"with threshold 8 is raised for BOOK-PY while other SKUs keep the shop-wide threshold of {t}; "
            "`threshold_for(sku)` reports the threshold in force and a negative override raises `ValidationError`.",
            [TestCase("per_sku_override", '''
                inv = _inventory(clock)
                inv.receive("BOOK-PY", 10)
                inv.receive("MUG-LOGO", 10)
                inv.set_low_stock_threshold("book-py", 8)
                assert inv.threshold_for("BOOK-PY") == 8
                assert inv.threshold_for("MUG-LOGO") == T
                _sell(inv, "ORD-1", "BOOK-PY", 2)
                _sell(inv, "ORD-2", "MUG-LOGO", 2)
                assert [(a.sku, a.threshold) for a in inv.alerts] == [("BOOK-PY", 8)]
                with pytest.raises(ValidationError):
                    inv.set_low_stock_threshold("BOOK-PY", -2)
                ''', args="clock")], key="override"))
    return crit


def render(params: Dict[str, Any], files: Dict[str, str]) -> FeatureSpec:
    p = normalise_params(params)
    t = p["threshold"]
    override_api = ("    def set_low_stock_threshold(self, sku: str, threshold: int) -> None\n"
                    if p["overrides"] else "")
    api = f'''
# shopcart/inventory.py
@dataclass(frozen=True)
class LowStockAlert:
    sku: str
    level: int
    threshold: int
    at: datetime
class Inventory:
    def __init__(self, clock: Clock, low_stock_threshold: Optional[int] = None) -> None
    alerts: List[LowStockAlert]
    def low_stock(self) -> List[str]
    def threshold_for(self, sku: str) -> Optional[int]
{override_api}'''
    watched = "available stock (reservations count)" if p["measure"] == "available" else \
        "on-hand stock (only committed sales count)"
    summary = (f"As the warehouse lead I want the shop to raise an alert when a product's {watched} falls to {t} "
               f"units or fewer, so that re-orders go out before customers see 'out of stock'. Alerts must not "
               f"spam: one alert per fall below the threshold, re-armed by the next delivery."
               + (" Some products need their own threshold." if p["overrides"] else ""))
    return FeatureSpec(
        title=f"Low-stock alerts at {t} units ({p['measure'].replace('_', '-')} stock)",
        summary=summary,
        criteria=_criteria(p),
        api=api,
        reference=_reference(p, files),
        test_header=_fill(TEST_HEADER, T=str(t)),
        notes=["Alert times come from the inventory's injectable clock.",
               "`Inventory(clock)` without a threshold must behave exactly as before."],
        tags=["inventory", "alerts"],
        knobs=dict(p),
        entrypoint="shopcart/inventory.py",
    )
