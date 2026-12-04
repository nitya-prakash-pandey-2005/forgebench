"""Small, dependency-free statistics used by the calibration layer.

Every formula here is documented in docs/status/F6.md (for docs/METRICS.md).

- :func:`pass_at_k`      unbiased pass@k estimator of Chen et al. (2021), arXiv:2107.03374
- :func:`wilson_interval` Wilson score interval for a binomial proportion
- :func:`difficulty_from_pass_rate` empirical difficulty tier (docs/METRICS.md section 5)
- :func:`mcnemar_exact`  exact two-sided McNemar test on discordant pairs
- :func:`spearman`       Spearman rank correlation (average ranks for ties)
"""
from __future__ import annotations

import math
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from forgebench.models import Difficulty

# docs/METRICS.md section 5: easy >= 0.67, medium >= 0.34, hard > 0, unsolved == 0
DEFAULT_TIERS: Dict[str, float] = {"easy": 0.67, "medium": 0.34}

CONTROL_SOLVERS = frozenset({"null", "reference"})


def pass_at_k(n: int, c: int, k: int) -> Optional[float]:
    """Unbiased pass@k for one task: ``1 - C(n-c, k) / C(n, k)``.

    ``n`` samples were drawn, ``c`` of them passed. Returns ``None`` when ``k > n``
    (not estimable) or ``n == 0``. Uses the numerically stable product form from
    Chen et al. (2021): ``1 - prod_{i=n-c+1}^{n} (1 - k / i)``.
    """
    n, c, k = int(n), int(c), int(k)
    if n <= 0 or k <= 0 or k > n:
        return None
    if c < 0 or c > n:
        raise ValueError(f"need 0 <= c <= n, got c={c}, n={n}")
    if n - c < k:
        return 1.0
    prod = 1.0
    for i in range(n - c + 1, n + 1):
        prod *= 1.0 - k / i
    return 1.0 - prod


def mean_pass_at_k(pairs: Iterable[Tuple[int, int]], k: int) -> Optional[float]:
    """Dataset-level pass@k: mean of per-task estimates over tasks where it is defined."""
    vals = [v for v in (pass_at_k(n, c, k) for n, c in pairs) if v is not None]
    return sum(vals) / len(vals) if vals else None


def wilson_interval(successes: float, n: float, z: float = 1.959964) -> Tuple[Optional[float], Optional[float]]:
    """Wilson score interval (default 95%) for a proportion; ``(None, None)`` if n == 0."""
    if n <= 0:
        return None, None
    p = successes / n
    z2 = z * z
    denom = 1.0 + z2 / n
    centre = (p + z2 / (2 * n)) / denom
    half = z * math.sqrt(max(p * (1 - p) / n + z2 / (4 * n * n), 0.0)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def difficulty_from_pass_rate(rate: float, tiers: Optional[Mapping[str, float]] = None) -> Difficulty:
    """Map a pass rate over non-control solvers to a :class:`Difficulty` tier."""
    t = dict(DEFAULT_TIERS)
    t.update(tiers or {})
    if rate <= 0.0:
        return Difficulty.UNSOLVED
    if rate >= t["easy"]:
        return Difficulty.EASY
    if rate >= t["medium"]:
        return Difficulty.MEDIUM
    return Difficulty.HARD


def binom_two_sided_p(k: int, n: int) -> float:
    """Exact two-sided binomial test p-value for ``k`` successes in ``n`` trials at p=0.5."""
    if n <= 0:
        return 1.0
    k = min(k, n - k)
    tail = sum(math.comb(n, i) for i in range(0, k + 1)) / (2.0 ** n)
    return min(1.0, 2.0 * tail)


def mcnemar_exact(b: int, c: int) -> float:
    """Exact McNemar p-value from the two discordant counts (``b`` = A-only, ``c`` = B-only)."""
    return binom_two_sided_p(int(b), int(b) + int(c))


def _ranks(xs: Sequence[float]) -> List[float]:
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for m in range(i, j + 1):
            ranks[order[m]] = avg
        i = j + 1
    return ranks


def pearson(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    n = len(xs)
    if n < 2 or n != len(ys):
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def spearman(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    """Spearman rank correlation (Pearson on average ranks)."""
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    return pearson(_ranks(xs), _ranks(ys))


def quantile(values: Sequence[float], q: float) -> Optional[float]:
    """Linear-interpolated quantile (q in [0, 1])."""
    vals = sorted(float(v) for v in values)
    if not vals:
        return None
    pos = (len(vals) - 1) * min(max(q, 0.0), 1.0)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    return vals[lo] + (vals[hi] - vals[lo]) * (pos - lo)


def is_control(name: str, solver: object = None) -> bool:
    """A sanity-control solver (``null`` / ``reference``): excluded from pass rates."""
    flag = getattr(solver, "control", None) if solver is not None else None
    if flag is not None:
        return bool(flag)
    return str(name).split(":", 1)[0].strip().lower() in CONTROL_SOLVERS
