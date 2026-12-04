"""Pagination helpers for a list endpoint and its page-link widget.

Pages are 1-based. Part of the ForgeBench seed library (MIT licence, ForgeBench
contributors).
"""


def page_count(total, per_page):
    """Number of pages needed for ``total`` items (0 items -> 0 pages).

    ``per_page`` must be at least 1 and ``total`` must not be negative (ValueError).
    """
    if per_page < 1:
        raise ValueError("per_page must be >= 1")
    if total < 0:
        raise ValueError("total cannot be negative")
    return (total + per_page - 1) // per_page


def paginate(items, page, per_page):
    """Return one page of ``items`` plus navigation metadata.

    Result keys: ``items`` (the slice for ``page``), ``page``, ``pages`` (total
    page count), ``has_prev`` and ``has_next``. A page after the last one is
    empty (and has no next page). ``page < 1`` or ``per_page < 1`` raises ValueError.
    """
    if page < 1:
        raise ValueError("page must be >= 1")
    pages = page_count(len(items), per_page)
    start = (page - 1) * per_page
    return {
        "items": items[start:start + per_page],
        "page": page,
        "pages": pages,
        "has_prev": page > 1,
        "has_next": page < pages,
    }


def page_window(current, pages, width=5):
    """Page numbers to show in a pager: ``width`` consecutive pages around ``current``.

    The window is centred on ``current`` when possible (extra page goes to the
    right for even widths) and shifted to stay within ``1..pages``. With
    ``pages <= width`` every page is shown. ``current`` outside ``1..pages``
    raises ValueError.
    """
    if current < 1 or current > pages:
        raise ValueError("current page out of range")
    if pages <= width:
        return list(range(1, pages + 1))
    start = current - (width - 1) // 2
    start = max(1, min(start, pages - width + 1))
    return list(range(start, start + width))
