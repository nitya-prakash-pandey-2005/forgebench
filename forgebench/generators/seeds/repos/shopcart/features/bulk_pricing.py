"""Feature pack: tiered bulk (quantity) discounts for ShopCart.

"Buy 5+ save 5%, buy 10+ save 10%". Knobs: the tier table, which category is
eligible, and whether quantities count per line or across the whole order.

Original code, MIT licence, ForgeBench contributors.
"""
from __future__ import annotations

import random
import textwrap
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence, Tuple

from forgebench.generators.repo_feature import (
    Criterion,
    FeatureSpec,
    FeatureTemplateError,
    TestCase,
    insert_after,
    money_text,
    pct_of,
    replace_once,
)

NAME = "bulk_pricing"
TITLE = "Tiered bulk discounts"
REPO = "shopcart"
DOMAIN = "e-commerce"

TIER_TABLES = {
    "5:5,10:10": [[5, 5], [10, 10]],
    "3:5,6:8,12:12": [[3, 5], [6, 8], [12, 12]],
    "10:15": [[10, 15]],
}
PARAM_SPACE: Dict[str, List[Any]] = {
    "tiers": sorted(TIER_TABLES),
    "scope": [None, "apparel", "kitchen"],
    "counting": ["per_line", "per_order"],
}
#: scope -> (eligible SKU, price, second eligible product added by the tests)
ELIGIBLE = {
    None: ("MUG-LOGO", Decimal("12.50"), ("BOWL-LOGO", "Logo Bowl", Decimal("8.75"), "kitchen")),
    "apparel": ("TSHIRT-RED", Decimal("19.99"), ("TSHIRT-BLUE", "Blue T-Shirt", Decimal("21.50"), "apparel")),
    "kitchen": ("MUG-LOGO", Decimal("12.50"), ("BOWL-LOGO", "Logo Bowl", Decimal("8.75"), "kitchen")),
}


def sample_params(rng: random.Random) -> Dict[str, Any]:
    return {knob: rng.choice(values) for knob, values in sorted(PARAM_SPACE.items())}


def normalise_params(params: Dict[str, Any]) -> Dict[str, Any]:
    p = {"tiers": "5:5,10:10", "scope": None, "counting": "per_line"}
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


def _pct_for(tiers: Sequence[Sequence[int]], qty: int) -> Optional[int]:
    best = None
    for min_qty, pct in sorted(tiers):
        if qty >= min_qty:
            best = pct
    return best


def oracle(p: Dict[str, Any], lines: Sequence[Tuple[str, Decimal, int, str]]) -> List[Tuple[str, Decimal]]:
    """Expected ``[(source, amount)]`` for cart ``lines`` = ``[(sku, price, qty, category)]``."""
    tiers = TIER_TABLES[p["tiers"]]
    eligible = [line for line in lines if p["scope"] is None or line[3] == p["scope"]]
    out = []
    order_pct = _pct_for(tiers, sum(line[2] for line in eligible))
    for sku, price, qty, _cat in eligible:
        pct = _pct_for(tiers, qty) if p["counting"] == "per_line" else order_pct
        if pct:
            amount = pct_of(price * qty, pct)
            if amount > 0:
                out.append((f"bulk:{sku}", amount))
    return out


def _reference(p: Dict[str, Any], files: Dict[str, str]) -> Dict[str, str]:
    scoped = p["scope"] is not None
    per_order = p["counting"] == "per_order"
    cat_param = ", categories: Optional[Iterable[str]] = None" if scoped else ""
    cat_init = ("        self.categories = (frozenset(c.strip().lower() for c in categories)\n"
                "                           if categories is not None else None)\n") if scoped else ""
    eligible = ("[line for line in context.cart.lines\n"
                "                    if self.categories is None or line.category in self.categories]") if scoped \
        else "context.cart.lines"
    if per_order:
        body = f'''        lines = {eligible}
        percent = self.percent_for(sum(line.quantity for line in lines))
        if percent is None:
            return []
        found = []
        for line in lines:
            amount = percent_of(line.line_total, percent)
            if amount > 0:
                found.append(Adjustment(f"bulk:{{line.sku}}", f"Bulk discount {{percent}}% ({{line.quantity}} x {{line.sku}})",
                                        amount))
        return found
'''
        count_doc = "The tier is chosen by the total quantity of eligible items in the order and applied to every eligible line."
    else:
        body = f'''        found = []
        for line in {eligible}:
            percent = self.percent_for(line.quantity)
            if percent is None:
                continue
            amount = percent_of(line.line_total, percent)
            if amount > 0:
                found.append(Adjustment(f"bulk:{{line.sku}}", f"Bulk discount {{percent}}% ({{line.quantity}} x {{line.sku}})",
                                        amount))
        return found
'''
        count_doc = "Each line's own quantity chooses its tier; lines never add up."
    cls = f'''


class BulkDiscountRule:
    """Quantity discounts: ``tiers`` maps a minimum quantity to a percentage off.

    Only the highest tier reached applies (tiers are not cumulative). {count_doc}
    """

    def __init__(self, tiers: Mapping[int, Number]{cat_param}) -> None:
        table: List[Tuple[int, Decimal]] = []
        for min_quantity, percent in sorted(tiers.items()):
            if isinstance(min_quantity, bool) or not isinstance(min_quantity, int) or min_quantity < 1:
                raise ValidationError(f"tier quantities must be positive integers, got {{min_quantity!r}}")
            value = to_decimal(percent)
            if not Decimal(0) < value <= Decimal(100):
                raise ValidationError(f"tier percentages must be in (0, 100], got {{value}}")
            table.append((min_quantity, value))
        if not table:
            raise ValidationError("at least one bulk tier is required")
        self.tiers = table
{cat_init}
    def percent_for(self, quantity: int) -> Optional[Decimal]:
        """The percentage of the highest tier ``quantity`` reaches, or ``None``."""
        best = None
        for min_quantity, percent in self.tiers:
            if quantity >= min_quantity:
                best = percent
        return best

    def adjustments(self, context: PricingContext) -> List[Adjustment]:
{body}'''
    pricing = files["shopcart/pricing.py"]
    typing_extra = "Iterable, List, Mapping, Optional, Protocol, Sequence, Tuple" if scoped \
        else "List, Mapping, Optional, Protocol, Sequence, Tuple"
    pricing = replace_once(pricing, "from typing import List, Optional, Protocol, Sequence, Tuple\n",
                           f"from typing import {typing_extra}\n", where="pricing.py")
    pricing = replace_once(pricing, "from .money import allocate, percent_of, quantize, sum_money\n",
                           "from .errors import ValidationError\n"
                           "from .money import Number, allocate, percent_of, quantize, sum_money, to_decimal\n",
                           where="pricing.py")
    anchor = "def taxable_lines(cart: Cart, discount_total: Decimal) -> List[TaxableLine]:\n"
    pricing = replace_once(pricing, anchor, cls.lstrip("\n") + "\n\n" + anchor, where="pricing.py")
    init = files["shopcart/__init__.py"]
    init = replace_once(init, "from .pricing import Adjustment, PricingContext,",
                        "from .pricing import Adjustment, BulkDiscountRule, PricingContext,", where="__init__")
    init = replace_once(init, '"Adjustment", "Cart",', '"Adjustment", "BulkDiscountRule", "Cart",', where="__init__")
    return {"shopcart/pricing.py": pricing, "shopcart/__init__.py": init}


TEST_HEADER = '''
"""Hidden acceptance tests: tiered bulk discounts (test_acN_* checks criterion N)."""
from decimal import Decimal

import pytest

from shopcart.cart import Cart
from shopcart.catalog import Product
from shopcart.errors import ValidationError
from shopcart.pricing import PricingEngine
from shopcart.shipping import FlatRateShipping
from shopcart.tax import NoTax

TIERS = __TIERS__


def _rule(tiers=TIERS):
    from shopcart.pricing import BulkDiscountRule
    return BulkDiscountRule(tiers__CATS__)


def _quote(clock, cart):
    return PricingEngine(NoTax(), FlatRateShipping("0.00"), clock, rules=[_rule()]).quote(cart)


def _summary(quote):
    return [(a.source, a.amount) for a in quote.adjustments]
'''


def _expect(p: Dict[str, Any], lines: Sequence[Tuple[str, Decimal, int, str]]) -> str:
    return "[" + ", ".join(f'("{s}", Decimal("{money_text(a)}"))' for s, a in oracle(p, lines)) + "]"


def _criteria(p: Dict[str, Any]) -> List[Criterion]:
    tiers = TIER_TABLES[p["tiers"]]
    sku, price, extra = ELIGIBLE[p["scope"]]
    cat = p["scope"] or "kitchen"
    low_qty, low_pct = tiers[0]
    high_qty, high_pct = tiers[-1]
    table = ", ".join(f"{q}+ items: {pct}% off" for q, pct in tiers)
    crit: List[Criterion] = []
    lines = [(sku, price, low_qty, cat)]
    crit.append(Criterion(
        f"Given the tier table ({table}), when a cart line of {sku} reaches the lowest tier ({low_qty} units), then "
        f"the quote contains an adjustment with source `bulk:{sku}` worth {low_pct}% of that line "
        f"(${money_text(pct_of(price * low_qty, low_pct))}).",
        [TestCase("lowest_tier_applies", _fill('''
            cart = Cart(catalog)
            cart.add("__SKU__", __Q__)
            assert _summary(_quote(clock, cart)) == __EXP__
            ''', SKU=sku, Q=str(low_qty), EXP=_expect(p, lines)), args="clock, catalog")], key="tier"))
    big = high_qty + 1
    crit.append(Criterion(
        f"Given the same table, when a line reaches several tiers ({big} units), then only the highest tier reached "
        f"applies ({high_pct}%, not the sum of the tiers), giving "
        f"${money_text(pct_of(price * big, high_pct))}.",
        [TestCase("highest_tier_only", _fill('''
            cart = Cart(catalog)
            cart.add("__SKU__", __Q__)
            assert _summary(_quote(clock, cart)) == __EXP__
            ''', SKU=sku, Q=str(big), EXP=_expect(p, [(sku, price, big, cat)])), args="clock, catalog")],
        key="highest"))
    crit.append(Criterion(
        f"Given a cart whose eligible quantity is below the lowest tier ({low_qty - 1} units), when it is priced, then "
        f"no bulk adjustment is produced.",
        [TestCase("below_lowest_tier_no_discount", _fill('''
            cart = Cart(catalog)
            cart.add("__SKU__", __Q__)
            assert _quote(clock, cart).adjustments == ()
            ''', SKU=sku, Q=str(low_qty - 1)) if low_qty > 1 else "pass", args="clock, catalog")], key="below"))
    if p["scope"]:
        other = [("BOOK-PY", Decimal("39.00"), high_qty, "books")]
        crit.append(Criterion(
            f"Given bulk discounts apply only to the '{p['scope']}' category (`categories=['{p['scope']}']`), when a "
            f"cart holds {high_qty} units of a book, then that line gets no bulk discount.",
            [TestCase("other_categories_are_not_eligible", _fill('''
                cart = Cart(catalog)
                cart.add("BOOK-PY", __Q__)
                assert _summary(_quote(clock, cart)) == __EXP__
                ''', Q=str(high_qty), EXP=_expect(p, other)), args="clock, catalog")], key="scope"))
    else:
        other = [("BOOK-PY", Decimal("39.00"), high_qty, "books")]
        crit.append(Criterion(
            f"Given bulk discounts apply to every category, when a cart holds {high_qty} units of a book, then that "
            f"line is discounted too (${money_text(oracle(p, other)[0][1])}).",
            [TestCase("every_category_is_eligible", _fill('''
                cart = Cart(catalog)
                cart.add("BOOK-PY", __Q__)
                assert _summary(_quote(clock, cart)) == __EXP__
                ''', Q=str(high_qty), EXP=_expect(p, other)), args="clock, catalog")], key="scope"))
    split = max(1, low_qty - 1)
    rest = max(1, low_qty - split)
    esku, ename, eprice, ecat = extra
    mixed = [(sku, price, split, cat), (esku, eprice, rest, ecat)]
    if p["counting"] == "per_line":
        text = (f"Given quantities count per line, when a cart holds {split} x {sku} and {rest} x {esku} (together "
                f"{split + rest} eligible units, but no single line at {low_qty}), then no bulk discount applies.")
    else:
        text = (f"Given quantities count across the order, when a cart holds {split} x {sku} and {rest} x {esku} "
                f"(together {split + rest} eligible units), then the tier for {split + rest} units applies to both "
                f"lines, one adjustment per line in cart order.")
    crit.append(Criterion(text, [TestCase("quantity_counting", _fill('''
            catalog.add(Product("__ESKU__", "__ENAME__", Decimal("__EPRICE__"), "__ECAT__", 300))
            cart = Cart(catalog)
            cart.add("__SKU__", __A__)
            cart.add("__ESKU__", __B__)
            assert _summary(_quote(clock, cart)) == __EXP__
            ''', ESKU=esku, ENAME=ename, EPRICE=money_text(eprice), ECAT=ecat, SKU=sku, A=str(split), B=str(rest),
                                                  EXP=_expect(p, mixed)), args="clock, catalog")], key="counting"))
    crit.append(Criterion(
        "Given an invalid tier table (empty, a minimum quantity below 1, or a percentage outside (0, 100]), when "
        "`BulkDiscountRule` is created, then `ValidationError` is raised.",
        [TestCase("invalid_tiers_are_rejected", '''
            for bad in ({}, {0: 5}, {5: 0}, {5: 120}):
                with pytest.raises(ValidationError):
                    _rule(bad)
            ''')], key="validation"))
    return crit


def render(params: Dict[str, Any], files: Dict[str, str]) -> FeatureSpec:
    p = normalise_params(params)
    tiers = TIER_TABLES[p["tiers"]]
    table = ", ".join(f"{q}+ items: {pct}% off" for q, pct in tiers)
    scoped = p["scope"] is not None
    cat_sig = ", categories: Optional[Iterable[str]] = None" if scoped else ""
    api = f'''
# shopcart/pricing.py
class BulkDiscountRule:      # a PricingRule
    def __init__(self, tiers: Mapping[int, Number]{cat_sig}) -> None   # {{min_quantity: percent}}
    def adjustments(self, context: PricingContext) -> List[Adjustment]  # one "bulk:<SKU>" adjustment per line
'''
    scope_text = f"only '{p['scope']}' products qualify" if scoped else "every product qualifies"
    count_text = ("each cart line's own quantity decides its tier" if p["counting"] == "per_line"
                  else "the total quantity of qualifying items in the order decides the tier")
    summary = (f"As the merchandising lead I want quantity discounts ({table}) so that wholesale and office buyers "
               f"order more. {scope_text[0].upper() + scope_text[1:]}; {count_text}. Each discounted line appears as "
               f"its own pricing adjustment so the receipt can itemise it.")
    cats = f", categories=[\"{p['scope']}\"]" if scoped else ""
    tiers_src = "{" + ", ".join(f"{q}: Decimal(\"{pct}\")" for q, pct in tiers) + "}"
    return FeatureSpec(
        title=f"Tiered bulk discounts ({table})",
        summary=summary,
        criteria=_criteria(p),
        api=api,
        reference=_reference(p, files),
        test_header=_fill(TEST_HEADER, TIERS=tiers_src, CATS=cats),
        notes=["Each line's discount is its percentage of the line total, rounded half-up to cents.",
               "Adjustments appear in cart line order."],
        tags=["pricing", "promotions"],
        knobs=dict(p),
        entrypoint="shopcart/pricing.py",
    )
