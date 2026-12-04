"""Small text utilities used by a content-management backend.

Part of the ForgeBench seed library (MIT licence, ForgeBench contributors).
"""
import re

_WORD = re.compile(r"[a-z0-9']+")


def slugify(text, max_length=None):
    """Turn a title into a URL slug.

    Lowercase; every run of characters other than ASCII letters and digits becomes
    a single ``-``; no leading or trailing ``-``. With ``max_length`` the slug is
    cut to at most that many characters, never ending in ``-``.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if max_length is not None and len(slug) > max_length:
        slug = slug[:max_length].rstrip("-")
    return slug


def truncate_words(text, limit, suffix="..."):
    """Shorten ``text`` to at most ``limit`` words (split on whitespace).

    When words are dropped, the kept words are joined by single spaces and
    ``suffix`` is appended; otherwise the original text is returned unchanged.
    ``limit`` must be at least 1 (ValueError).
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")
    words = text.split()
    if len(words) <= limit:
        return text
    return " ".join(words[:limit]) + suffix


def parse_pairs(line):
    """Parse ``"key=value; other = 2"`` into a dict of stripped strings.

    Segments are separated by ``;``; empty segments are ignored; only the first
    ``=`` splits a segment. A segment without ``=``, an empty key or a repeated
    key raises ValueError.
    """
    result = {}
    for segment in line.split(";"):
        if not segment.strip():
            continue
        if "=" not in segment:
            raise ValueError(f"missing '=' in {segment!r}")
        key, value = segment.split("=", 1)
        key = key.strip()
        if not key:
            raise ValueError("empty key")
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value.strip()
    return result


def top_words(text, n):
    """The ``n`` most frequent words as ``(word, count)`` pairs.

    Words are lowercase runs of letters, digits and apostrophes. Higher counts
    come first; ties are ordered alphabetically. ``n`` larger than the number of
    distinct words returns all of them.
    """
    counts = {}
    for word in _WORD.findall(text.lower()):
        counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return ranked[:n]
