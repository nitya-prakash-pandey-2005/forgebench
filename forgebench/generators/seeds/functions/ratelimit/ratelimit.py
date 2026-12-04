"""Rate limiting and retry helpers for a public HTTP API gateway.

Times are floats in seconds. Part of the ForgeBench seed library (MIT licence,
ForgeBench contributors).
"""


def allow_request(history, now, limit, window):
    """Sliding-window limiter: at most ``limit`` requests in any ``window`` seconds.

    ``history`` is the client's list of accepted request times (oldest first).
    Entries older than ``now - window`` (exactly ``window`` old counts as expired)
    are removed from ``history`` in place. If fewer than ``limit`` requests remain
    the new request is accepted: ``now`` is appended and True is returned;
    otherwise False is returned and ``now`` is not recorded.
    """
    cutoff = now - window
    while history and history[0] <= cutoff:
        history.pop(0)
    if len(history) < limit:
        history.append(now)
        return True
    return False


def backoff_delay(attempt, base=0.5, factor=2.0, cap=30.0):
    """Exponential back-off delay before retry number ``attempt`` (0-based).

    ``base * factor ** attempt``, but never more than ``cap``. A negative
    ``attempt`` raises ValueError.
    """
    if attempt < 0:
        raise ValueError("attempt must be >= 0")
    return min(cap, base * factor ** attempt)


def refill_tokens(tokens, capacity, rate, elapsed):
    """Token bucket refill: add ``rate * elapsed`` tokens, capped at ``capacity``.

    ``elapsed`` must not be negative (ValueError). A bucket that is already
    over capacity is clamped down to ``capacity``.
    """
    if elapsed < 0:
        raise ValueError("elapsed time cannot be negative")
    return min(capacity, tokens + rate * elapsed)


def retry_after(history, now, limit, window):
    """Seconds a throttled client must wait before ``allow_request`` would accept it.

    0.0 when a request would be accepted right now. ``history`` is not modified.
    """
    live = [t for t in history if t > now - window]
    if len(live) < limit:
        return 0.0
    oldest_blocking = live[len(live) - limit]
    return oldest_blocking + window - now
