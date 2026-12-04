"""Feature pack: loyalty points for ShopCart.

Customers earn points when an order is paid, lose them again when the order is
cancelled or refunded, and redeem whole blocks of points for money off. Knobs:
earn rate, what the points are computed on, tier bonuses and the redemption block.

Original code, MIT licence, ForgeBench contributors.
"""
from __future__ import annotations

import random
import textwrap
from decimal import ROUND_FLOOR, Decimal
from typing import Any, Dict, List

from forgebench.generators.repo_feature import (
    Criterion,
    FeatureSpec,
    FeatureTemplateError,
    TestCase,
    insert_after,
    money_text,
    pct_of,
    q,
    replace_once,
)

NAME = "loyalty_points"
TITLE = "Loyalty points"
REPO = "shopcart"
DOMAIN = "e-commerce"

PARAM_SPACE: Dict[str, List[Any]] = {
    "rate": [1, 2, 5],
    "basis": ["discounted_subtotal", "total"],
    "tier_bonus": [False, True],
    "block": [20, 50, 100],
}
TIER_PCT = {"alice": Decimal("0"), "bob": Decimal("2"), "carol": Decimal("5")}
MULT = {"alice": Decimal("1"), "bob": Decimal("1.5"), "carol": Decimal("2")}
CART_SUBTOTAL = Decimal("90.50")   # 2 x BOOK-PY + 1 x MUG-LOGO


def sample_params(rng: random.Random) -> Dict[str, Any]:
    return {knob: rng.choice(values) for knob, values in sorted(PARAM_SPACE.items())}


def normalise_params(params: Dict[str, Any]) -> Dict[str, Any]:
    p = {"rate": 1, "basis": "discounted_subtotal", "tier_bonus": False, "block": 100}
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


def expected_points(p: Dict[str, Any], customer: str) -> int:
    discounted = CART_SUBTOTAL - pct_of(CART_SUBTOTAL, TIER_PCT[customer])
    tax = pct_of(discounted, "8.25")
    total = q(discounted + tax + Decimal("5.00"))
    amount = discounted if p["basis"] == "discounted_subtotal" else total
    points = int(amount // 1) * p["rate"]
    if p["tier_bonus"]:
        points = int((Decimal(points) * MULT[customer]).to_integral_value(rounding=ROUND_FLOOR))
    return points


def _loyalty_module(p: Dict[str, Any]) -> str:
    bonus = p["tier_bonus"]
    mult_table = '''
#: Tier bonus: points are multiplied (and rounded down) for higher tiers.
TIER_MULTIPLIER: Dict[Tier, Decimal] = {
    Tier.STANDARD: Decimal("1"),
    Tier.SILVER: Decimal("1.5"),
    Tier.GOLD: Decimal("2"),
}
''' if bonus else ""
    bonus_line = ('''        points = int((Decimal(points) * TIER_MULTIPLIER[Tier(tier)]).to_integral_value(rounding=ROUND_FLOOR))
''' if bonus else '''        del tier  # every tier earns at the same rate
''')
    basis = "the discounted subtotal (goods after discounts, before tax and shipping)" \
        if p["basis"] == "discounted_subtotal" else "the order total (including tax and shipping)"
    return f'''"""Loyalty points.

Paid orders earn ``points_per_dollar`` points per whole dollar of {basis};
cancelling or refunding the order takes them back. Points are redeemed in
blocks of {p["block"]}; each block is worth $1.00.
"""
from __future__ import annotations

from decimal import ROUND_FLOOR, Decimal
from typing import Dict

from .customers import Tier
from .errors import ValidationError
from .money import Number, quantize

REDEEM_BLOCK = {p["block"]}
{mult_table}

class LoyaltyProgram:
    """Point balances per customer id."""

    def __init__(self, points_per_dollar: int = {p["rate"]}) -> None:
        if isinstance(points_per_dollar, bool) or not isinstance(points_per_dollar, int) or points_per_dollar < 1:
            raise ValidationError(f"points_per_dollar must be a positive integer, got {{points_per_dollar!r}}")
        self.points_per_dollar = points_per_dollar
        self._balances: Dict[str, int] = {{}}

    def points_for(self, amount: Number, tier: Tier = Tier.STANDARD) -> int:
        """Points earned for ``amount``: whole dollars only, never negative."""
        value = quantize(amount)
        if value <= 0:
            return 0
        points = int(value.to_integral_value(rounding=ROUND_FLOOR)) * self.points_per_dollar
{bonus_line}        return points

    def balance(self, customer_id: str) -> int:
        return self._balances.get(customer_id, 0)

    def award(self, customer_id: str, amount: Number, tier: Tier = Tier.STANDARD) -> int:
        """Credit the points for ``amount``; returns the points awarded."""
        points = self.points_for(amount, tier)
        self._balances[customer_id] = self.balance(customer_id) + points
        return points

    def revoke(self, customer_id: str, points: int) -> int:
        """Take back points (a balance never goes below zero); returns the new balance."""
        self._balances[customer_id] = max(0, self.balance(customer_id) - int(points))
        return self._balances[customer_id]

    def redeem(self, customer_id: str, points: int) -> Decimal:
        """Spend ``points`` (a positive multiple of REDEEM_BLOCK, at most the balance); returns their value."""
        if isinstance(points, bool) or not isinstance(points, int) or points <= 0:
            raise ValidationError(f"points must be a positive integer, got {{points!r}}")
        if points % REDEEM_BLOCK:
            raise ValidationError(f"points are redeemed in blocks of {{REDEEM_BLOCK}}")
        if points > self.balance(customer_id):
            raise ValidationError(f"{{customer_id}} has only {{self.balance(customer_id)}} points")
        self._balances[customer_id] = self.balance(customer_id) - points
        return quantize(Decimal(points) / Decimal(REDEEM_BLOCK))
'''


def _reference(p: Dict[str, Any], files: Dict[str, str]) -> Dict[str, str]:
    orders = files["shopcart/orders.py"]
    orders = replace_once(orders, "from .customers import CustomerDirectory\n",
                          "from .customers import CustomerDirectory, Tier\n", where="orders.py")
    orders = insert_after(orders, "from .inventory import Inventory\n", "from .loyalty import LoyaltyProgram\n",
                          where="orders.py")
    orders = insert_after(orders, "    history: List[StatusChange] = field(default_factory=list)\n",
                          "    points_earned: int = 0\n", where="orders.py")
    orders = replace_once(orders, "                 ids: Optional[SequentialIds] = None) -> None:\n",
                          "                 ids: Optional[SequentialIds] = None,\n"
                          "                 loyalty: Optional[LoyaltyProgram] = None) -> None:\n", where="orders.py")
    orders = insert_after(orders, "        self.ids = ids or SequentialIds(\"ORD\")\n",
                          "        self.loyalty = loyalty\n", where="orders.py")
    amount = "order.quote.discounted_subtotal" if p["basis"] == "discounted_subtotal" else "order.total"
    orders = insert_before_once(orders, "        if self.customers is not None and order.customer_id:\n"
                                        "            self.customers.record_spend(",
                                "        if self.loyalty is not None and order.customer_id:\n"
                                "            tier = (self.customers.get(order.customer_id).tier\n"
                                "                    if self.customers is not None else Tier.STANDARD)\n"
                                f"            order.points_earned = self.loyalty.award(order.customer_id, {amount}, tier)\n")
    revoke = ("        if self.loyalty is not None and order.points_earned and order.customer_id:\n"
              "            self.loyalty.revoke(order.customer_id, order.points_earned)\n")
    orders = replace_once(orders, "            order.refunded_amount = order.paid_amount\n"
                                  "        self._move(order, OrderStatus.CANCELLED",
                          "            order.refunded_amount = order.paid_amount\n" + revoke +
                          "        self._move(order, OrderStatus.CANCELLED",
                          where="orders.py")
    orders = replace_once(orders, "        order.refunded_amount = order.paid_amount\n"
                                  "        self._move(order, OrderStatus.REFUNDED",
                          "        order.refunded_amount = order.paid_amount\n" + revoke +
                          "        self._move(order, OrderStatus.REFUNDED", where="orders.py")
    init = files["shopcart/__init__.py"]
    init = insert_after(init, "from .inventory import Inventory, Reservation\n",
                        "from .loyalty import LoyaltyProgram\n", where="__init__")
    init = replace_once(init, '"LineItem", ', '"LineItem", "LoyaltyProgram", ', where="__init__")
    return {"shopcart/loyalty.py": _loyalty_module(p), "shopcart/orders.py": orders, "shopcart/__init__.py": init}


def insert_before_once(text: str, anchor: str, addition: str) -> str:
    return replace_once(text, anchor, addition + anchor, where="orders.py")


TEST_HEADER = '''
"""Hidden acceptance tests: loyalty points (test_acN_* checks criterion N)."""
from decimal import Decimal

import pytest

from shopcart.cart import Cart
from shopcart.errors import ValidationError
from shopcart.orders import OrderService

RATE = __RATE__
BLOCK = __BLOCK__


def _program(rate=RATE):
    from shopcart.loyalty import LoyaltyProgram
    return LoyaltyProgram(rate)


def _service(catalog, inventory, engine, clock, customers, program):
    return OrderService(catalog, inventory, engine, clock, customers, loyalty=program)


def _order(service, catalog, customer_id):
    cart = Cart(catalog, customer_id=customer_id)
    cart.add("BOOK-PY", 2)
    cart.add("MUG-LOGO")
    return service.place_order(cart)  # subtotal 90.50
'''

FIXTURES = "catalog, inventory, engine, clock, customers"


def _criteria(p: Dict[str, Any]) -> List[Criterion]:
    alice = expected_points(p, "alice")
    basis = "discounted subtotal" if p["basis"] == "discounted_subtotal" else "order total (tax and shipping included)"
    crit: List[Criterion] = []
    crit.append(Criterion(
        f"Given `OrderService(..., loyalty=LoyaltyProgram({p['rate']}))`, when a standard customer's order "
        f"(2 x BOOK-PY + 1 x MUG-LOGO) is paid, then the customer earns {p['rate']} point(s) per whole dollar of the "
        f"{basis}, i.e. {alice} points, shown by `program.balance(customer_id)` and `order.points_earned`.",
        [TestCase("paying_an_order_earns_points", _fill('''
            program = _program()
            service = _service(catalog, inventory, engine, clock, customers, program)
            order = _order(service, catalog, "alice")
            service.pay(order.id, order.total)
            assert order.points_earned == __P__
            assert program.balance("alice") == __P__
            ''', P=str(alice)), args=FIXTURES)], key="earn"))
    crit.append(Criterion(
        "Given a placed but unpaid order, then no points are earned yet; guest orders (no customer id) never earn "
        "points.",
        [TestCase("unpaid_and_guest_orders_earn_nothing", '''
            program = _program()
            service = _service(catalog, inventory, engine, clock, customers, program)
            order = _order(service, catalog, "alice")
            assert program.balance("alice") == 0
            assert order.points_earned == 0
            guest = _order(service, catalog, None)
            service.pay(guest.id, guest.total)
            assert guest.points_earned == 0
            ''', args=FIXTURES)], key="unpaid"))
    bob, carol = expected_points(p, "bob"), expected_points(p, "carol")
    if p["tier_bonus"]:
        text = (f"Given tier bonuses, when silver and gold members pay the same cart, then their points are multiplied "
                f"by 1.5 and 2 respectively and rounded down: {bob} points for the silver member and {carol} for the "
                f"gold member.")
    else:
        text = (f"Given no tier bonus, when silver and gold members pay the same cart, then they earn at the same "
                f"rate on their own (member-discounted) amounts: {bob} points for the silver member and {carol} for "
                f"the gold member.")
    crit.append(Criterion(text, [TestCase("tiers_and_points", _fill('''
            program = _program()
            service = _service(catalog, inventory, engine, clock, customers, program)
            for customer_id, points in (("bob", __BOB__), ("carol", __CAROL__)):
                order = _order(service, catalog, customer_id)
                service.pay(order.id, order.total)
                assert program.balance(customer_id) == points
            ''', BOB=str(bob), CAROL=str(carol)), args=FIXTURES)], key="tiers"))
    crit.append(Criterion(
        "Given a paid order that earned points, when it is cancelled before shipping, or shipped, delivered and "
        "refunded, then the points it earned are taken back.",
        [TestCase("cancel_takes_points_back", '''
            program = _program()
            service = _service(catalog, inventory, engine, clock, customers, program)
            order = _order(service, catalog, "alice")
            service.pay(order.id, order.total)
            assert program.balance("alice") > 0
            service.cancel(order.id, "changed my mind")
            assert program.balance("alice") == 0
            ''', args=FIXTURES),
         TestCase("refund_takes_points_back", '''
            program = _program()
            service = _service(catalog, inventory, engine, clock, customers, program)
            first = _order(service, catalog, "alice")
            service.pay(first.id, first.total)
            kept = program.balance("alice")
            second = _order(service, catalog, "alice")
            service.pay(second.id, second.total)
            service.ship(second.id, "TRK-1")
            service.deliver(second.id)
            service.refund(second.id, "damaged")
            assert program.balance("alice") == kept
            ''', args=FIXTURES)], key="reverse"))
    crit.append(Criterion(
        f"Given a balance, when `program.redeem(customer_id, points)` is called with a positive multiple of {p['block']} "
        f"points not exceeding the balance, then the balance drops by that many points and the value is returned "
        f"as Decimal dollars ({p['block']} points = $1.00); any other amount raises `ValidationError` and leaves the "
        f"balance unchanged.",
        [TestCase("redeem_whole_blocks", '''
            program = _program(1)
            program.award("alice", "500.00")
            assert program.balance("alice") == 500
            assert program.redeem("alice", BLOCK * 2) == Decimal(2).quantize(Decimal("0.01"))
            assert program.balance("alice") == 500 - BLOCK * 2
            for bad in (0, -BLOCK, BLOCK + 1, 1000):
                with pytest.raises(ValidationError):
                    program.redeem("alice", bad)
            assert program.balance("alice") == 500 - BLOCK * 2
            ''')], key="redeem"))
    crit.append(Criterion(
        "Given an earn rate that is not a positive integer, when `LoyaltyProgram` is created, then `ValidationError` "
        "is raised.",
        [TestCase("rate_must_be_a_positive_integer", '''
            for bad in (0, -1, 1.5, True):
                with pytest.raises(ValidationError):
                    _program(bad)
            ''')], key="validation"))
    return crit


def render(params: Dict[str, Any], files: Dict[str, str]) -> FeatureSpec:
    p = normalise_params(params)
    api = f'''
# shopcart/loyalty.py (new module)
class LoyaltyProgram:
    def __init__(self, points_per_dollar: int = {p["rate"]}) -> None
    def balance(self, customer_id: str) -> int
    def award(self, customer_id: str, amount: Number, tier: Tier = Tier.STANDARD) -> int
    def revoke(self, customer_id: str, points: int) -> int
    def redeem(self, customer_id: str, points: int) -> Decimal

# shopcart/orders.py
OrderService(catalog, inventory, pricing, clock, customers=None, ids=None, loyalty: Optional[LoyaltyProgram] = None)
Order.points_earned: int     # 0 until the order is paid
'''
    basis = "discounted subtotal" if p["basis"] == "discounted_subtotal" else "order total"
    bonus = " Silver members earn 1.5x and gold members 2x." if p["tier_bonus"] else ""
    summary = (f"As the CRM manager I want a points programme: customers earn {p['rate']} point(s) per whole dollar "
               f"of the {basis} when they pay, lose them if the order is cancelled or refunded, and redeem points "
               f"in blocks of {p['block']} (each block = $1.00).{bonus}")
    return FeatureSpec(
        title=f"Loyalty points ({p['rate']} pt/$ on the {basis})",
        summary=summary,
        criteria=_criteria(p),
        api=api,
        reference=_reference(p, files),
        test_header=_fill(TEST_HEADER, RATE=str(p["rate"]), BLOCK=str(p["block"])),
        notes=["Points are whole numbers; fractions are always rounded down.",
               "Points are credited when the order is paid (not when it is placed)."],
        tags=["loyalty", "orders"],
        knobs=dict(p),
        entrypoint="shopcart/loyalty.py",
    )
