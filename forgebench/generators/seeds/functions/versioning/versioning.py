"""Semantic-version helpers for a package registry (MAJOR.MINOR.PATCH only).

Part of the ForgeBench seed library (MIT licence, ForgeBench contributors).
"""


def parse_version(text):
    """Parse ``"1.4.2"`` into ``(1, 4, 2)``.

    An optional leading ``v`` is allowed and missing MINOR / PATCH parts default
    to 0 (``"2"`` -> ``(2, 0, 0)``). More than three parts, empty parts or
    non-digit parts raise ValueError.
    """
    s = text.strip()
    if s.startswith("v"):
        s = s[1:]
    parts = s.split(".")
    if len(parts) > 3:
        raise ValueError(f"too many parts in {text!r}")
    numbers = []
    for part in parts:
        if not part.isdigit():
            raise ValueError(f"bad version {text!r}")
        numbers.append(int(part))
    while len(numbers) < 3:
        numbers.append(0)
    return tuple(numbers)


def compare_versions(a, b):
    """Return -1, 0 or 1 when version ``a`` is older than, equal to or newer than ``b``.

    Components compare numerically (``1.10.0`` is newer than ``1.9.0``) and
    missing parts count as 0 (``1.2`` equals ``1.2.0``).
    """
    va, vb = parse_version(a), parse_version(b)
    if va < vb:
        return -1
    if va > vb:
        return 1
    return 0


def bump(version, part):
    """Increment ``part`` ("major", "minor" or "patch") and reset the parts after it.

    Returns the canonical ``"X.Y.Z"`` string without a ``v`` prefix. An unknown
    ``part`` raises ValueError.
    """
    major, minor, patch = parse_version(version)
    if part == "major":
        return f"{major + 1}.0.0"
    if part == "minor":
        return f"{major}.{minor + 1}.0"
    if part == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise ValueError(f"unknown part {part!r}")


def latest(versions):
    """The newest version string from ``versions`` (returned exactly as given).

    Ties keep the first one listed; an empty list raises ValueError.
    """
    if not versions:
        raise ValueError("no versions")
    best = versions[0]
    for v in versions[1:]:
        if compare_versions(v, best) > 0:
            best = v
    return best
