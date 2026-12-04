"""Formatting, parsing and converting money amounts held as integer cents.

Part of the ForgeBench seed library (MIT licence, ForgeBench contributors).
"""


def format_cents(cents, symbol="$"):
    """Format an integer amount of cents for display.

    Thousands are separated by commas, there are always two decimals and a
    negative amount gets a leading minus sign before the symbol:
    ``format_cents(-123456) == "-$1,234.56"``.
    """
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    units, rest = divmod(cents, 100)
    digits = str(units)
    groups = []
    while len(digits) > 3:
        groups.insert(0, digits[-3:])
        digits = digits[:-3]
    groups.insert(0, digits)
    return f"{sign}{symbol}{','.join(groups)}.{rest:02d}"


def parse_amount(text):
    """Parse a user-typed amount such as ``"$1,234.5"`` or ``"-0.99"`` into integer cents.

    Surrounding whitespace, a leading ``$`` (after an optional minus) and comma
    separators are ignored. At most two decimals are allowed; anything else that
    is not a valid number raises ValueError.
    """
    s = text.strip()
    negative = s.startswith("-")
    if negative:
        s = s[1:]
    if s.startswith("$"):
        s = s[1:]
    whole, _, frac = s.replace(",", "").partition(".")
    if len(frac) > 2:
        raise ValueError("at most two decimals are allowed")
    if not (whole + frac).isdigit():
        raise ValueError(f"not an amount: {text!r}")
    cents = int(whole or "0") * 100 + int(frac.ljust(2, "0"))
    return -cents if negative else cents


def convert_cents(cents, rate):
    """Convert integer cents with an exchange ``rate`` (> 0) and round half to even.

    ``convert_cents(250, 0.5) == 125``; ``convert_cents(5, 0.5) == 2`` (2.5 rounds to
    the even neighbour). A non-positive rate raises ValueError.
    """
    if rate <= 0:
        raise ValueError("rate must be positive")
    return round(cents * rate)
