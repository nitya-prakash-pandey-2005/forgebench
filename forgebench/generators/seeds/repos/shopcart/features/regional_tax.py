"""Feature pack: region-based sales tax for ShopCart.

The shop starts selling outside its home state: tax depends on the customer's
region. Knobs: the rate table, country-prefix fallback (``US-TX`` -> ``US``),
what happens for unknown regions, and tax-exempt customers.

Original code, MIT licence, ForgeBench contributors.
"""
from __future__ import annotations

import random
import textwrap
from decimal import Decimal
from typing import Any, Dict, List, Optional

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

NAME = "regional_tax"
TITLE = "Region-based sales tax"
REPO = "shopcart"
DOMAIN = "e-commerce"

TABLES = {
    "A": {"US-CA": "7.25", "US-NY": "8.875", "US": "5.00", "DE": "19.00"},
    "B": {"US-CA": "8.00", "US-NY": "6.50", "US": "4.00", "DE": "16.00"},
}
PARAM_SPACE: Dict[str, List[Any]] = {
    "table": ["A", "B"],
    "prefix_fallback": [True, False],
    "unknown": ["zero", "flat10", "error"],
    "exempt_customers": [False, True],
}
TAXABLE = Decimal("100.00")


def sample_params(rng: random.Random) -> Dict[str, Any]:
    return {knob: rng.choice(values) for knob, values in sorted(PARAM_SPACE.items())}


def normalise_params(params: Dict[str, Any]) -> Dict[str, Any]:
    p = {"table": "A", "prefix_fallback": True, "unknown": "zero", "exempt_customers": False}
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


def _default(p: Dict[str, Any]) -> Optional[str]:
    return {"zero": "0", "flat10": "10", "error": None}[p["unknown"]]


def _rate(p: Dict[str, Any], region: str) -> Optional[Decimal]:
    table = TABLES[p["table"]]
    if region in table:
        return Decimal(table[region])
    if p["prefix_fallback"] and "-" in region and region.split("-")[0] in table:
        return Decimal(table[region.split("-")[0]])
    default = _default(p)
    return Decimal(default) if default is not None else None


def _reference(p: Dict[str, Any], files: Dict[str, str]) -> Dict[str, str]:
    has_default = p["unknown"] != "error"
    default_sig = ", default_rate: Optional[Number] = None" if has_default else ""
    default_init = ("        self.default_rate = _rate(default_rate) if default_rate is not None else None\n"
                    if has_default else "")
    prefix = ('''        country = key.split("-", 1)[0]
        if "-" in key and country in self.rates:
            return self.rates[country]
''' if p["prefix_fallback"] else "")
    fallback = ('''        if self.default_rate is not None:
            return self.default_rate
''' if has_default else "")
    exempt = ('''        if customer is not None and getattr(customer, "tax_exempt", False):
            return ZERO
''' if p["exempt_customers"] else "")
    cls = f'''


def _rate(value: Number) -> Decimal:
    rate = to_decimal(value)
    if rate < 0 or rate > 100:
        raise ValidationError(f"tax rate must be between 0 and 100, got {{rate}}")
    return rate


class RegionalTax:
    """A rate per region code (``US-CA``, ``DE``); guests are taxed as ``guest_region``."""

    def __init__(self, rates: Mapping[str, Number], guest_region: str{default_sig},
                 exempt_categories: Iterable[str] = ()) -> None:
        self.rates: Dict[str, Decimal] = {{}}
        for region, rate in rates.items():
            key = str(region).strip().upper()
            if not key:
                raise ValidationError("region code is required")
            self.rates[key] = _rate(rate)
        self.guest_region = str(guest_region).strip().upper()
{default_init}        self.exempt_categories = frozenset(category.strip().lower() for category in exempt_categories)

    def rate_for(self, region: str) -> Decimal:
        key = str(region).strip().upper()
        if key in self.rates:
            return self.rates[key]
{prefix}{fallback}        raise ValidationError(f"no tax rate for region {{key}}")

    def tax(self, lines: Sequence[TaxableLine], customer: Optional["Customer"] = None) -> Decimal:
{exempt}        rate = self.rate_for(customer.region if customer is not None else self.guest_region)
        taxable = sum_money(line.amount for line in lines if line.category not in self.exempt_categories)
        return percent_of(taxable, rate)
'''
    tax = files["shopcart/tax.py"]
    tax = replace_once(tax, "from typing import TYPE_CHECKING, Iterable, Optional, Protocol, Sequence\n",
                       "from typing import TYPE_CHECKING, Dict, Iterable, Mapping, Optional, Protocol, Sequence\n",
                       where="tax.py")
    tax = tax.rstrip("\n") + cls
    ref = {"shopcart/tax.py": tax}
    if p["exempt_customers"]:
        customers = files["shopcart/customers.py"]
        customers = insert_after(customers, "    lifetime_spend: Decimal = ZERO\n", "    tax_exempt: bool = False\n",
                                 where="customers.py")
        customers = insert_after(customers, "        self.lifetime_spend = quantize(self.lifetime_spend)\n",
                                 "        self.tax_exempt = bool(self.tax_exempt)\n", where="customers.py")
        ref["shopcart/customers.py"] = customers
    init = files["shopcart/__init__.py"]
    init = replace_once(init, "from .tax import FlatTax, NoTax\n", "from .tax import FlatTax, NoTax, RegionalTax\n",
                        where="__init__")
    init = replace_once(init, '"Quote", ', '"Quote", "RegionalTax", ', where="__init__")
    ref["shopcart/__init__.py"] = init
    return ref


TEST_HEADER = '''
"""Hidden acceptance tests: region-based sales tax (test_acN_* checks criterion N)."""
from decimal import Decimal

import pytest

from shopcart.cart import Cart
from shopcart.customers import Customer
from shopcart.errors import ValidationError
from shopcart.pricing import PricingEngine
from shopcart.shipping import FlatRateShipping
from shopcart.tax import TaxableLine

RATES = __RATES__
LINES = [TaxableLine("TSHIRT-RED", "apparel", Decimal("100.00")), TaxableLine("COFFEE-1KG", "grocery", Decimal("24.00"))]


def _policy(**overrides):
    from shopcart.tax import RegionalTax
    kwargs = dict(guest_region="US-CA", exempt_categories=["grocery"]__DEFAULT__)
    kwargs.update(overrides)
    return RegionalTax(RATES, **kwargs)
'''


def _criteria(p: Dict[str, Any]) -> List[Criterion]:
    table = TABLES[p["table"]]
    crit: List[Criterion] = []
    ny = pct_of(TAXABLE, table["US-NY"])
    ca = pct_of(TAXABLE, table["US-CA"])
    crit.append(Criterion(
        f"Given `RegionalTax(rates, guest_region='US-CA', exempt_categories=['grocery'])` with US-NY at "
        f"{table['US-NY']}%, when a US-NY customer is taxed on $100.00 of apparel and $24.00 of grocery, then the tax "
        f"is ${money_text(ny)} (grocery stays exempt); region codes in the table are matched case-insensitively.",
        [TestCase("customer_region_rate", _fill('''
            assert _policy().tax(LINES, customers.get("bob")) == Decimal("__NY__")
            from shopcart.tax import RegionalTax
            lower = RegionalTax({k.lower(): v for k, v in RATES.items()}, guest_region="us-ca",
                                exempt_categories=["grocery"]__DEFAULT__)
            assert lower.tax(LINES, customers.get("bob")) == Decimal("__NY__")
            ''', NY=money_text(ny), DEFAULT=_default_kw(p)), args="customers")], key="region"))
    crit.append(Criterion(
        f"Given a guest checkout (no customer), when tax is computed, then the guest region's rate applies "
        f"(US-CA, {table['US-CA']}%: ${money_text(ca)} on the same lines), also through `PricingEngine`.",
        [TestCase("guests_use_the_guest_region", _fill('''
            assert _policy().tax(LINES) == Decimal("__CA__")
            cart = Cart(catalog)
            cart.add("TSHIRT-RED", 5)
            quote = PricingEngine(_policy(), FlatRateShipping("0.00"), clock).quote(cart)
            assert quote.tax == Decimal("__CART__")
            ''', CA=money_text(ca), CART=money_text(pct_of(Decimal("99.95"), table["US-CA"]))),
            args="clock, catalog")], key="guest"))
    tx = _rate(p, "US-TX")
    if p["prefix_fallback"]:
        text = (f"Given a customer in US-TX (not in the table), when tax is computed, then the country rate `US` "
                f"({table['US']}%) applies: ${money_text(pct_of(TAXABLE, tx))}.")
        body = _fill('''
            assert _policy().tax(LINES, customers.get("carol")) == Decimal("__TX__")
            ''', TX=money_text(pct_of(TAXABLE, tx)))
    elif tx is not None:
        text = (f"Given a customer in US-TX (not in the table), when tax is computed, then the country entry `US` is "
                f"NOT used (no prefix fallback) and the default rate applies: ${money_text(pct_of(TAXABLE, tx))}.")
        body = _fill('''
            assert _policy().tax(LINES, customers.get("carol")) == Decimal("__TX__")
            ''', TX=money_text(pct_of(TAXABLE, tx)))
    else:
        text = ("Given a customer in US-TX (not in the table), when tax is computed, then the country entry `US` is "
                "NOT used (no prefix fallback): the region is unknown and `ValidationError` is raised.")
        body = '''
            with pytest.raises(ValidationError):
                _policy().tax(LINES, customers.get("carol"))
            '''
    crit.append(Criterion(text, [TestCase("subregion_lookup", body, args="customers")], key="prefix"))
    fr = _rate(p, "FR")
    if fr is not None:
        text = (f"Given a customer in a region with no entry at all (FR), when tax is computed, then "
                f"`RegionalTax(..., default_rate='{_default(p)}')` applies the default rate "
                f"(${money_text(pct_of(TAXABLE, fr))} here); without a default rate `ValidationError` "
                f"('no tax rate') is raised.")
        body = _fill('''
            pierre = Customer("pierre", "Pierre", "pierre@example.com", region="FR")
            assert _policy().tax(LINES, pierre) == Decimal("__FR__")
            with pytest.raises(ValidationError, match="no tax rate"):
                _policy(default_rate=None).tax(LINES, pierre)
            ''', FR=money_text(pct_of(TAXABLE, fr)))
    else:
        text = ("Given a customer in a region with no entry at all (FR), when tax is computed, then `ValidationError` "
                "with 'no tax rate' in the message is raised (the shop must not guess a rate).")
        body = '''
            pierre = Customer("pierre", "Pierre", "pierre@example.com", region="FR")
            with pytest.raises(ValidationError, match="no tax rate"):
                _policy().tax(LINES, pierre)
            '''
    crit.append(Criterion(text, [TestCase("unknown_region", body)], key="unknown"))
    if p["exempt_customers"]:
        crit.append(Criterion(
            "Given a customer registered with `Customer(..., tax_exempt=True)` (e.g. a charity), when tax is "
            "computed, then it is $0.00 whatever the region; customers are not exempt by default.",
            [TestCase("tax_exempt_customers_pay_no_tax", '''
                charity = Customer("aid", "Aid Org", "aid@example.org", region="US-NY", tax_exempt=True)
                assert _policy().tax(LINES, charity) == Decimal("0.00")
                assert customers.get("bob").tax_exempt is False
                assert _policy().tax(LINES, customers.get("bob")) > Decimal("0.00")
                ''', args="customers")], key="exempt"))
    crit.append(Criterion(
        "Given a rate below 0 or above 100 in the table, when `RegionalTax` is created, then `ValidationError` is "
        "raised.",
        [TestCase("invalid_rates_are_rejected", '''
            from shopcart.tax import RegionalTax
            for bad in ("-1", "100.01"):
                with pytest.raises(ValidationError):
                    RegionalTax({"US-CA": bad}, guest_region="US-CA")
            ''')], key="validation"))
    return crit


def _default_kw(p: Dict[str, Any]) -> str:
    return f', default_rate="{_default(p)}"' if _default(p) is not None else ""


def render(params: Dict[str, Any], files: Dict[str, str]) -> FeatureSpec:
    p = normalise_params(params)
    table = TABLES[p["table"]]
    default_sig = ", default_rate: Optional[Number] = None" if p["unknown"] != "error" else ""
    api = f'''
# shopcart/tax.py
class RegionalTax:           # a TaxPolicy
    def __init__(self, rates: Mapping[str, Number], guest_region: str{default_sig},
                 exempt_categories: Iterable[str] = ()) -> None
    def rate_for(self, region: str) -> Decimal
    def tax(self, lines: Sequence[TaxableLine], customer: Optional[Customer] = None) -> Decimal
''' + ("\n# shopcart/customers.py\nCustomer(..., tax_exempt: bool = False)\n" if p["exempt_customers"] else "")
    rates = ", ".join(f"{k} {v}%" for k, v in table.items())
    unknown = {"zero": "regions without an entry use a configurable default rate (0% for this shop)",
               "flat10": "regions without an entry use a configurable default rate (10% for this shop)",
               "error": "regions without an entry are rejected"}[p["unknown"]]
    summary = (f"As the finance lead I need sales tax by customer region ({rates}) now that we ship beyond our home "
               f"state. Guests are taxed at the home region (US-CA); "
               + ("sub-regions fall back to their country rate; " if p["prefix_fallback"] else
                  "only exact region entries count (no country fallback); ")
               + unknown + "." + (" Registered charities are tax-exempt." if p["exempt_customers"] else ""))
    rates_src = "{" + ", ".join(f'"{k}": "{v}"' for k, v in table.items()) + "}"
    return FeatureSpec(
        title=f"Region-based sales tax (table {p['table']})",
        summary=summary,
        criteria=_criteria(p),
        api=api,
        reference=_reference(p, files),
        test_header=_fill(TEST_HEADER, RATES=rates_src, DEFAULT=_default_kw(p)),
        notes=["Tax is a percentage of the taxable line amounts, rounded half-up to cents once per order."],
        tags=["tax", "pricing"],
        knobs=dict(p),
        entrypoint="shopcart/tax.py",
    )
