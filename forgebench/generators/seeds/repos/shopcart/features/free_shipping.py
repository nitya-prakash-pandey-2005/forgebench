"""Feature pack: a free-shipping threshold for ShopCart.

"Orders over $50 ship free" wraps an existing shipping policy. Knobs: the
threshold, whether it is measured before or after discounts, a category that
does not count towards it, and the policy that applies below the threshold.

Original code, MIT licence, ForgeBench contributors.
"""
from __future__ import annotations

import math
import random
import textwrap
from decimal import Decimal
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

NAME = "free_shipping"
TITLE = "Free-shipping threshold"
REPO = "shopcart"
DOMAIN = "e-commerce"

PARAM_SPACE: Dict[str, List[Any]] = {
    "threshold": ["25.00", "50.00", "75.00"],
    "basis": ["discounted", "subtotal"],
    "excluded": [None, "grocery", "electronics"],
    "inner": ["flat", "weight"],
}
MUG = Decimal("12.50")
MUG_GRAMS = 350
EXCLUDED_ITEM = {"grocery": ("COFFEE-1KG", Decimal("24.00"), 1000), "electronics": ("HEADPHONES", Decimal("89.00"), 250)}


def sample_params(rng: random.Random) -> Dict[str, Any]:
    return {knob: rng.choice(values) for knob, values in sorted(PARAM_SPACE.items())}


def normalise_params(params: Dict[str, Any]) -> Dict[str, Any]:
    p = {"threshold": "50.00", "basis": "discounted", "excluded": None, "inner": "flat"}
    p.update(params)
    p["threshold"] = money_text(p["threshold"])
    for knob, values in PARAM_SPACE.items():
        if p[knob] not in values:
            raise FeatureTemplateError(f"{knob}={p[knob]!r} not in {values}")
    return p


def _inner_src(p: Dict[str, Any]) -> str:
    return 'FlatRateShipping("5.00")' if p["inner"] == "flat" else 'WeightBasedShipping("4.00", "1.50")'


def _inner_cost(p: Dict[str, Any], grams: int) -> Decimal:
    if p["inner"] == "flat":
        return Decimal("5.00")
    kilos = max(1, math.ceil(grams / 1000))
    return q(Decimal("4.00") + Decimal("1.50") * (kilos - 1))


def _fill(template: str, **values: str) -> str:
    text = textwrap.dedent(template)
    for key, value in values.items():
        text = text.replace(f"__{key}__", value)
    return text


def _reference(p: Dict[str, Any], files: Dict[str, str]) -> Dict[str, str]:
    excluded = p["excluded"] is not None
    sig_extra = ", *, excluded_categories: Iterable[str] = ()" if excluded else ""
    init_extra = ("        self.excluded_categories = frozenset(c.strip().lower() for c in excluded_categories)\n"
                  if excluded else "")
    if p["basis"] == "discounted":
        basis_doc = "measured after discounts (the discounted subtotal)"
        if excluded:
            qualifying = textwrap.dedent('''
                lines = cart.lines
                discount = quantize(cart.subtotal() - quantize(discounted_subtotal))
                shares = allocate(max(discount, ZERO), [line.line_total for line in lines]) if lines else []
                return sum_money(line.line_total - share for line, share in zip(lines, shares)
                                 if line.category not in self.excluded_categories)
            ''')
        else:
            qualifying = "return quantize(discounted_subtotal)\n"
    else:
        basis_doc = "measured before discounts (the cart subtotal)"
        if excluded:
            qualifying = ("return sum_money(line.line_total for line in cart.lines\n"
                          "                 if line.category not in self.excluded_categories)\n")
        else:
            qualifying = "return cart.subtotal()\n"
    qualifying = textwrap.indent(qualifying.strip("\n"), " " * 8)
    excl_doc = ("\n    Lines in ``excluded_categories`` do not count towards the threshold." if excluded else "")
    cls = f'''


class FreeShippingOver:
    """Free delivery once the qualifying amount reaches ``threshold``; otherwise ``inner`` applies.

    The qualifying amount is {basis_doc}.{excl_doc}
    """

    def __init__(self, inner: ShippingPolicy, threshold: Number{sig_extra}) -> None:
        amount = quantize(threshold)
        if amount <= 0:
            raise ValidationError("free-shipping threshold must be positive")
        self.inner = inner
        self.threshold = amount
{init_extra}
    def qualifying_amount(self, cart: "Cart", discounted_subtotal: Decimal) -> Decimal:
{qualifying}

    def remaining(self, cart: "Cart", discounted_subtotal: Decimal) -> Decimal:
        """How much more the customer must spend for free shipping (``0.00`` once it qualifies)."""
        return max(ZERO, quantize(self.threshold - self.qualifying_amount(cart, discounted_subtotal)))

    def cost(self, cart: "Cart", discounted_subtotal: Decimal) -> Decimal:
        if cart.is_empty():
            return ZERO
        if self.qualifying_amount(cart, discounted_subtotal) >= self.threshold:
            return ZERO
        return self.inner.cost(cart, discounted_subtotal)
'''
    shipping = files["shopcart/shipping.py"]
    imports = "from typing import TYPE_CHECKING, Protocol\n"
    if excluded:
        shipping = replace_once(shipping, imports, "from typing import TYPE_CHECKING, Iterable, Protocol\n",
                                where="shipping.py")
    money_names = "from .money import ZERO, Number, quantize\n"
    if excluded and p["basis"] == "discounted":
        shipping = replace_once(shipping, money_names, "from .money import ZERO, Number, allocate, quantize, sum_money\n",
                                where="shipping.py")
    elif excluded:
        shipping = replace_once(shipping, money_names, "from .money import ZERO, Number, quantize, sum_money\n",
                                where="shipping.py")
    shipping = shipping.rstrip("\n") + cls
    init = files["shopcart/__init__.py"]
    init = replace_once(init, "from .shipping import FlatRateShipping, WeightBasedShipping\n",
                        "from .shipping import FlatRateShipping, FreeShippingOver, WeightBasedShipping\n", where="__init__")
    init = replace_once(init, '"FlatTax", ', '"FlatTax", "FreeShippingOver", ', where="__init__")
    return {"shopcart/shipping.py": shipping, "shopcart/__init__.py": init}


TEST_HEADER = '''
"""Hidden acceptance tests: free shipping over a threshold (test_acN_* checks criterion N)."""
from decimal import Decimal

import pytest

from shopcart.cart import Cart
from shopcart.errors import ValidationError
from shopcart.pricing import PricingEngine, TierDiscountRule
from shopcart.shipping import FlatRateShipping, WeightBasedShipping
from shopcart.tax import NoTax

THRESHOLD = Decimal("__THRESHOLD__")


def _policy():
    from shopcart.shipping import FreeShippingOver
    return FreeShippingOver(__INNER__, THRESHOLD__EXCL__)


def _engine(clock):
    return PricingEngine(NoTax(), _policy(), clock, rules=[TierDiscountRule()])
'''


def _criteria(p: Dict[str, Any]) -> List[Criterion]:
    threshold = Decimal(p["threshold"])
    n = int(threshold / MUG)
    below_cost = _inner_cost(p, (n - 1) * MUG_GRAMS)
    inner_name = "a flat $5.00 fee" if p["inner"] == "flat" else "$4.00 for the first kg plus $1.50 per started extra kg"
    crit: List[Criterion] = []
    crit.append(Criterion(
        f"Given `FreeShippingOver(inner, threshold=${p['threshold']})`, when a cart's qualifying amount is exactly "
        f"${p['threshold']} or more (e.g. {n} Logo Mugs at $12.50), then shipping costs $0.00.",
        [TestCase("free_at_the_threshold", _fill('''
            cart = Cart(catalog)
            cart.add("MUG-LOGO", __N__)
            assert _engine(clock).quote(cart).shipping == Decimal("0.00")
            cart.add("BOOK-PY")
            assert _engine(clock).quote(cart).shipping == Decimal("0.00")
            ''', N=str(n)), args="clock, catalog")], key="free"))
    crit.append(Criterion(
        f"Given the same policy wrapping {inner_name}, when the qualifying amount is below ${p['threshold']} "
        f"(e.g. {n - 1} mugs), then the wrapped policy prices the delivery (${money_text(below_cost)} here), and an "
        f"empty cart ships for $0.00.",
        [TestCase("below_threshold_uses_inner_policy", _fill('''
            cart = Cart(catalog)
            cart.add("MUG-LOGO", __N1__)
            assert _engine(clock).quote(cart).shipping == Decimal("__COST__")
            assert _engine(clock).quote(Cart(catalog)).shipping == Decimal("0.00")
            ''', N1=str(n - 1), COST=money_text(below_cost)), args="clock, catalog")], key="below"))
    tier = pct_of(threshold, 5)
    if p["basis"] == "discounted":
        text = (f"Given the threshold is measured after discounts, when a gold member (5% off) buys exactly "
                f"${p['threshold']} of goods (discounted to ${money_text(threshold - tier)}), then shipping is "
                f"charged; free shipping needs the discounted amount to reach the threshold.")
        expected = money_text(_inner_cost(p, n * MUG_GRAMS))
    else:
        text = (f"Given the threshold is measured before discounts, when a gold member (5% off) buys exactly "
                f"${p['threshold']} of goods (discounted to ${money_text(threshold - tier)}), then shipping is still "
                f"free because the cart subtotal reaches the threshold.")
        expected = "0.00"
    crit.append(Criterion(text, [TestCase("threshold_basis_with_member_discount", _fill('''
            cart = Cart(catalog, customer_id="carol")
            cart.add("MUG-LOGO", __N__)
            quote = _engine(clock).quote(cart, customers.get("carol"))
            assert quote.discount_total == Decimal("__TIER__")
            assert quote.shipping == Decimal("__EXP__")
            ''', N=str(n), TIER=money_text(tier), EXP=expected), args="clock, catalog, customers")], key="basis"))
    if p["excluded"]:
        sku, price, grams = EXCLUDED_ITEM[p["excluded"]]
        cost = _inner_cost(p, (n - 1) * MUG_GRAMS + grams)
        crit.append(Criterion(
            f"Given `excluded_categories=['{p['excluded']}']`, when the cart holds {p['excluded']} items, then they "
            f"do not count towards the threshold: {n - 1} mugs plus one {sku} (${money_text(price)}) still pay "
            f"${money_text(cost)} shipping, while {n} mugs plus the {sku} ship free.",
            [TestCase("excluded_category_does_not_count", _fill('''
                cart = Cart(catalog)
                cart.add("MUG-LOGO", __N1__)
                cart.add("__SKU__")
                assert cart.subtotal() >= THRESHOLD
                assert _engine(clock).quote(cart).shipping == Decimal("__COST__")
                cart.add("MUG-LOGO")
                assert _engine(clock).quote(cart).shipping == Decimal("0.00")
                ''', N1=str(n - 1), SKU=sku, COST=money_text(cost)), args="clock, catalog")], key="excluded"))
    crit.append(Criterion(
        f"Given a cart, when `policy.remaining(cart, discounted_subtotal)` is called, then it returns how much more "
        f"the customer must spend to qualify (${money_text(threshold - (n - 1) * MUG)} for {n - 1} mugs) and "
        f"$0.00 once the cart qualifies (never negative).",
        [TestCase("remaining_spend_hint", _fill('''
            policy = _policy()
            cart = Cart(catalog)
            cart.add("MUG-LOGO", __N1__)
            assert policy.remaining(cart, cart.subtotal()) == Decimal("__REM__")
            cart.add("MUG-LOGO", 3)
            assert policy.remaining(cart, cart.subtotal()) == Decimal("0.00")
            ''', N1=str(n - 1), REM=money_text(threshold - (n - 1) * MUG)), args="catalog")], key="remaining"))
    crit.append(Criterion(
        "Given a threshold of zero or less, when `FreeShippingOver` is created, then `ValidationError` is raised.",
        [TestCase("threshold_must_be_positive", '''
            from shopcart.shipping import FreeShippingOver
            with pytest.raises(ValidationError):
                FreeShippingOver(FlatRateShipping("5.00"), "0")
            with pytest.raises(ValidationError):
                FreeShippingOver(FlatRateShipping("5.00"), "-10.00")
            ''')], key="validation"))
    return crit


def render(params: Dict[str, Any], files: Dict[str, str]) -> FeatureSpec:
    p = normalise_params(params)
    excl = f", *, excluded_categories: Iterable[str] = ()" if p["excluded"] else ""
    api = f'''
# shopcart/shipping.py
class FreeShippingOver:      # a ShippingPolicy
    def __init__(self, inner: ShippingPolicy, threshold: Number{excl}) -> None
    def cost(self, cart: Cart, discounted_subtotal: Decimal) -> Decimal
    def remaining(self, cart: Cart, discounted_subtotal: Decimal) -> Decimal
'''
    basis = "after" if p["basis"] == "discounted" else "before"
    summary = (f"As the head of e-commerce I want orders of ${p['threshold']} or more to ship free, so that "
               f"customers add one more item instead of abandoning the cart. The threshold is measured {basis} "
               f"discounts" + (f"; {p['excluded']} items do not count towards it" if p["excluded"] else "") +
               ". Below the threshold the shop's existing shipping policy applies unchanged.")
    excl_test = f", excluded_categories=[\"{p['excluded']}\"]" if p["excluded"] else ""
    return FeatureSpec(
        title=f"Free shipping on orders over ${p['threshold']}",
        summary=summary,
        criteria=_criteria(p),
        api=api,
        reference=_reference(p, files),
        test_header=_fill(TEST_HEADER, THRESHOLD=p["threshold"], INNER=_inner_src(p), EXCL=excl_test),
        notes=["Implement it as a wrapper around any existing `ShippingPolicy`; `PricingEngine` stays unchanged.",
               "Money is Decimal rounded half-up to cents."],
        tags=["shipping", "pricing"],
        knobs=dict(p),
        entrypoint="shopcart/shipping.py",
    )
