"""Feature pack: discount codes for ShopCart (the organisers' worked example).

"A shopping app must add discount codes": the marketing team creates codes,
customers apply one to their cart, the pricing pipeline turns it into an
adjustment, and placing an order redeems it.

Semantic knobs (``PARAM_SPACE``) change the requirements, the reference and the
hidden tests together:

* ``kind``             percent-off or fixed-amount-off codes
* ``percent`` / ``amount``  the size of the launch code
* ``min_spend``        minimum cart subtotal (checked on apply and at pricing time)
* ``expiry``           last valid moment, read from the injectable clock
* ``usage_limit``      ``None`` (unlimited), ``1`` (single use) or ``3``
* ``stacking``         ``stack`` with member tier discounts, or ``exclusive`` (best of)
* ``case_insensitive`` whether ``spring20`` matches ``SPRING20``

Original code, MIT licence, ForgeBench contributors.
"""
from __future__ import annotations

import random
import textwrap
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List

from forgebench.generators.repo_feature import (
    Criterion,
    FeatureSpec,
    FeatureTemplateError,
    TestCase,
    insert_after,
    insert_before,
    money_text,
    pct_of,
    q,
    replace_once,
)

NAME = "discount_codes"
TITLE = "Discount codes"
REPO = "shopcart"
DOMAIN = "e-commerce"

WORDS = ["SPRING", "WELCOME", "FLASH", "HOLIDAY", "THANKS", "SUMMER"]

PARAM_SPACE: Dict[str, List[Any]] = {
    "kind": ["percent", "fixed"],
    "percent": [10, 15, 20, 25],
    "amount": ["5.00", "10.00", "15.00"],
    "min_spend": [None, "50.00", "75.00", "100.00"],
    "expiry": [None, "2026-03-15T12:00", "2026-03-31T23:59", "2026-04-30T23:59"],
    "usage_limit": [None, 1, 3],
    "stacking": ["stack", "exclusive"],
    "case_insensitive": [True, False],
}

#: The showcase configuration used for the first task of ``generate()``.
CANONICAL_PARAMS: Dict[str, Any] = {
    "word": "SPRING", "kind": "percent", "percent": 20, "amount": None, "min_spend": "50.00",
    "expiry": "2026-03-31T23:59", "usage_limit": 1, "stacking": "stack", "case_insensitive": True,
}

BASE_SUBTOTAL = Decimal("167.00")       # 2 x BOOK-PY (39.00) + 1 x HEADPHONES (89.00)
GOLD_PERCENT = Decimal("5")
MUG_PRICE = Decimal("12.50")


def sample_params(rng: random.Random) -> Dict[str, Any]:
    return {
        "word": rng.choice(WORDS),
        "kind": rng.choice(PARAM_SPACE["kind"]),
        "percent": rng.choice(PARAM_SPACE["percent"]),
        "amount": rng.choice(PARAM_SPACE["amount"]),
        "min_spend": rng.choice(PARAM_SPACE["min_spend"]),
        "expiry": rng.choice(PARAM_SPACE["expiry"]),
        "usage_limit": rng.choice(PARAM_SPACE["usage_limit"]),
        "stacking": rng.choice(PARAM_SPACE["stacking"]),
        "case_insensitive": rng.choice(PARAM_SPACE["case_insensitive"]),
    }


def normalise_params(params: Dict[str, Any]) -> Dict[str, Any]:
    p = dict(params)
    p.setdefault("word", "SPRING")
    p.setdefault("kind", "percent")
    p.setdefault("min_spend", None)
    p.setdefault("expiry", None)
    p.setdefault("usage_limit", None)
    p.setdefault("stacking", "stack")
    p.setdefault("case_insensitive", True)
    if p["word"] not in WORDS:
        raise FeatureTemplateError(f"word must be one of {WORDS}")
    for knob in ("kind", "min_spend", "expiry", "usage_limit", "stacking", "case_insensitive"):
        if p[knob] not in PARAM_SPACE[knob]:
            raise FeatureTemplateError(f"{knob}={p[knob]!r} not in {PARAM_SPACE[knob]}")
    if p["kind"] == "percent":
        p["percent"] = int(p.get("percent") or 20)
        if p["percent"] not in PARAM_SPACE["percent"]:
            raise FeatureTemplateError(f"percent must be one of {PARAM_SPACE['percent']}")
        p["amount"] = None
    else:
        p["amount"] = money_text(p.get("amount") or "10.00")
        if p["amount"] not in PARAM_SPACE["amount"]:
            raise FeatureTemplateError(f"amount must be one of {PARAM_SPACE['amount']}")
        p["percent"] = None
    return p


# ----------------------------------------------------------------- helpers

def _code(p: Dict[str, Any]) -> str:
    if p["kind"] == "percent":
        return f"{p['word']}{p['percent']}"
    return f"{p['word']}{int(Decimal(p['amount']))}OFF"


def _label(p: Dict[str, Any]) -> str:
    return f"{p['percent']}% off" if p["kind"] == "percent" else f"${p['amount']} off"


def _discount(p: Dict[str, Any], subtotal: Decimal) -> Decimal:
    if p["kind"] == "percent":
        return pct_of(subtotal, p["percent"])
    return min(Decimal(p["amount"]), q(subtotal))


def _expiry(p: Dict[str, Any]) -> datetime:
    return datetime.strptime(p["expiry"], "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)


def _utc(moment: datetime) -> str:
    return f"utc({moment.year}, {moment.month}, {moment.day}, {moment.hour}, {moment.minute})"


def _definition_kwargs(p: Dict[str, Any]) -> str:
    """Source of the keyword arguments that define the launch code in the hidden tests."""
    parts = [f'percent=Decimal("{p["percent"]}")' if p["kind"] == "percent" else f'amount=Decimal("{p["amount"]}")']
    if p["min_spend"]:
        parts.append(f'min_spend=Decimal("{p["min_spend"]}")')
    if p["expiry"]:
        parts.append(f"expires_at={_utc(_expiry(p))}")
    if p["usage_limit"]:
        parts.append(f"usage_limit={p['usage_limit']}")
    return ", ".join(parts)


def _value_kwarg(p: Dict[str, Any], small: bool = False) -> str:
    if p["kind"] == "percent":
        return 'percent=Decimal("5")' if small else f'percent=Decimal("{p["percent"]}")'
    return 'amount=Decimal("3.00")' if small else f'amount=Decimal("{p["amount"]}")'


def _fill(template: str, **values: str) -> str:
    text = textwrap.dedent(template)
    for key, value in values.items():
        text = text.replace(f"__{key}__", value)
    return text


# ------------------------------------------------------------- reference

def _discounts_module(p: Dict[str, Any]) -> str:
    insensitive = p["case_insensitive"]
    percent = p["kind"] == "percent"
    fields = ["    code: str"]
    fields.append("    percent: Decimal" if percent else "    amount: Decimal")
    if p["min_spend"]:
        fields.append("    min_spend: Optional[Decimal] = None")
    if p["expiry"]:
        fields.append("    expires_at: Optional[datetime] = None")
    if p["usage_limit"]:
        fields.append("    usage_limit: Optional[int] = None")
    fields.append("    times_used: int = 0")

    post = ["        self.code = normalise_code(self.code)",
            "        if not CODE_PATTERN.match(self.code):",
            "            raise ValidationError(f\"invalid discount code: {self.code!r}\")"]
    if percent:
        post += ["        self.percent = to_decimal(self.percent)",
                 "        if not Decimal(0) < self.percent <= Decimal(100):",
                 "            raise ValidationError(f\"percent must be in (0, 100], got {self.percent}\")"]
    else:
        post += ["        self.amount = quantize(self.amount)",
                 "        if self.amount <= 0:",
                 "            raise ValidationError(f\"amount must be positive, got {self.amount}\")"]
    if p["min_spend"]:
        post += ["        if self.min_spend is not None:",
                 "            self.min_spend = quantize(self.min_spend)",
                 "            if self.min_spend < 0:",
                 "                raise ValidationError(\"minimum spend must not be negative\")"]
    if p["expiry"]:
        post += ["        if self.expires_at is not None and self.expires_at.tzinfo is None:",
                 "            raise ValidationError(\"expires_at must be timezone-aware\")"]
    if p["usage_limit"]:
        post += ["        if self.usage_limit is not None and (isinstance(self.usage_limit, bool)",
                 "                                             or not isinstance(self.usage_limit, int)",
                 "                                             or self.usage_limit < 1):",
                 "            raise ValidationError(f\"usage_limit must be a positive integer, got {self.usage_limit!r}\")"]

    if percent:
        amount_fn = ["    def discount_for(self, subtotal: Number) -> Decimal:",
                     "        \"\"\"Percent of the subtotal (before any other discount), in cents.\"\"\"",
                     "        return percent_of(subtotal, self.percent)",
                     "",
                     "    @property",
                     "    def label(self) -> str:",
                     "        return f\"{self.percent.normalize():f}% off\""]
    else:
        amount_fn = ["    def discount_for(self, subtotal: Number) -> Decimal:",
                     "        \"\"\"The fixed amount, but never more than the subtotal.\"\"\"",
                     "        return min(self.amount, quantize(subtotal))",
                     "",
                     "    @property",
                     "    def label(self) -> str:",
                     "        return f\"${self.amount} off\""]

    checks: List[str] = []
    if p["expiry"]:
        checks += ["        if found.expires_at is not None and moment > found.expires_at:",
                   "            raise DiscountCodeError(",
                   "                f\"discount code {found.code} expired on {found.expires_at:%Y-%m-%d %H:%M} UTC\")"]
    if p["usage_limit"]:
        checks += ["        if found.usage_limit is not None and found.times_used >= found.usage_limit:",
                   "            raise DiscountCodeError(f\"discount code {found.code} has been used up\")"]
    if p["min_spend"]:
        checks += ["        if found.min_spend is not None and quantize(subtotal) < found.min_spend:",
                   "            raise DiscountCodeError(",
                   "                f\"discount code {found.code} needs a minimum spend of {found.min_spend}\")"]
    if not checks:
        checks = ["        del moment, subtotal  # this shop's codes have no further conditions"]

    adjustment_kw = ", combinable=False" if p["stacking"] == "exclusive" else ""
    normalise_body = "str(code).strip().upper()" if insensitive else "str(code).strip()"
    pattern = "^[A-Z0-9]{3,20}$" if insensitive else "^[A-Za-z0-9]{3,20}$"
    case_doc = ("Codes are case-insensitive: they are stored upper-case and matched after\n"
                "upper-casing the customer's input.") if insensitive else (
                "Codes are case-sensitive: ``spring20`` and ``SPRING20`` are different codes.")
    imports = ["import re", "from dataclasses import dataclass"]
    if p["expiry"]:
        imports.append("from datetime import datetime")
    else:
        imports.append("from datetime import datetime  # noqa: F401 - used in type hints")
    module = _fill('''
        """Discount codes: definitions, the code book and the pricing rule.

        Marketing registers :class:`DiscountCode` objects in a :class:`DiscountCodeBook`;
        a customer applies one code to a cart with :meth:`DiscountCodeBook.apply`; the
        :class:`DiscountCodeRule` turns the applied code into a pricing adjustment
        (source ``code:<CODE>``) and :class:`shopcart.orders.OrderService` redeems it
        when an order is placed.

        __CASE_DOC__
        """
        from __future__ import annotations

        __IMPORTS__
        from decimal import Decimal
        from typing import Dict, List, Optional

        from .cart import Cart
        from .clock import Clock
        from .errors import DiscountCodeError, ValidationError
        from .money import Number, percent_of, quantize, to_decimal
        from .pricing import Adjustment, PricingContext

        CODE_PATTERN = re.compile(r"__PATTERN__")


        def normalise_code(code: str) -> str:
            """The canonical form of a code as typed by a customer."""
            return __NORMALISE__


        @dataclass
        class DiscountCode:
            """A promotional code."""

        __FIELDS__

            def __post_init__(self) -> None:
        __POST__

        __AMOUNT_FN__


        class DiscountCodeBook:
            """Every code the shop has issued, with its usage count."""

            def __init__(self, clock: Clock) -> None:
                self.clock = clock
                self._codes: Dict[str, DiscountCode] = {}

            def add(self, code: DiscountCode) -> DiscountCode:
                if code.code in self._codes:
                    raise ValidationError(f"duplicate discount code: {code.code}")
                self._codes[code.code] = code
                return code

            def get(self, code: str) -> DiscountCode:
                key = normalise_code(code)
                try:
                    return self._codes[key]
                except KeyError:
                    raise DiscountCodeError(f"unknown discount code: {key!r}") from None

            def check(self, code: str, subtotal: Number, now: Optional[datetime] = None) -> DiscountCode:
                """The code if it may be used now for ``subtotal``; else :class:`DiscountCodeError`."""
                found = self.get(code)
                moment = now if now is not None else self.clock.now()
        __CHECKS__
                return found

            def apply(self, cart: Cart, code: str) -> DiscountCode:
                """Attach ``code`` to ``cart`` (replacing any earlier code) after checking it."""
                found = self.check(code, cart.subtotal())
                cart.discount_code = found.code
                return found

            def redeem(self, code: str) -> DiscountCode:
                """Count one use of ``code`` (called when an order is placed)."""
                found = self.get(code)
                found.times_used += 1
                return found

            def codes(self) -> List[DiscountCode]:
                return [self._codes[key] for key in sorted(self._codes)]


        class DiscountCodeRule:
            """Pricing rule: the code applied to the cart, if it is still valid."""

            def __init__(self, book: DiscountCodeBook) -> None:
                self.book = book

            def adjustments(self, context: PricingContext) -> List[Adjustment]:
                code = getattr(context.cart, "discount_code", None)
                if not code:
                    return []
                subtotal = context.cart.subtotal()
                try:
                    found = self.book.check(code, subtotal, now=context.now)
                except DiscountCodeError:
                    return []
                amount = found.discount_for(subtotal)
                if amount <= 0:
                    return []
                return [Adjustment(f"code:{found.code}", f"Discount code {found.code} ({found.label})", amount__ADJ_KW__)]
        ''', CASE_DOC=case_doc, IMPORTS="\n".join(imports), PATTERN=pattern,
                   NORMALISE=normalise_body)
    module = module.replace("__FIELDS__", "\n".join(fields))
    module = module.replace("__POST__", "\n".join(post))
    module = module.replace("__AMOUNT_FN__", "\n".join(amount_fn))
    module = module.replace("__CHECKS__", "\n".join(checks))
    module = module.replace("__ADJ_KW__", adjustment_kw)
    return module.lstrip("\n")


def _reference(p: Dict[str, Any], files: Dict[str, str]) -> Dict[str, str]:
    ref: Dict[str, str] = {"shopcart/discounts.py": _discounts_module(p)}

    errors = files["shopcart/errors.py"]
    errors = errors.rstrip("\n") + textwrap.dedent('''


        class DiscountCodeError(ShopCartError):
            """A discount code is unknown, expired, used up or not applicable to the cart."""
        ''')
    ref["shopcart/errors.py"] = errors

    cart = files["shopcart/cart.py"]
    cart = insert_after(cart, "        self._lines: Dict[str, LineItem] = {}\n",
                        "        self.discount_code: Optional[str] = None\n", where="cart.py")
    cart = replace_once(cart, "    def clear(self) -> None:\n        self._lines.clear()\n",
                        "    def clear(self) -> None:\n        self._lines.clear()\n        self.discount_code = None\n"
                        "\n    def remove_code(self) -> Optional[str]:\n"
                        "        \"\"\"Detach the applied discount code; returns it (``None`` if there was none).\"\"\"\n"
                        "        code, self.discount_code = self.discount_code, None\n"
                        "        return code\n", where="cart.py")
    ref["shopcart/cart.py"] = cart

    orders = files["shopcart/orders.py"]
    orders = insert_after(orders, "from .customers import CustomerDirectory\n",
                          "from .discounts import DiscountCodeBook\n", where="orders.py")
    orders = insert_after(orders, "    history: List[StatusChange] = field(default_factory=list)\n",
                          "    discount_code: Optional[str] = None\n", where="orders.py")
    orders = replace_once(orders, "                 ids: Optional[SequentialIds] = None) -> None:\n",
                          "                 ids: Optional[SequentialIds] = None,\n"
                          "                 discounts: Optional[DiscountCodeBook] = None) -> None:\n", where="orders.py")
    orders = insert_after(orders, "        self.ids = ids or SequentialIds(\"ORD\")\n",
                          "        self.discounts = discounts\n", where="orders.py")
    orders = insert_after(orders, "                      created_at=self.clock.now(), reservation_id=reservation.id)\n",
                          "        code = getattr(cart, \"discount_code\", None)\n"
                          "        if code and quote.adjustment(f\"code:{code}\") is not None:\n"
                          "            order.discount_code = code\n"
                          "            if self.discounts is not None:\n"
                          "                self.discounts.redeem(code)\n", where="orders.py")
    ref["shopcart/orders.py"] = orders

    if p["stacking"] == "exclusive":
        pricing = files["shopcart/pricing.py"]
        pricing = replace_once(pricing,
                               '    """A reduction of the order subtotal; ``amount`` is positive and in cents."""\n\n'
                               "    source: str\n    description: str\n    amount: Decimal\n",
                               '    """A reduction of the order subtotal; ``amount`` is positive and in cents.\n\n'
                               "    ``combinable=False`` marks a discount that cannot be combined with others:\n"
                               "    the engine then keeps whichever group is worth more to the customer.\n"
                               '    """\n\n'
                               "    source: str\n    description: str\n    amount: Decimal\n    combinable: bool = True\n",
                               where="pricing.py")
        pricing = replace_once(pricing, "                    found.append(adjustment)\n        return found\n",
                               "                    found.append(adjustment)\n"
                               "        exclusive = [adjustment for adjustment in found if not adjustment.combinable]\n"
                               "        if not exclusive:\n"
                               "            return found\n"
                               "        others = [adjustment for adjustment in found if adjustment.combinable]\n"
                               "        if sum_money(a.amount for a in others) > sum_money(a.amount for a in exclusive):\n"
                               "            return others\n"
                               "        return exclusive\n", where="pricing.py")
        ref["shopcart/pricing.py"] = pricing

    init = files["shopcart/__init__.py"]
    init = insert_after(init, "from .customers import Customer, CustomerDirectory, Tier\n",
                        "from .discounts import DiscountCode, DiscountCodeBook, DiscountCodeRule\n", where="__init__.py")
    init = insert_before(init, "    InvalidTransitionError,\n", "    DiscountCodeError,\n", where="__init__.py")
    init = replace_once(init, '"Customer", "CustomerDirectory", "FlatRateShipping",',
                        '"Customer", "CustomerDirectory", "DiscountCode",\n    "DiscountCodeBook", "DiscountCodeError", '
                        '"DiscountCodeRule", "FlatRateShipping",', where="__init__.py")
    ref["shopcart/__init__.py"] = init
    return ref


# ------------------------------------------------------------ hidden tests

TEST_HEADER = '''
"""Hidden acceptance tests: discount codes (test_acN_* checks acceptance criterion N)."""
from datetime import timedelta
from decimal import Decimal

import pytest

from shopcart.cart import Cart
from shopcart.catalog import Product
from shopcart.clock import utc
from shopcart.errors import ValidationError
from shopcart.orders import OrderService
from shopcart.pricing import PricingEngine, TierDiscountRule
from shopcart.shipping import FlatRateShipping
from shopcart.tax import FlatTax

CODE = "__CODE__"


def _api():
    from shopcart import discounts
    from shopcart.errors import DiscountCodeError
    return discounts, DiscountCodeError


def _launch_code(code=CODE):
    discounts, _ = _api()
    return discounts.DiscountCode(code, __DEF__)


def _book(clock, *extra):
    discounts, _ = _api()
    book = discounts.DiscountCodeBook(clock)
    book.add(_launch_code())
    for code in extra:
        book.add(code)
    return book


def _engine(clock, book):
    discounts, _ = _api()
    return PricingEngine(FlatTax("8.25", exempt_categories=["grocery"]), FlatRateShipping("5.00"), clock,
                         rules=[TierDiscountRule(), discounts.DiscountCodeRule(book)])


def _fill(cart):
    cart.add("BOOK-PY", 2)
    cart.add("HEADPHONES")
    return cart  # subtotal 167.00
'''


def _criteria(p: Dict[str, Any]) -> List[Criterion]:
    code = _code(p)
    label = _label(p)
    d = _discount(p, BASE_SUBTOTAL)
    discounted = BASE_SUBTOTAL - d
    tax = pct_of(discounted, "8.25")
    total = q(discounted + tax + Decimal("5.00"))
    crit: List[Criterion] = []

    # AC: apply + price
    ac1_text = (f"Given a guest cart with a subtotal of $167.00 and the registered code {code} ({label}), "
                f"when the customer applies it with `DiscountCodeBook.apply(cart, code)` and the cart is priced by a "
                f"`PricingEngine` that includes `DiscountCodeRule(book)`, then the quote contains one adjustment with "
                f"source `code:{code}` worth ${money_text(d)}, tax is charged on the discounted amount and the total "
                f"is ${money_text(total)}; `apply` returns the `DiscountCode` and sets `cart.discount_code` to `{code}`.")
    tests = [
        TestCase("applied_code_discounts_the_quote", _fill('''
            book = _book(clock)
            _fill(cart)
            applied = book.apply(cart, CODE)
            assert applied.code == CODE
            assert cart.discount_code == CODE
            quote = _engine(clock, book).quote(cart)
            adjustment = quote.adjustment("code:" + CODE)
            assert adjustment is not None
            assert adjustment.amount == Decimal("__D__")
            assert quote.discount_total == Decimal("__D__")
            assert quote.tax == Decimal("__TAX__")
            assert quote.total == Decimal("__TOTAL__")
            ''', D=money_text(d), TAX=money_text(tax), TOTAL=money_text(total)), args="clock, cart"),
        TestCase("no_code_no_adjustment", '''
            book = _book(clock)
            _fill(cart)
            quote = _engine(clock, book).quote(cart)
            assert quote.adjustment("code:" + CODE) is None
            assert quote.total == Decimal("185.78")
            ''', args="clock, cart"),
    ]
    if p["kind"] == "fixed" and not p["min_spend"]:
        ac1_text += (f" A fixed-amount code never takes more than the subtotal: on a $3.00 cart the {code} "
                     f"adjustment is $3.00 and the discounted subtotal is $0.00.")
        tests.append(TestCase("fixed_amount_is_capped_at_the_subtotal", '''
            catalog.add(Product("STICKER", "Sticker", Decimal("3.00"), "decor", 5))
            book = _book(clock)
            cart.add("STICKER")
            book.apply(cart, CODE)
            quote = _engine(clock, book).quote(cart)
            assert quote.adjustment("code:" + CODE).amount == Decimal("3.00")
            assert quote.discounted_subtotal == Decimal("0.00")
            ''', args="clock, catalog, cart"))
    crit.append(Criterion(ac1_text, tests, key="apply"))

    # AC: definitions validated
    if p["kind"] == "percent":
        bad = ['percent=Decimal("0")', 'percent=Decimal("101")']
        rule = "a percentage outside (0, 100]"
    else:
        bad = ['amount=Decimal("0")', 'amount=Decimal("-5.00")']
        rule = "an amount that is not positive"
    crit.append(Criterion(
        f"Given a code definition with {rule}, a malformed code (only 3-20 letters and digits are allowed) or a code "
        f"that is already registered, when it is created or added to the book, then `ValidationError` is raised.",
        [TestCase("invalid_definitions_are_rejected", _fill('''
            discounts, _ = _api()
            with pytest.raises(ValidationError):
                discounts.DiscountCode("BADVALUE", __BAD1__)
            with pytest.raises(ValidationError):
                discounts.DiscountCode("BADVALUE", __BAD2__)
            with pytest.raises(ValidationError):
                discounts.DiscountCode("NO SPACES!", __GOOD__)
            ''', BAD1=bad[0], BAD2=bad[1], GOOD=_value_kwarg(p))),
         TestCase("duplicate_code_is_rejected", '''
            book = _book(clock)
            with pytest.raises(ValidationError):
                book.add(_launch_code())
            ''', args="clock")], key="validation"))

    # AC: unknown code
    crit.append(Criterion(
        "Given a cart, when the customer applies a code that was never registered, then `DiscountCodeError` "
        "(a `ShopCartError`) is raised with the word 'unknown' in its message and `cart.discount_code` stays `None`.",
        [TestCase("unknown_code_is_rejected", '''
            from shopcart.errors import ShopCartError
            _, DiscountCodeError = _api()
            assert issubclass(DiscountCodeError, ShopCartError)
            book = _book(clock)
            _fill(cart)
            with pytest.raises(DiscountCodeError, match="unknown"):
                book.apply(cart, "NOSUCHCODE")
            assert cart.discount_code is None
            ''', args="clock, cart")], key="unknown"))

    # AC: case handling
    if p["case_insensitive"]:
        crit.append(Criterion(
            f"Given the code {code}, when a customer types it in lower case with surrounding spaces "
            f"(`'  {code.lower()} '`), then it is accepted and stored on the cart as `{code}`; codes are "
            f"case-insensitive everywhere (a definition created as `'{code.lower()}'` is a duplicate of `{code}`).",
            [TestCase("codes_are_case_insensitive", _fill('''
                book = _book(clock)
                _fill(cart)
                book.apply(cart, "  __LOWER__ ")
                assert cart.discount_code == CODE
                assert book.get("__LOWER__").code == CODE
                with pytest.raises(ValidationError):
                    book.add(_launch_code("__LOWER__"))
                ''', LOWER=code.lower()), args="clock, cart")], key="case"))
    else:
        crit.append(Criterion(
            f"Given the code {code}, codes are case-sensitive: when a customer applies `'{code.lower()}'`, then "
            f"`DiscountCodeError` ('unknown') is raised; surrounding spaces are ignored, so `' {code} '` is accepted.",
            [TestCase("codes_are_case_sensitive", _fill('''
                _, DiscountCodeError = _api()
                book = _book(clock)
                _fill(cart)
                with pytest.raises(DiscountCodeError, match="unknown"):
                    book.apply(cart, "__LOWER__")
                assert cart.discount_code is None
                book.apply(cart, " " + CODE + " ")
                assert cart.discount_code == CODE
                ''', LOWER=code.lower()), args="clock, cart")], key="case"))

    # AC: minimum spend
    if p["min_spend"]:
        threshold = Decimal(p["min_spend"])
        mugs = int(threshold / MUG_PRICE)
        at = _discount(p, threshold)
        crit.append(Criterion(
            f"Given {code} requires a minimum spend of ${p['min_spend']}, when it is applied to a cart whose subtotal "
            f"is below that, then `DiscountCodeError` mentioning the 'minimum' spend is raised; a subtotal of exactly "
            f"${p['min_spend']} qualifies (discount ${money_text(at)}); if items are removed after applying so the "
            f"subtotal falls below the minimum, the quote no longer contains the code's adjustment.",
            [TestCase("below_minimum_spend_is_rejected", _fill('''
                _, DiscountCodeError = _api()
                book = _book(clock)
                cart.add("MUG-LOGO", __BELOW__)
                with pytest.raises(DiscountCodeError, match="minimum"):
                    book.apply(cart, CODE)
                assert cart.discount_code is None
                ''', BELOW=str(mugs - 1)), args="clock, cart"),
             TestCase("exact_minimum_spend_qualifies", _fill('''
                book = _book(clock)
                cart.add("MUG-LOGO", __AT__)
                book.apply(cart, CODE)
                quote = _engine(clock, book).quote(cart)
                assert quote.adjustment("code:" + CODE).amount == Decimal("__AMT__")
                ''', AT=str(mugs), AMT=money_text(at)), args="clock, cart"),
             TestCase("dropping_below_minimum_removes_the_discount", _fill('''
                book = _book(clock)
                cart.add("MUG-LOGO", __AT__)
                book.apply(cart, CODE)
                cart.set_quantity("MUG-LOGO", __BELOW__)
                quote = _engine(clock, book).quote(cart)
                assert quote.adjustment("code:" + CODE) is None
                assert quote.discount_total == Decimal("0.00")
                ''', AT=str(mugs), BELOW=str(mugs - 1)), args="clock, cart")], key="min_spend"))

    # AC: expiry
    if p["expiry"]:
        exp = _expiry(p)
        crit.append(Criterion(
            f"Given {code} is valid until {exp:%d %b %Y %H:%M} UTC (inclusive, read from the shop's injectable clock), "
            f"when it is applied at exactly that moment, then it is accepted; one minute later applying it raises "
            f"`DiscountCodeError` saying it 'expired'; a code applied earlier gives no discount once the clock has "
            f"passed the expiry.",
            [TestCase("code_is_valid_up_to_its_expiry", _fill('''
                book = _book(clock)
                _fill(cart)
                clock.set(__EXP__)
                book.apply(cart, CODE)
                assert _engine(clock, book).quote(cart).adjustment("code:" + CODE) is not None
                ''', EXP=_utc(exp)), args="clock, cart"),
             TestCase("expired_code_is_rejected", _fill('''
                _, DiscountCodeError = _api()
                book = _book(clock)
                _fill(cart)
                clock.set(__EXP__ + timedelta(minutes=1))
                with pytest.raises(DiscountCodeError, match="expired"):
                    book.apply(cart, CODE)
                ''', EXP=_utc(exp)), args="clock, cart"),
             TestCase("applied_code_lapses_at_expiry", _fill('''
                book = _book(clock)
                _fill(cart)
                book.apply(cart, CODE)
                clock.set(__EXP__ + timedelta(minutes=1))
                assert _engine(clock, book).quote(cart).adjustment("code:" + CODE) is None
                ''', EXP=_utc(exp)), args="clock, cart")], key="expiry"))

    # AC: usage limit / redemption
    if p["usage_limit"]:
        limit = int(p["usage_limit"])
        times = "once" if limit == 1 else f"{limit} times"
        crit.append(Criterion(
            f"Given {code} may be used {times}, when orders are placed with it through "
            f"`OrderService(..., discounts=book)`, then each placed order records `order.discount_code == '{code}'` "
            f"and counts one use (`book.get('{code}').times_used`); once the limit is reached, applying the code "
            f"raises `DiscountCodeError` saying it is 'used up'.",
            [TestCase("usage_limit_is_enforced", _fill('''
                _, DiscountCodeError = _api()
                book = _book(clock)
                service = OrderService(catalog, inventory, _engine(clock, book), clock, customers, discounts=book)
                for _ in range(__LIMIT__):
                    cart = _fill(Cart(catalog))
                    book.apply(cart, CODE)
                    order = service.place_order(cart)
                    assert order.discount_code == CODE
                    assert order.quote.adjustment("code:" + CODE) is not None
                assert book.get(CODE).times_used == __LIMIT__
                with pytest.raises(DiscountCodeError, match="used up"):
                    book.apply(_fill(Cart(catalog)), CODE)
                ''', LIMIT=str(limit)), args="clock, catalog, inventory, customers")], key="usage"))
    else:
        crit.append(Criterion(
            f"Given {code} has no usage limit, when several orders are placed with it through "
            f"`OrderService(..., discounts=book)`, then every order is discounted and records "
            f"`order.discount_code == '{code}'`, `book.get('{code}').times_used` counts every use, and placing the "
            f"order clears the cart's code.",
            [TestCase("unlimited_code_is_counted_per_order", '''
                book = _book(clock)
                service = OrderService(catalog, inventory, _engine(clock, book), clock, customers, discounts=book)
                for _ in range(2):
                    cart = _fill(Cart(catalog))
                    book.apply(cart, CODE)
                    order = service.place_order(cart)
                    assert order.discount_code == CODE
                    assert order.quote.adjustment("code:" + CODE) is not None
                    assert cart.discount_code is None
                assert book.get(CODE).times_used == 2
                ''', args="clock, catalog, inventory, customers")], key="usage"))

    # AC: stacking with tier discounts
    tier = pct_of(BASE_SUBTOTAL, GOLD_PERCENT)
    if p["stacking"] == "stack":
        crit.append(Criterion(
            f"Given a gold member (5% tier discount) with the $167.00 cart, when {code} is applied, then both "
            f"discounts stack: the quote lists `tier:gold` (${money_text(tier)}) and `code:{code}` "
            f"(${money_text(d)}), both computed on the subtotal, and `discount_total` is "
            f"${money_text(tier + d)}.",
            [TestCase("code_stacks_with_tier_discount", _fill('''
                book = _book(clock)
                cart = _fill(Cart(catalog, customer_id="carol"))
                book.apply(cart, CODE)
                quote = _engine(clock, book).quote(cart, customers.get("carol"))
                assert [a.source for a in quote.adjustments] == ["tier:gold", "code:" + CODE]
                assert quote.adjustment("tier:gold").amount == Decimal("__TIER__")
                assert quote.adjustment("code:" + CODE).amount == Decimal("__D__")
                assert quote.discount_total == Decimal("__SUM__")
                ''', TIER=money_text(tier), D=money_text(d), SUM=money_text(tier + d)),
                args="clock, catalog, customers")], key="stacking"))
    else:
        code_wins = d >= tier
        winner = f"`code:{code}` (${money_text(d)})" if code_wins else f"`tier:gold` (${money_text(tier)})"
        crit.append(Criterion(
            f"Given a gold member (5% tier discount, ${money_text(tier)} on the $167.00 cart), discount codes are not "
            f"combinable with other discounts: when {code} is applied, then only the larger of the two discounts is "
            f"given (a tie goes to the code), here {winner}; without a code the tier discount still applies.",
            [TestCase("only_the_better_discount_applies", _fill('''
                book = _book(clock)
                cart = _fill(Cart(catalog, customer_id="carol"))
                book.apply(cart, CODE)
                quote = _engine(clock, book).quote(cart, customers.get("carol"))
                assert [a.source for a in quote.adjustments] == [__SOURCES__]
                assert quote.discount_total == Decimal("__BEST__")
                ''', SOURCES='"code:" + CODE' if code_wins else '"tier:gold"',
                     BEST=money_text(d if code_wins else tier)), args="clock, catalog, customers"),
             TestCase("tier_discount_alone_still_applies", _fill('''
                book = _book(clock)
                cart = _fill(Cart(catalog, customer_id="carol"))
                quote = _engine(clock, book).quote(cart, customers.get("carol"))
                assert [a.source for a in quote.adjustments] == ["tier:gold"]
                assert quote.discount_total == Decimal("__TIER__")
                ''', TIER=money_text(tier)), args="clock, catalog, customers")], key="stacking"))

    # AC: one code per cart
    crit.append(Criterion(
        f"Given a cart with {code} applied, when another valid code is applied, then it replaces {code} (one code "
        f"per order); when an invalid code is applied, the earlier code stays; `cart.remove_code()` detaches the code "
        f"and returns it (`None` when no code was applied).",
        [TestCase("one_code_per_cart", _fill('''
            _, DiscountCodeError = _api()
            discounts, _ = _api()
            book = _book(clock, discounts.DiscountCode("EXTRA5", __SMALL__))
            _fill(cart)
            book.apply(cart, CODE)
            book.apply(cart, "EXTRA5")
            assert cart.discount_code == "EXTRA5"
            quote = _engine(clock, book).quote(cart)
            assert quote.adjustment("code:" + CODE) is None
            assert quote.adjustment("code:EXTRA5") is not None
            with pytest.raises(DiscountCodeError):
                book.apply(cart, "NOSUCHCODE")
            assert cart.discount_code == "EXTRA5"
            assert cart.remove_code() == "EXTRA5"
            assert cart.remove_code() is None
            assert cart.discount_code is None
            ''', SMALL=_value_kwarg(p, small=True)), args="clock, cart")], key="single"))
    return crit


def _api_text(p: Dict[str, Any]) -> str:
    value = "percent: Decimal" if p["kind"] == "percent" else "amount: Decimal"
    extra = []
    if p["min_spend"]:
        extra.append("min_spend: Optional[Decimal] = None")
    if p["expiry"]:
        extra.append("expires_at: Optional[datetime] = None")
    if p["usage_limit"]:
        extra.append("usage_limit: Optional[int] = None")
    fields = ", ".join([f"code: str", value] + extra)
    return f'''
# shopcart/discounts.py (new module)
class DiscountCode:          # dataclass({fields}); times_used: int = 0
    code: str
    times_used: int
class DiscountCodeBook:
    def __init__(self, clock: Clock) -> None
    def add(self, code: DiscountCode) -> DiscountCode
    def get(self, code: str) -> DiscountCode                 # DiscountCodeError if unknown
    def apply(self, cart: Cart, code: str) -> DiscountCode   # checks the code, sets cart.discount_code
class DiscountCodeRule:      # a PricingRule
    def __init__(self, book: DiscountCodeBook) -> None
    def adjustments(self, context: PricingContext) -> List[Adjustment]   # source "code:<CODE>"

# shopcart/errors.py
class DiscountCodeError(ShopCartError)

# shopcart/cart.py
Cart.discount_code: Optional[str]          # None until a code is applied; cleared by Cart.clear()
Cart.remove_code(self) -> Optional[str]

# shopcart/orders.py
OrderService(catalog, inventory, pricing, clock, customers=None, ids=None, discounts: Optional[DiscountCodeBook] = None)
Order.discount_code: Optional[str]         # the code that discounted the order, else None
'''


def render(params: Dict[str, Any], files: Dict[str, str]) -> FeatureSpec:
    p = normalise_params(params)
    code = _code(p)
    conditions = []
    if p["min_spend"]:
        conditions.append(f"a minimum spend of ${p['min_spend']}")
    if p["expiry"]:
        conditions.append(f"valid until {_expiry(p):%d %b %Y %H:%M} UTC")
    if p["usage_limit"]:
        conditions.append("single use" if p["usage_limit"] == 1 else f"at most {p['usage_limit']} uses")
    conditions.append("stacks with member tier discounts" if p["stacking"] == "stack"
                      else "cannot be combined with member tier discounts")
    conditions.append("case-insensitive" if p["case_insensitive"] else "case-sensitive")
    summary = (f"As the shop's marketing manager I want to issue discount codes so that customers can redeem "
               f"promotions at checkout. The launch code is **{code}** ({_label(p)}; {'; '.join(conditions)}).\n\n"
               f"Customers apply one code to their cart; the pricing pipeline (subtotal -> discounts -> tax -> "
               f"shipping -> total) must show it as its own adjustment with source `code:<CODE>` so receipts can "
               f"itemise it, and placing an order must record and count the use.")
    notes = [
        "Use the shop's injectable clock for every time check; never read the wall clock.",
        "Money is Decimal rounded half-up to cents (`shopcart.money`); percentage codes are computed on the cart "
        "subtotal before any other discount.",
        "`DiscountCodeError` messages must contain the word quoted in the criteria ('unknown', 'minimum', 'expired', "
        "'used up').",
    ]
    knobs = {"kind": p["kind"], "min_spend": bool(p["min_spend"]), "expiry": bool(p["expiry"]),
             "usage_limit": p["usage_limit"], "stacking": p["stacking"], "case_insensitive": p["case_insensitive"]}
    return FeatureSpec(
        title=f"Add discount codes ({code}: {_label(p)})",
        summary=summary,
        criteria=_criteria(p),
        api=_api_text(p),
        reference=_reference(p, files),
        test_header=_fill(TEST_HEADER, CODE=code, DEF=_definition_kwargs(p)),
        notes=notes,
        tags=["flagship", "discounts", "pricing"],
        knobs=knobs,
        entrypoint="shopcart/discounts.py",
    )
