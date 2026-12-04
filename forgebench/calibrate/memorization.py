"""Memorisation / robustness probe: original tasks vs their surface variants.

Question answered: does a solver pass an original task but fail the same problem
after a meaning-preserving surface rewrite (renamed identifiers, reworded prompt,
reordered code)? A solver that reasons about the code should be indifferent to
surface form; a solver that matches remembered text is not (EvoEval / perturbation
studies). The probe can only *suggest* reliance on surface form. It cannot prove
memorisation, and a gap of zero does not prove its absence.

Pairing. A variant is any task whose ``metadata.variation.tier`` (or ``tier:<t>`` tag)
is in ``tiers`` (default ``("surface",)``). It is paired with its original: the task
whose id equals the variant's ``metadata.family_id`` (root ancestor), else its
``parent_id``, provided that task is itself not a variant. Variants whose original is
missing from ``tasks`` or has no calibration are listed as unpaired.

Per graded solver (controls and backend errors excluded, same rule as IRT):

* ``orig_pass_rate`` / ``variant_pass_rate`` over the pairs (per-task rate = c/n),
* ``gap`` = mean(orig rate - variant rate) (the paired difference),
* exact McNemar test on per-pair binary outcomes (pass = rate >= 0.5) when there is
  at least one discordant pair; otherwise "not applicable",
* 95% percentile bootstrap CI of the gap (seeded, deterministic) **only when
  n_pairs >= min_pairs** (default 5); otherwise ``ci95 = None`` and the note
  "insufficient pairs".

Per family: ``surface_sensitive`` when a solver passes the original and fails a
variant; ``variant_only_pass`` for the reverse. These are review hints, not verdicts.
"""
from __future__ import annotations

import random
from collections import defaultdict
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .irt import responses_from_calibrations
from .metrics import mcnemar_exact

SCHEMA = "forgebench.memorization/v1"
DEFAULT_TIERS = ("surface",)
MIN_PAIRS = 5
N_BOOT = 2000
ALPHA = 0.05


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def task_tier(task: Any) -> Optional[str]:
    """``metadata.variation.tier`` or a ``tier:<t>`` tag; ``None`` for an original task."""
    meta = _get(task, "metadata", {}) or {}
    var = meta.get("variation") if isinstance(meta, Mapping) else None
    if isinstance(var, Mapping) and var.get("tier"):
        return str(var["tier"])
    for tag in _get(task, "tags", []) or []:
        if isinstance(tag, str) and tag.startswith("tier:"):
            return tag.split(":", 1)[1] or None
    return None


def _origin_id(task: Any) -> Optional[str]:
    meta = _get(task, "metadata", {}) or {}
    fam = meta.get("family_id") if isinstance(meta, Mapping) else None
    return str(fam) if fam else (str(_get(task, "parent_id")) if _get(task, "parent_id") else None)


def _bootstrap_ci(diffs: Sequence[float], n_boot: int, seed: int, conf: float = 0.95
                  ) -> Tuple[float, float]:
    rng = random.Random(seed)
    n = len(diffs)
    means = sorted(sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(n_boot))
    lo_i = int((1 - conf) / 2 * (n_boot - 1))
    hi_i = int((1 + conf) / 2 * (n_boot - 1) + 0.5)
    return means[lo_i], means[min(hi_i, n_boot - 1)]


def _verdict(n_pairs: int, min_pairs: int, gap: float, ci: Optional[Tuple[float, float]],
             p: Optional[float]) -> str:
    if n_pairs == 0:
        return "no pairs: nothing to compare"
    if ci is None:
        return (f"insufficient pairs (n={n_pairs} < {min_pairs}): gap shown for transparency only, "
                f"no claim either way")
    lo, hi = ci
    sig = p is not None and p < ALPHA
    if lo > 0:
        return ("pass rate drops on surface variants (95% CI excludes 0" + (", McNemar p < 0.05" if sig else "")
                + "): possible reliance on surface form; review the flagged families")
    if hi < 0:
        return "variants were solved more often than originals (95% CI excludes 0): no sign of surface reliance"
    return ("no significant gap detected (95% CI includes 0); this does not prove the solver "
            "never memorises, only that this probe found no evidence")


def probe(tasks: Iterable[Any], calibrations: Iterable[Any], tiers: Sequence[str] = DEFAULT_TIERS,
          min_pairs: int = MIN_PAIRS, n_boot: int = N_BOOT, seed: int = 0) -> Dict[str, Any]:
    """Compare solver pass rates on originals vs their surface variants (see module docstring)."""
    tasks = list(tasks or [])
    by_id = {str(_get(t, "task_id")): t for t in tasks if _get(t, "task_id")}
    resp = responses_from_calibrations(list(calibrations or []))
    solvers = sorted({s for s, _t in resp})
    tierset = {str(t) for t in tiers}

    originals = sorted(tid for tid, t in by_id.items() if task_tier(t) is None)
    variants = sorted(tid for tid, t in by_id.items() if task_tier(t) in tierset)
    pairs: List[Tuple[str, str]] = []
    unpaired: List[Dict[str, str]] = []
    for vid in variants:
        oid = _origin_id(by_id[vid])
        if not oid or oid not in by_id or task_tier(by_id[oid]) is not None:
            unpaired.append({"variant": vid, "reason": "original task not in this run" if oid
                             else "no family_id / parent_id"})
            continue
        pairs.append((oid, vid))

    families: Dict[str, Dict[str, Any]] = {}
    for oid, vid in pairs:
        fam = families.setdefault(oid, {"original": oid, "variants": [], "flags": []})
        fam["variants"].append(vid)

    per_solver: Dict[str, Dict[str, Any]] = {}
    for s in solvers:
        rows: List[Tuple[str, str, float, float]] = []
        missing = 0
        for oid, vid in pairs:
            o, v = resp.get((s, oid)), resp.get((s, vid))
            if o is None or v is None:
                missing += 1
                continue
            rows.append((oid, vid, o[0] / o[1], v[0] / v[1]))
        n = len(rows)
        entry: Dict[str, Any] = {"n_pairs": n, "pairs_missing_calibration": missing}
        if n == 0:
            entry.update(orig_pass_rate=None, variant_pass_rate=None, gap=None, ci95=None, mcnemar=None,
                         verdict=_verdict(0, min_pairs, 0.0, None, None))
            per_solver[s] = entry
            continue
        diffs = [ro - rv for _o, _v, ro, rv in rows]
        gap = sum(diffs) / n
        b = sum(1 for _o, _v, ro, rv in rows if ro >= 0.5 and rv < 0.5)   # original only
        c = sum(1 for _o, _v, ro, rv in rows if ro < 0.5 and rv >= 0.5)   # variant only
        mc: Dict[str, Any] = {"b_original_only": b, "c_variant_only": c}
        p = None
        if b + c > 0:
            p = mcnemar_exact(b, c)
            mc["p_value"] = round(p, 6)
        else:
            mc["p_value"] = None
            mc["note"] = "not applicable: no discordant pairs"
        ci = None
        if n >= min_pairs:
            lo, hi = _bootstrap_ci(diffs, n_boot, seed)
            ci = (round(lo, 4), round(hi, 4))
            entry["ci95"] = list(ci)
            entry["ci_method"] = f"percentile bootstrap over pairs, {n_boot} resamples, seed {seed}"
        else:
            entry["ci95"] = None
            entry["ci_note"] = f"insufficient pairs (n={n} < {min_pairs}): no confidence interval"
        entry.update(orig_pass_rate=round(sum(r[2] for r in rows) / n, 4),
                     variant_pass_rate=round(sum(r[3] for r in rows) / n, 4),
                     gap=round(gap, 4), mcnemar=mc, verdict=_verdict(n, min_pairs, gap, ci, p))
        per_solver[s] = entry
        for oid, vid, ro, rv in rows:
            if ro >= 0.5 and rv < 0.5:
                families[oid]["flags"].append({"solver": s, "flag": "surface_sensitive", "variant": vid})
            elif ro < 0.5 and rv >= 0.5:
                families[oid]["flags"].append({"solver": s, "flag": "variant_only_pass", "variant": vid})

    flagged = sorted(f for f, d in families.items()
                     if any(x["flag"] == "surface_sensitive" for x in d["flags"]))
    enough = [s for s, e in per_solver.items() if e.get("ci95") is not None]
    if not pairs:
        summary = "no original/surface-variant pairs in this run: memorisation probe not applicable"
    elif not enough:
        summary = (f"{len(pairs)} original/surface-variant pair(s); fewer than {min_pairs} pairs per solver, "
                   f"so no confidence interval is reported (insufficient pairs)")
    else:
        parts = [f"{s}: gap {per_solver[s]['gap']:+.2f} (95% CI {per_solver[s]['ci95'][0]:+.2f}.."
                 f"{per_solver[s]['ci95'][1]:+.2f}, n={per_solver[s]['n_pairs']})" for s in enough]
        summary = "; ".join(parts)
    return {
        "schema": SCHEMA, "tiers": sorted(tierset), "min_pairs": int(min_pairs), "confidence": 0.95,
        "n_tasks": len(by_id), "n_originals": len(originals), "n_variants": len(variants),
        "n_pairs": len(pairs), "unpaired_variants": unpaired, "solvers": per_solver,
        "families": {k: families[k] for k in sorted(families)}, "flagged_families": flagged,
        # Same shape annotate() writes to details.robustness (the pipeline copies it per task).
        "per_task": {tid: {"schema": SCHEMA, "flags": fl} for tid, fl in sorted(_per_task(families).items())},
        "summary": summary,
        "caveat": ("A drop on surface variants suggests reliance on surface form; it is not proof of "
                   "memorisation, and no drop is not proof of its absence."),
    }


def _per_task(families: Mapping[str, Any]) -> Dict[str, List[Dict[str, str]]]:
    per_task: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for oid, fam in (families or {}).items():
        for f in fam.get("flags") or []:
            per_task[oid].append({"role": "original", **f})
            per_task[f["variant"]].append({"role": "variant", "original": oid, "solver": f["solver"],
                                           "flag": f["flag"]})
    return per_task


def annotate(calibrations: Iterable[Any], result: Mapping[str, Any]) -> int:
    """Write per-task flags into ``CalibrationResult.details['robustness']``; returns tasks touched."""
    per_task = _per_task(result.get("families") or {})
    touched = 0
    for cal in calibrations:
        tid = str(_get(cal, "task_id", ""))
        details = _get(cal, "details", None)
        if details is None and isinstance(cal, dict):
            details = cal.setdefault("details", {})
        if details is None or tid not in per_task:
            continue
        details["robustness"] = {"schema": SCHEMA, "flags": per_task[tid]}
        touched += 1
    return touched
