"""Invoice arithmetic for a small billing service.

All money values are ``decimal.Decimal`` amounts in the invoice currency and are
rounded to cents with ROUND_HALF_UP, the rule most invoicing systems print.

Part of the ForgeBench seed library (MIT licence, ForgeBench contributors).
"""
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")


def to_cents(amount):
    """Round a Decimal-compatible amount to cents (ROUND_HALF_UP)."""
    return Decimal(str(amount)).quantize(CENT, rounding=ROUND_HALF_UP)


def line_total(quantity, unit_price):
    """Return the total of one invoice line: quantity * unit_price, rounded to cents.

    ``quantity`` must be a positive integer and ``unit_price`` must not be negative;
    otherwise ValueError is raised.
    """
    if not isinstance(quantity, int) or quantity <= 0:
        raise ValueError("quantity must be a positive integer")
    price = Decimal(str(unit_price))
    if price < 0:
        raise ValueError("unit price cannot be negative")
    return to_cents(price * quantity)


def apply_discount(subtotal, percent):
    """Return ``subtotal`` reduced by ``percent`` percent, rounded to cents.

    ``percent`` must be between 0 and 100 inclusive (ValueError otherwise). A
    discount never makes the amount negative.
    """
    pct = Decimal(str(percent))
    if pct < 0 or pct > 100:
        raise ValueError("percent must be between 0 and 100")
    amount = Decimal(str(subtotal))
    discounted = amount - amount * pct / 100
    return to_cents(max(discounted, Decimal("0")))


def invoice_total(lines, tax_rate):
    """Return ``(subtotal, tax, total)`` for a list of ``(quantity, unit_price)`` lines.

    The subtotal is the sum of the rounded line totals, tax is ``subtotal * tax_rate``
    rounded to cents, and total = subtotal + tax. An empty invoice totals zero.
    ``tax_rate`` is a fraction such as ``"0.08"`` and must not be negative.
    """
    rate = Decimal(str(tax_rate))
    if rate < 0:
        raise ValueError("tax rate cannot be negative")
    subtotal = Decimal("0.00")
    for quantity, unit_price in lines:
        subtotal += line_total(quantity, unit_price)
    tax = to_cents(subtotal * rate)
    return subtotal, tax, subtotal + tax


def split_evenly(total_cents, people):
    """Split an integer amount of cents between ``people`` payers.

    Returns a list of ``people`` integer shares that add up exactly to
    ``total_cents``; the first ``total_cents % people`` payers pay one extra cent.
    ``people`` must be at least 1 and ``total_cents`` must not be negative.
    """
    if people < 1:
        raise ValueError("need at least one payer")
    if total_cents < 0:
        raise ValueError("total cannot be negative")
    base, extra = divmod(total_cents, people)
    shares = []
    for i in range(people):
        if i < extra:
            shares.append(base + 1)
        else:
            shares.append(base)
    return shares
