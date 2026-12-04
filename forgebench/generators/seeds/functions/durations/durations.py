"""Duration parsing and formatting for a time-tracking / billing app.

Part of the ForgeBench seed library (MIT licence, ForgeBench contributors).
"""
import re

_PART = re.compile(r"(\d+)([hms])")


def format_duration(seconds):
    """Human-readable duration of a whole number of seconds.

    Under a minute: ``"45s"``; under an hour: ``"5m 07s"``; otherwise
    ``"2h 05m 07s"`` (hours are not capped). Negative input raises ValueError.
    """
    if seconds < 0:
        raise ValueError("duration cannot be negative")
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {secs:02d}s"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def parse_duration(text):
    """Parse ``"1h30m"``, ``"45s"``, ``"2h 5s"`` ... into seconds.

    Units are ``h``, ``m`` and ``s``; each may appear at most once and in that
    order; whitespace between parts is allowed. Empty or malformed text raises
    ValueError.
    """
    compact = text.replace(" ", "").lower()
    if not compact:
        raise ValueError("empty duration")
    pos = 0
    total = 0
    seen = ""
    for match in _PART.finditer(compact):
        if match.start() != pos:
            raise ValueError(f"bad duration {text!r}")
        number, unit = int(match.group(1)), match.group(2)
        if seen and "hms".index(unit) <= "hms".index(seen[-1]):
            raise ValueError(f"units out of order in {text!r}")
        seen += unit
        total += number * {"h": 3600, "m": 60, "s": 1}[unit]
        pos = match.end()
    if pos != len(compact):
        raise ValueError(f"bad duration {text!r}")
    return total


def billable_seconds(seconds, increment=900, minimum=0):
    """Round a tracked duration UP to the billing ``increment`` (default 15 minutes).

    Zero stays zero unless ``minimum`` applies; the result is never below
    ``minimum`` for non-zero work. ``increment`` must be positive (ValueError).
    """
    if increment <= 0:
        raise ValueError("increment must be positive")
    if seconds == 0:
        return 0
    rounded = -(-seconds // increment) * increment
    return max(rounded, minimum)
