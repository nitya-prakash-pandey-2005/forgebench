"""Variation engine (owner F5): grows a task into a re-validated, tier-balanced family of variants.

``VariationEngine(variators=None, tiers=("surface", "structural", "semantic")).expand(task, k=3, seed=0)``

* **deterministic**: candidate order and variator seeds come from sha1 of ``(task_id, seed)``, never from
  ``hash()`` or the clock;
* **tier-balanced**: variators are grouped by tier, the tier order is rotated per task (so a run with ``k=1``
  spreads its variants over all tiers) and the engine takes one variator per tier per round;
* **self-checked**: every variant is executed by the variation oracle before it is returned - the reference
  passes every hidden test and the untouched workspace fails at least one (variators from this package run
  the oracle in ``finalize``; foreign variators are checked here);
* **distance-annotated + de-duplicated**: ``metadata.variation.distance`` = :func:`diversity.task_distance`
  to the parent; variants identical to the parent, closer than ``min_distance``, or near-duplicates of an
  already accepted sibling (exact shingle Jaccard >= ``sibling_jaccard``) are dropped.
"""
from __future__ import annotations

import threading
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Sequence

from ..models import Origin, Task
from ._common import TaskFiles, content_hash, make_rng, stable_int, task_language
from .diversity import distance_breakdown, jaccard, shingles, task_texts
from .variators import (ALL_VARIATORS, BY_NAME, DEFAULT_VARIATORS, TIERS, Variator, check_variant_files)


def _shingle_text(task: Task) -> str:
    t = task_texts(task)
    return "\n".join((t["prompt"], t["code"], t["patch"], t["tests"]))


def _delta_text(child: Task, parent: Task) -> str:
    """What ``child`` changed relative to ``parent``: its prompt when different plus every line of the
    workspace / reference / hidden tests that the parent does not have at the same path (new files whole).

    Sibling near-duplicate screening uses this instead of the whole task text: on a large repo two
    unrelated edits leave >95 % of the files identical, so whole-text shingles call every pair of
    siblings a near-duplicate even when their changes have nothing in common."""
    parts: List[str] = []
    if child.prompt != parent.prompt:
        parts.append(child.prompt)
    for group in ("workspace", "reference_solution", "tests"):
        def blobs(t: Task) -> Dict[str, str]:
            src = t.tests.files if group == "tests" else getattr(t, group)
            return {b.path: b.content for b in (src or [])}
        before, after = blobs(parent), blobs(child)
        for path in sorted(after):
            old_lines = set((before.get(path) or "").splitlines())
            added = [ln for ln in after[path].splitlines() if ln not in old_lines]
            if added:
                parts.append(path + "\n" + "\n".join(added))
        removed = sorted(set(before) - set(after))
        if removed:
            parts.append("removed:" + ",".join(removed))
    return "\n".join(parts)


def _coerce(variators: Optional[Iterable[Any]]) -> List[Any]:
    if variators is None:
        return list(DEFAULT_VARIATORS)
    out: List[Any] = []
    for v in variators:
        if isinstance(v, str):
            if v.lower() in ("all", "*"):
                out.extend(ALL_VARIATORS)
                continue
            cls = BY_NAME.get(v) or BY_NAME.get(v.lower())
            if cls is None:
                raise ValueError(f"unknown variator {v!r}; known: {sorted(BY_NAME)}")
            out.append(cls())
        elif isinstance(v, type):
            out.append(v())
        else:
            out.append(v)
    return out


class VariationEngine:
    """Tier-balanced, oracle-checked variant generation (see module docstring)."""

    def __init__(self, variators: Optional[Sequence[Any]] = None, tiers: Sequence[str] = TIERS, *,
                 min_distance: float = 0.001, sibling_jaccard: float = 0.95, max_attempts: Optional[int] = None,
                 reuse_rounds: int = 1) -> None:
        wanted = tuple(t for t in (tiers or TIERS) if t in TIERS) or TIERS
        self.tiers = wanted
        pool = _coerce(variators)
        self.variators = [v for v in pool if getattr(v, "tier", "surface") in wanted and callable(getattr(v, "vary", None))]
        self.min_distance = float(min_distance)
        self.sibling_jaccard = float(sibling_jaccard)
        self.max_attempts = max_attempts
        self.reuse_rounds = max(0, int(reuse_rounds))
        self._lock = threading.Lock()
        self.stats: Counter = Counter()

    # ------------------------------------------------------------------ public
    def expand(self, task: Task, k: int = 3, seed: int = 0) -> List[Task]:
        """Up to ``k`` valid, distinct variants of ``task`` (fewer when not enough variators apply)."""
        if k <= 0 or task is None:
            return []
        applicable = [v for v in self.variators if self._applies(v, task)]
        if not applicable:
            self._count("no_applicable_variator")
            return []
        by_tier: Dict[str, List[Any]] = {t: [] for t in self.tiers}
        for v in applicable:
            by_tier.setdefault(getattr(v, "tier", "surface"), []).append(v)
        order = [t for t in self.tiers if by_tier.get(t)]
        start = stable_int("engine-tier", task.task_id, seed) % len(order)
        order = order[start:] + order[:start]
        rng = make_rng("engine", task.task_id, seed)
        queues: Dict[str, List[Any]] = {}
        for t in order:
            q = list(by_tier[t])
            rng.shuffle(q)
            queues[t] = q
        max_attempts = self.max_attempts if self.max_attempts is not None else 2 * k + 4
        accepted: List[Task] = []
        sigs: List[set] = []
        seen = {content_hash(task)}
        parent_sig = shingles(_shingle_text(task))
        attempts = 0
        for rnd in range(1 + self.reuse_rounds):
            pending = {t: list(queues[t]) for t in order}
            while len(accepted) < k and attempts < max_attempts and any(pending.values()):
                for tier in order:
                    if len(accepted) >= k or attempts >= max_attempts:
                        break
                    if not pending[tier]:
                        continue
                    v = pending[tier].pop(0)
                    attempts += 1
                    vseed = stable_int("variator-seed", task.task_id, seed, getattr(v, "name", type(v).__name__),
                                       rnd) % (2 ** 31)
                    child = self._run(v, task, vseed)
                    if child is None:
                        self._count("not_applicable_or_invalid")
                        continue
                    h = content_hash(child)
                    if h in seen:
                        self._count("duplicate")
                        continue
                    dist = (child.metadata.get("variation") or {}).get("distance")
                    if dist is None or float(dist) < self.min_distance:
                        self._count("too_close_to_parent")
                        continue
                    sig = shingles(_delta_text(child, task))
                    if any(jaccard(sig, s) >= self.sibling_jaccard for s in sigs if sig or s):
                        self._count("near_duplicate_sibling")
                        continue
                    seen.add(h)
                    sigs.append(sig)
                    child.metadata["variation"]["parent_jaccard"] = round(
                        jaccard(parent_sig, shingles(_shingle_text(child))), 4)
                    accepted.append(child)
                    self._count("accepted")
            if len(accepted) >= k or attempts >= max_attempts:
                break
        return accepted

    def describe(self) -> Dict[str, Any]:
        return {"tiers": list(self.tiers), "variators": [{"name": getattr(v, "name", type(v).__name__),
                                                          "tier": getattr(v, "tier", "?")} for v in self.variators],
                "min_distance": self.min_distance, "sibling_jaccard": self.sibling_jaccard}

    # ----------------------------------------------------------------- helpers
    def _count(self, key: str) -> None:
        with self._lock:
            self.stats[key] += 1

    @staticmethod
    def _applies(v: Any, task: Task) -> bool:
        fn = getattr(v, "applies", None)
        if fn is None:
            return True
        try:
            return bool(fn(task))
        except Exception:  # noqa: BLE001
            return False

    def _run(self, v: Any, task: Task, vseed: int) -> Optional[Task]:
        try:
            child = v.vary(task, seed=vseed)
        except Exception:  # noqa: BLE001 - a broken variator costs one attempt, never the run
            return None
        if child is None:
            return None
        if isinstance(v, Variator):
            check = (child.metadata.get("variation") or {}).get("check") or {}
            return child if check.get("ok") else None
        return self._adopt_foreign(v, task, child)

    def _adopt_foreign(self, v: Any, parent: Task, child: Task) -> Optional[Task]:
        """Self-check + annotate a variant produced by a variator outside this package."""
        verdict = check_variant_files(TaskFiles.of(child), task_language(child))
        if not verdict.ok:
            return None
        tier = getattr(v, "tier", "surface")
        name = getattr(v, "name", type(v).__name__)
        child.origin = Origin.VARIANT
        child.parent_id = child.parent_id or parent.task_id
        child.metadata["family_id"] = parent.metadata.get("family_id") or parent.task_id
        child.metadata["fail_to_pass"] = verdict.fail_to_pass
        child.metadata["pass_to_pass"] = verdict.pass_to_pass
        comps = distance_breakdown(parent, child)
        var = child.metadata.get("variation") if isinstance(child.metadata.get("variation"), dict) else {}
        var.update({"variator": var.get("variator", name), "tier": var.get("tier", tier), "distance": comps["total"],
                    "distance_components": {c: x for c, x in comps.items() if c != "total"},
                    "check": dict(verdict.summary(), ok=True)})
        var.setdefault("params", {})
        child.metadata["variation"] = var
        if f"tier:{var['tier']}" not in child.tags:
            child.tags.append(f"tier:{var['tier']}")
        from ..io import stable_task_id
        child.task_id = stable_task_id(child)
        return child


__all__ = ["VariationEngine"]
