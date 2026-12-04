"""Data-cleaning steps for a CRM import job (CSV rows typed in by humans).

Part of the ForgeBench seed library (MIT licence, ForgeBench contributors).
"""

_TRUE = {"1", "true", "yes", "y", "on"}
_FALSE = {"0", "false", "no", "n", "off"}


def normalize_phone(raw, country_code="1"):
    """Normalise a phone number to ``+<digits>``.

    All characters except digits are dropped. A number written with a leading
    ``+`` keeps its digits as they are; a 10-digit national number gets
    ``country_code`` prepended; an 11-digit number that already starts with
    ``country_code`` just gets the ``+``. The result must have 8 to 15 digits;
    anything else raises ValueError.
    """
    text = raw.strip()
    digits = "".join(ch for ch in text if ch.isdigit())
    if text.startswith("+"):
        result = digits
    elif len(digits) == 10:
        result = country_code + digits
    elif len(digits) == 11 and digits.startswith(country_code):
        result = digits
    else:
        raise ValueError(f"cannot normalise {raw!r}")
    if len(result) < 8 or len(result) > 15:
        raise ValueError(f"cannot normalise {raw!r}")
    return "+" + result


def dedupe(items, key=None):
    """Remove duplicates, keeping the FIRST occurrence and the original order.

    ``key`` (optional) maps an item to the value used to detect duplicates.
    """
    seen = set()
    out = []
    for item in items:
        marker = item if key is None else key(item)
        if marker in seen:
            continue
        seen.add(marker)
        out.append(item)
    return out


def forward_fill(values, initial=None):
    """Replace every ``None`` with the most recent non-None value before it.

    ``None`` values before the first real value become ``initial``. Falsy real
    values such as 0 or "" are kept and carried forward like any other value.
    """
    out = []
    last = initial
    for v in values:
        if v is None:
            out.append(last)
        else:
            out.append(v)
            last = v
    return out


def parse_bool(text):
    """Parse a human yes/no answer.

    Case-insensitive and surrounding whitespace is ignored: ``1 true yes y on``
    are True, ``0 false no n off`` are False; anything else raises ValueError.
    """
    word = text.strip().lower()
    if word in _TRUE:
        return True
    if word in _FALSE:
        return False
    raise ValueError(f"not a yes/no value: {text!r}")
