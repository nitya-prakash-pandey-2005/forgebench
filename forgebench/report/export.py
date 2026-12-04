"""Dataset export for ForgeBench runs.

``export_dataset(tasks, reports, calibrations, out_dir, run_meta=..., extras=..., rejected=...)`` writes:

- ``tasks.jsonl``           one ``Task.to_dict()`` per line (every task passed in, in the given order)
- ``validation.jsonl``      one ``ValidationReport.to_dict()`` per line (all candidates, incl. rejected)
- ``calibration.jsonl``     one ``CalibrationResult.to_dict()`` per line
- ``summary.json``          aggregate stats (funnel, proof gate, amplification, F2P/P2P, AC coverage,
                            controls, solvers + pass@k, IRT, robustness, diversity, families,
                            contamination, determinism)
- ``swebench_format.jsonl`` SWE-bench-compatible records for the valid, clean tasks
- ``datacard.md``           HF-style dataset card

Inputs may be model objects or plain dicts; ``reports`` / ``calibrations`` may be lists
or ``{task_id: obj}`` maps. ``extras`` carries pipeline-level facts (stage stats,
analysis results, component status). Stdlib only.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import platform
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

from .diffs import file_diffs, static_test_ids, unified_patch

SUMMARY_SCHEMA = "forgebench.summary/v2"
SWEBENCH_FILE = "swebench_format.jsonl"
EXPORT_FILES = ("tasks.jsonl", "validation.jsonl", "calibration.jsonl", "summary.json", SWEBENCH_FILE, "datacard.md")
DIFFICULTY_ORDER = ("easy", "medium", "hard", "unsolved", "uncalibrated")
TIER_ORDER = ("surface", "structural", "semantic")
ORACLE_SOLVERS = ("reference",)          # sanity solvers, excluded from "real" pass-rate stats
CONTROL_SOLVERS = ("null", "reference")
DEFAULT_CONTAMINATION_THRESHOLD = 0.8
AC_ID_RE = re.compile(r"^\s*(AC[\w.-]*\d+[\w.-]*)\s*[:.)-]", re.I)

PathLike = Union[str, "os.PathLike[str]"]


# ------------------------------------------------------------------ normalise

def _plain(obj: Any) -> Any:
    """Model/dataclass/enum -> plain JSON value (reuses forgebench.io when present)."""
    try:
        from forgebench.io import to_jsonable
        return to_jsonable(obj)
    except Exception:  # pragma: no cover - io missing or broken
        to_dict = getattr(obj, "to_dict", None)
        if callable(to_dict):
            return to_dict()
        return obj


def _as_dict_list(items: Any) -> List[Dict[str, Any]]:
    if items is None:
        return []
    if isinstance(items, Mapping):
        items = list(items.values())
    return [d for d in (_plain(x) for x in items) if isinstance(d, dict)]


def _by_id(items: Any) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    if isinstance(items, Mapping):
        for k, v in items.items():
            d = _plain(v)
            if isinstance(d, dict):
                d.setdefault("task_id", k)
                out[str(d["task_id"])] = d
        return out
    for d in _as_dict_list(items):
        if d.get("task_id"):
            out[str(d["task_id"])] = d
    return out


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _sha256_file(path: Path) -> Optional[str]:
    if not path.is_file():
        return None
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------ per-task facts

def bug_type_of(task: Mapping[str, Any]) -> Optional[str]:
    """Best-effort bug type: ``metadata.bug.tag``, metadata/source keys, ``bug:`` tags, else first plain tag."""
    md, src = task.get("metadata") or {}, task.get("source") or {}
    bug = md.get("bug")
    if isinstance(bug, Mapping) and isinstance(bug.get("tag"), str) and bug["tag"].strip():
        return bug["tag"].strip()
    for key in ("bug_type", "mutation", "mutator", "bug"):
        for bag in (md, src):
            v = bag.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
    tags = [str(t) for t in task.get("tags") or []]
    for t in tags:
        for prefix in ("bug:", "bug_type:", "bug-type:", "mutation:"):
            if t.startswith(prefix):
                return t[len(prefix):]
    if task.get("kind") == "bug_fix":
        plain = [t for t in tags if ":" not in t and t not in ("golden", "variant", "python", "javascript")]
        return plain[0] if plain else "unspecified"
    return None


def variation_of(task: Mapping[str, Any]) -> Dict[str, Any]:
    var = (task.get("metadata") or {}).get("variation")
    return dict(var) if isinstance(var, Mapping) else {}


def tier_of(task: Mapping[str, Any]) -> Optional[str]:
    tier = variation_of(task).get("tier")
    if tier:
        return str(tier)
    for t in task.get("tags") or []:
        if str(t).startswith("tier:"):
            return str(t)[5:]
    return None


def variator_of(task: Mapping[str, Any]) -> Optional[str]:
    if task.get("origin") != "variant" and not task.get("parent_id"):
        return None
    v = variation_of(task).get("variator")
    if isinstance(v, str) and v:
        return v
    md, src = task.get("metadata") or {}, task.get("source") or {}
    for bag in (md, src):
        for key in ("variator", "variant_of_kind"):
            v = bag.get(key)
            if isinstance(v, str) and v:
                return v
    for t in task.get("tags") or []:
        t = str(t)
        for prefix in ("variator:", "variant:", "variation:"):
            if t.startswith(prefix):
                return t[len(prefix):]
    gen = src.get("generator")
    return str(gen) if gen else "unknown"


def difficulty_of(task: Mapping[str, Any], cal: Optional[Mapping[str, Any]]) -> str:
    if cal and cal.get("difficulty"):
        return str(cal["difficulty"])
    if task.get("difficulty"):
        return str(task["difficulty"])
    return "uncalibrated"


def mutation_score_of(rep: Optional[Mapping[str, Any]]) -> Optional[float]:
    if not rep:
        return None
    ms = rep.get("mutation_score")
    if isinstance(ms, (int, float)):
        return float(ms)
    total = rep.get("mutants_total") or 0
    if total:
        return float(rep.get("mutants_killed") or 0) / float(total)
    return None


def is_valid(rep: Optional[Mapping[str, Any]]) -> Optional[bool]:
    return None if rep is None else bool(rep.get("valid"))


def is_contaminated(cal: Optional[Mapping[str, Any]], threshold: float) -> bool:
    if not cal:
        return False
    if cal.get("contaminated"):
        return True
    score = cal.get("contamination_score")
    return isinstance(score, (int, float)) and threshold > 0 and score >= threshold


def origin_of_id(task_id: str) -> str:
    return task_id.split("-", 1)[0] if "-" in task_id else "unknown"


def _reason_key(reason: str) -> str:
    r = str(reason).strip()
    for sep in (":", " (", " - ", ";"):
        if sep in r:
            r = r.split(sep, 1)[0]
    return r.strip().lower()[:80] or "unspecified"


def _ratio(a: int, b: int) -> Optional[float]:
    return round(a / b, 4) if b else None


def _mean(xs: Sequence[float]) -> Optional[float]:
    return round(statistics.fmean(xs), 4) if xs else None


def _count(values: Iterable[Optional[str]]) -> Dict[str, int]:
    c = Counter(v for v in values if v)
    return dict(sorted(c.items(), key=lambda kv: (-kv[1], kv[0])))


def _histogram(values: List[float], bins: int = 10) -> List[Dict[str, Any]]:
    out = []
    for i in range(bins):
        lo, hi = i / bins, (i + 1) / bins
        n = sum(1 for v in values if (lo <= v < hi) or (i == bins - 1 and v == 1.0))
        out.append({"lo": round(lo, 3), "hi": round(hi, 3), "count": n})
    return out


def ac_ids(requirements: Any) -> List[str]:
    """``["AC1: ...", "AC2: ..."]`` -> ``["AC1", "AC2"]`` (unlabelled lines get ``AC<n>``)."""
    out: List[str] = []
    for i, req in enumerate(requirements or [], start=1):
        m = AC_ID_RE.match(str(req))
        out.append(m.group(1).upper() if m else f"AC{i}")
    return out


# ------------------------------------------------------------------ F2P / P2P

def per_test_lists(task: Mapping[str, Any], rep: Optional[Mapping[str, Any]] = None
                   ) -> Tuple[Optional[List[str]], Optional[List[str]], str]:
    """``(FAIL_TO_PASS, PASS_TO_PASS, source)`` from task metadata, else the validation details."""
    md = task.get("metadata") or {}
    f2p = md.get("FAIL_TO_PASS", md.get("fail_to_pass"))
    p2p = md.get("PASS_TO_PASS", md.get("pass_to_pass"))
    if isinstance(f2p, list):
        return [str(x) for x in f2p], [str(x) for x in (p2p or [])], "metadata"
    details = (rep or {}).get("details") or {}
    if isinstance(details.get("fail_to_pass"), list):
        return ([str(x) for x in details["fail_to_pass"]], [str(x) for x in (details.get("pass_to_pass") or [])],
                "validation")
    per = md.get("per_test")
    if isinstance(per, Mapping) and isinstance(per.get("original"), Mapping) and isinstance(per.get("reference"), Mapping):
        orig, ref = per["original"], per["reference"]
        names = sorted(set(orig) | set(ref))
        return ([n for n in names if ref.get(n) and not orig.get(n)],
                [n for n in names if ref.get(n) and orig.get(n)], "per_test_run")
    return None, None, "none"


# keep the v1 private name working for any external caller
_per_test_lists = per_test_lists


# ------------------------------------------------------------------ summary blocks

def _requirements_block(T: List[Dict[str, Any]], R: Mapping[str, Dict[str, Any]]) -> Dict[str, Any]:
    tasks_with = total = mapped = full = traced = mapped_tests = 0
    for t in T:
        md = t.get("metadata") or {}
        reqs = md.get("requirements")
        if not isinstance(reqs, list) or not reqs:
            continue
        tasks_with += 1
        ids = ac_ids(reqs)
        amap = md.get("ac_to_tests") if isinstance(md.get("ac_to_tests"), Mapping) else {}
        amap = {str(k).upper(): v for k, v in amap.items()}
        known = set(static_test_ids((t.get("tests") or {}).get("files"), str((t.get("tests") or {}).get("framework") or "pytest")))
        short = {k.split("::", 1)[-1] for k in known}
        n_mapped = 0
        for ac in ids:
            tests = amap.get(ac) or []
            if tests:
                n_mapped += 1
                mapped_tests += len(tests)
                if all((str(x) in known) or (str(x).split("::")[-1] in short) for x in tests):
                    traced += 1
        cov = ((R.get(t["task_id"]) or {}).get("details") or {}).get("ac_coverage")
        if isinstance(cov, Mapping) and isinstance(cov.get("covered"), int) and isinstance(cov.get("total"), int) \
                and cov.get("total") == len(ids):
            n_mapped = int(cov["covered"])
        total += len(ids)
        mapped += n_mapped
        full += int(n_mapped == len(ids))
    return {
        "tasks_with_requirements": tasks_with, "acceptance_criteria": total, "criteria_with_tests": mapped,
        "criteria_traced_to_existing_tests": traced, "mapped_test_links": mapped_tests,
        "coverage": _ratio(mapped, total), "tasks_full_coverage": full,
    }


def _tests_block(T: List[Dict[str, Any]], R: Mapping[str, Dict[str, Any]]) -> Dict[str, Any]:
    f2p_total = p2p_total = exact = static_total = 0
    sources: Counter = Counter()
    for t in T:
        f2p, p2p, how = per_test_lists(t, R.get(t["task_id"]))
        tests = t.get("tests") or {}
        static_total += len(static_test_ids(tests.get("files"), str(tests.get("framework") or "pytest")))
        sources[how] += 1
        if f2p is not None:
            exact += 1
            f2p_total += len(f2p)
            p2p_total += len(p2p or [])
    return {
        "fail_to_pass": f2p_total, "pass_to_pass": p2p_total, "tasks_with_exact_lists": exact,
        "mean_fail_to_pass": round(f2p_total / exact, 3) if exact else None,
        "hidden_tests_static": static_total, "list_source": dict(sorted(sources.items())),
    }


def _amplification_block(T: List[Dict[str, Any]], stages: Mapping[str, Any]) -> Dict[str, Any]:
    amp = dict(stages.get("amplify") or {})
    rows = []
    for t in T:
        a = (t.get("metadata") or {}).get("amplification")
        if isinstance(a, Mapping):
            added = a.get("added_tests")
            rows.append({"task_id": t["task_id"], "from_task_id": a.get("from_task_id"),
                         "before": a.get("before"), "after": a.get("after"),
                         "added_tests": len(added) if isinstance(added, list) else added})
    befores = [r["before"] for r in rows if isinstance(r.get("before"), (int, float))]
    afters = [r["after"] for r in rows if isinstance(r.get("after"), (int, float))]
    added = [r["added_tests"] for r in rows if isinstance(r.get("added_tests"), int)]
    return {
        "enabled": "skipped" not in amp or amp.get("skipped") != "disabled in config",
        "target": amp.get("target"), "candidates": amp.get("candidates", 0), "hardened": amp.get("hardened", 0),
        "failed": amp.get("failed", 0), "unchanged": amp.get("unchanged", 0), "skipped": amp.get("skipped"),
        "exported_amplified": len(rows), "mean_before": _mean(befores), "mean_after": _mean(afters),
        "mean_gain": _mean([a - b for a, b in zip(afters, befores)]) if len(afters) == len(befores) else amp.get("mean_gain"),
        "tests_added": sum(added), "tasks": rows,
    }


def _controls_block(T: List[Dict[str, Any]], C: Mapping[str, Dict[str, Any]], stages: Mapping[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for name in CONTROL_SOLVERS:
        attempts = passed = 0
        for t in T:
            for a in (C.get(t["task_id"]) or {}).get("attempts") or []:
                if str(a.get("solver", "")).split(":", 1)[0].lower() == name:
                    attempts += 1
                    passed += int(bool(a.get("passed")))
        out[name] = {"attempts": attempts, "passed": passed, "pass_rate": _ratio(passed, attempts)}
    null, ref = out["null"], out["reference"]
    out["violations_rejected"] = int((stages.get("calibrate") or {}).get("control_violations", 0) or 0)
    out["hold"] = bool(null["attempts"] and ref["attempts"] and null["passed"] == 0 and ref["passed"] == ref["attempts"])
    return out


def _pass_at_k_block(T: List[Dict[str, Any]], C: Mapping[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    acc: Dict[str, Dict[str, List[float]]] = defaultdict(lambda: defaultdict(list))
    for t in T:
        pak = ((C.get(t["task_id"]) or {}).get("details") or {}).get("pass_at_k")
        if isinstance(pak, Mapping):
            for solver, ks in pak.items():
                if isinstance(ks, Mapping):
                    for k, v in ks.items():
                        if isinstance(v, (int, float)):
                            acc[str(solver)][str(k)].append(float(v))
    return {s: {k: {"mean": _mean(vs), "tasks": len(vs)} for k, vs in sorted(ks.items())}
            for s, ks in sorted(acc.items())}


def _irt_block(irt: Any, T: List[Dict[str, Any]], C: Mapping[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(irt, Mapping):
        return None
    diff = irt.get("task_difficulty") if isinstance(irt.get("task_difficulty"), Mapping) else {}
    ids = {t["task_id"] for t in T}
    vals = [float(v) for k, v in diff.items() if k in ids and isinstance(v, (int, float))]
    hardest = sorted(((float(v), k) for k, v in diff.items() if k in ids and isinstance(v, (int, float))), reverse=True)[:5]
    out = {k: v for k, v in irt.items() if k not in ("task_difficulty",)}
    out.update({
        "tasks_scored": len(vals),
        "difficulty": {"min": round(min(vals), 4) if vals else None, "mean": _mean(vals),
                       "max": round(max(vals), 4) if vals else None},
        "hardest": [{"task_id": k, "difficulty": round(v, 4)} for v, k in hardest],
    })
    return out


def _families_block(T: List[Dict[str, Any]]) -> Dict[str, Any]:
    fam: Counter = Counter()
    for t in T:
        fam[str((t.get("metadata") or {}).get("family_id") or t.get("parent_id") or t["task_id"])] += 1
    variants = [t for t in T if t.get("origin") == "variant"]
    tiers = Counter(tier_of(t) or "untiered" for t in variants)
    dists = [float(variation_of(t)["distance"]) for t in variants
             if isinstance(variation_of(t).get("distance"), (int, float))]
    by_tier_dist: Dict[str, List[float]] = defaultdict(list)
    for t in variants:
        d = variation_of(t).get("distance")
        if isinstance(d, (int, float)):
            by_tier_dist[tier_of(t) or "untiered"].append(float(d))
    return {
        "families": len(fam), "mean_size": round(len(T) / len(fam), 3) if fam else 0.0,
        "max_size": max(fam.values()) if fam else 0, "with_variants": sum(1 for v in fam.values() if v > 1),
        "variants_by_tier": {k: tiers[k] for k in list(TIER_ORDER) + sorted(set(tiers) - set(TIER_ORDER)) if tiers.get(k)},
        "mean_variant_distance": _mean(dists),
        "mean_distance_by_tier": {k: _mean(v) for k, v in sorted(by_tier_dist.items())},
    }


def _rejected_block(rejected: Optional[Sequence[Mapping[str, Any]]]) -> Dict[str, Any]:
    rows = list(rejected or [])
    reasons: Counter = Counter()
    for r in rows:
        for reason in r.get("reasons") or []:
            reasons[_reason_key(reason)] += 1
    return {"total": len(rows), "by_stage": _count(str(r.get("stage")) for r in rows),
            "by_generator": _count(str(r.get("generator") or "unknown") for r in rows),
            "reasons": dict(reasons.most_common(20))}


# ------------------------------------------------------------------ summary

def compute_summary(tasks: Any, reports: Any = None, calibrations: Any = None,
                    run_meta: Optional[Mapping[str, Any]] = None,
                    contamination_threshold: Optional[float] = None,
                    extras: Optional[Mapping[str, Any]] = None,
                    rejected: Optional[Sequence[Mapping[str, Any]]] = None) -> Dict[str, Any]:
    """Aggregate statistics for a run. Pure function over plain dicts.

    ``tasks`` is the dataset (normally the exported tasks); ``reports`` may cover
    more candidates (the whole proof-gate funnel), so validation yields are computed
    over every report.
    """
    T = _as_dict_list(tasks)
    R = _by_id(reports)
    C = _by_id(calibrations)
    meta = dict(run_meta or {})
    ex = dict(extras or {})
    stages = dict(ex.get("stages") or {})
    fc = dict(ex.get("funnel_counts") or {})
    analysis = dict(ex.get("analysis") or {})
    thr = contamination_threshold
    if thr is None:
        thr = float(meta.get("contamination_threshold", DEFAULT_CONTAMINATION_THRESHOLD))

    ids = [t["task_id"] for t in T]
    base = [t for t in T if t.get("origin") != "variant"]
    variants = [t for t in T if t.get("origin") == "variant"]
    checked = list(R)
    valid_all = {i for i in checked if is_valid(R.get(i))}
    valid_ids = {i for i in ids if (i in valid_all) or (not R)}

    def n_check(key: str, want: bool = True) -> int:
        return sum(1 for i in checked if bool(R[i].get(key)) is want)

    reasons: Counter = Counter()
    for i in checked:
        if not R[i].get("valid"):
            for r in R[i].get("reasons") or []:
                reasons[_reason_key(r)] += 1

    by_origin: Dict[str, Dict[str, int]] = defaultdict(lambda: {"total": 0, "valid": 0})
    origin_by_id = {t["task_id"]: t.get("origin") for t in T}
    for i in checked:
        o = origin_by_id.get(i) or origin_of_id(i)
        by_origin[o]["total"] += 1
        by_origin[o]["valid"] += int(i in valid_all)

    # mutation (dataset tasks; plus every validated candidate)
    scores_all = [s for s in (mutation_score_of(R.get(i)) for i in checked) if s is not None]
    scores = [s for s in (mutation_score_of(R.get(i)) for i in ids) if s is not None]
    mut = {
        "scored": len(scores),
        "mean": _mean(scores),
        "median": round(statistics.median(scores), 4) if scores else None,
        "min": round(min(scores), 4) if scores else None,
        "max": round(max(scores), 4) if scores else None,
        "share_ge_0_8": _ratio(sum(1 for s in scores if s >= 0.8), len(scores)),
        "mean_valid": _mean(scores),
        "mean_all_candidates": _mean(scores_all),
        "mutants_total": sum(int((R.get(i) or {}).get("mutants_total") or 0) for i in ids),
        "mutants_killed": sum(int((R.get(i) or {}).get("mutants_killed") or 0) for i in ids),
        "histogram": _histogram(scores),
    }

    # variants
    per_parent = Counter(t.get("parent_id") for t in variants if t.get("parent_id"))
    var_reports = [i for i in checked if (origin_by_id.get(i) or origin_of_id(i)) == "variant"]
    var = {
        "total": len(variants),
        "valid": sum(1 for t in variants if t["task_id"] in valid_ids),
        "generated": fc.get("variants", len(var_reports) or len(variants)),
        "validated": len(var_reports),
        "valid_yield": _ratio(sum(1 for i in var_reports if i in valid_all), len(var_reports)),
        "parents_with_variants": len(per_parent),
        "mean_per_parent": round(len(variants) / len(per_parent), 3) if per_parent else 0.0,
        "max_per_parent": max(per_parent.values()) if per_parent else 0,
        "per_parent": dict(sorted(per_parent.items())),
        "by_variator": _count(variator_of(t) for t in variants),
        "valid_by_variator": _count(variator_of(t) for t in variants if t["task_id"] in valid_ids),
        "by_tier": _count(tier_of(t) for t in variants),
    }

    # calibration + solvers
    cal_ids = [i for i in ids if i in C]
    solvers: Dict[str, Dict[str, Any]] = {}
    acc: Dict[str, List[Tuple[bool, float]]] = defaultdict(list)
    for i in cal_ids:
        for a in C[i].get("attempts") or []:
            acc[str(a.get("solver", "?"))].append((bool(a.get("passed")), float(a.get("duration_s") or 0.0)))
    for name, rows in sorted(acc.items()):
        passed = sum(1 for p, _ in rows if p)
        solvers[name] = {
            "attempts": len(rows), "passed": passed, "pass_rate": _ratio(passed, len(rows)),
            "mean_duration_s": round(statistics.fmean(d for _, d in rows), 4) if rows else None,
            "oracle": name.split(":")[0] in ORACLE_SOLVERS,
            "control": name.split(":")[0] in CONTROL_SOLVERS,
        }
    pass_rates = [float(C[i].get("pass_rate") or 0.0) for i in cal_ids]

    # contamination
    all_cal = list(C)
    cont_scores = [float(C[i].get("contamination_score") or 0.0) for i in all_cal]
    flagged = [i for i in all_cal if is_contaminated(C.get(i), thr)]
    cont = {
        "checked": len(all_cal),
        "flagged": len(flagged),
        "flagged_ids": flagged,
        "threshold": thr,
        "mean_score": _mean(cont_scores),
        "max_score": round(max(cont_scores), 4) if cont_scores else None,
        "nearest": sorted(
            ({"task_id": i, **dict((C[i].get("details") or {}).get("contamination_match") or {})}
             for i in all_cal if isinstance((C[i].get("details") or {}).get("contamination_match"), Mapping)),
            key=lambda d: -float(d.get("score") or 0.0))[:5],
    }

    difficulty = Counter(difficulty_of(t, C.get(t["task_id"])) for t in T)
    order = {k: n for n, k in enumerate(DIFFICULTY_ORDER)}

    def dsort(c: Counter) -> Dict[str, int]:
        return dict(sorted(c.items(), key=lambda kv: (order.get(kv[0], 99), kv[0])))

    tags = Counter(str(tag) for t in T for tag in (t.get("tags") or []))
    clean_valid = [i for i in ids if i in valid_ids and not is_contaminated(C.get(i), thr)]
    base_valid = sum(1 for t in base if t["task_id"] in valid_ids)
    kind_x_difficulty: Dict[str, Dict[str, int]] = defaultdict(dict)
    for t in T:
        k, d = str(t.get("kind")), difficulty_of(t, C.get(t["task_id"]))
        kind_x_difficulty[k][d] = kind_x_difficulty[k].get(d, 0) + 1

    generated = int(fc.get("generated", len(base)))
    funnel = [
        {"stage": "generated", "label": "Generated", "count": generated, "detail": "base tasks from generators"},
        {"stage": "valid", "label": "Proof gate", "count": int(fc.get("valid_base", base_valid)),
         "detail": "reference passes 3x, original fails, F2P/P2P measured, mutation-scored"},
        {"stage": "amplified", "label": "Amplified", "count": int(fc.get("amplified", 0)),
         "detail": "weak hidden tests hardened by mutation-guided amplification, then re-validated"},
        {"stage": "varied", "label": "Variants", "count": int(fc.get("valid_variants", var["valid"])),
         "detail": f"valid variants of {var['parents_with_variants']} parents (every one re-validated)"},
        {"stage": "calibrated", "label": "Calibrated", "count": int(fc.get("calibrated", len(cal_ids))),
         "detail": "solver ladder + controls + contamination"},
        {"stage": "exported", "label": "Exported", "count": len(clean_valid),
         "detail": "valid, controls hold, not contamination-flagged"},
    ]

    analysis_status = (stages.get("analyse") or {}).get("status") or {}
    summary: Dict[str, Any] = {
        "schema": SUMMARY_SCHEMA,
        "generated_at": _now_iso(),
        "run": meta,
        "totals": {
            "tasks": len(T), "base_tasks": len(base), "variants": len(variants),
            "validated": len(checked), "valid": len(valid_all), "valid_pct": _ratio(len(valid_all), len(checked)),
            "calibrated": len(cal_ids), "contaminated": len(flagged), "exported": len(clean_valid),
            "generated": generated, "families": len({(t.get("metadata") or {}).get("family_id") or t["task_id"] for t in T}),
        },
        "counts": {
            "kind": _count(t.get("kind") for t in T),
            "origin": _count(t.get("origin") for t in T),
            "language": _count(t.get("language") for t in T),
            "difficulty": dsort(difficulty),
            "bug_type": _count(bug_type_of(t) for t in T),
            "generator": _count(str((t.get("source") or {}).get("generator") or "unknown") for t in base),
            "domain": _count(str((t.get("metadata") or {}).get("domain")) for t in T
                             if (t.get("metadata") or {}).get("domain")),
            "tag": dict(tags.most_common(40)),
            "variator": var["by_variator"],
            "tier": var["by_tier"],
            "kind_x_difficulty": {k: dsort(Counter(v)) for k, v in sorted(kind_x_difficulty.items())},
        },
        "counts_valid": {
            "kind": _count(t.get("kind") for t in T if t["task_id"] in valid_ids),
            "language": _count(t.get("language") for t in T if t["task_id"] in valid_ids),
            "difficulty": dsort(Counter(difficulty_of(t, C.get(t["task_id"])) for t in T if t["task_id"] in valid_ids)),
            "bug_type": _count(bug_type_of(t) for t in T if t["task_id"] in valid_ids),
        },
        "validation": {
            "checked": len(checked),
            "reference_passes": n_check("reference_passes"),
            "original_fails": n_check("original_fails"),
            "not_flaky": n_check("flaky", False),
            "flaky": n_check("flaky", True),
            "valid": len(valid_all),
            "yield": {
                "reference_passes": _ratio(n_check("reference_passes"), len(checked)),
                "original_fails": _ratio(n_check("original_fails"), len(checked)),
                "not_flaky": _ratio(n_check("flaky", False), len(checked)),
                "valid": _ratio(len(valid_all), len(checked)),
                "base_valid": _ratio(int(fc.get("valid_base", base_valid)), generated) if generated else None,
                "variants_valid": var["valid_yield"],
            },
            "by_origin": dict(sorted(by_origin.items())),
            "reasons": dict(reasons.most_common(20)),
            "certificates": sum(1 for i in ids if isinstance(((R.get(i) or {}).get("details") or {}).get("certificate"), Mapping)),
        },
        "funnel": funnel,
        "mutation": mut,
        "amplification": _amplification_block(T, stages),
        "tests": _tests_block(T, R),
        "requirements": _requirements_block(T, R),
        "variants": var,
        "families": _families_block(T),
        "calibration": {
            "calibrated": len(cal_ids),
            "mean_pass_rate": _mean(pass_rates),
            "difficulty": dsort(Counter(difficulty_of(t, C[t["task_id"]]) for t in T if t["task_id"] in C)),
            "llm_task_ids": list(ex.get("llm_task_ids") or []),
        },
        "controls": _controls_block(T, C, stages),
        "solvers": solvers,
        "pass_at_k": _pass_at_k_block(T, C),
        "irt": _irt_block(analysis.get("irt"), T, C),
        "robustness": analysis.get("memorization"),
        "report_card": analysis.get("report_card"),
        "diversity": analysis.get("diversity"),
        "analysis_status": dict(analysis_status),
        "contamination": cont,
        "rejected": _rejected_block(rejected),
        "licenses": _count(str((t.get("source") or {}).get("license") or "unspecified") for t in T),
        "timings_s": {k: (v or {}).get("duration_s") for k, v in stages.items() if isinstance(v, Mapping)},
    }
    comps = ex.get("components")
    if isinstance(comps, Mapping):
        states = Counter(str(v) for v in comps.values())
        summary["components"] = {"status": dict(comps), "counts": dict(sorted(states.items()))}
    guard = ex.get("determinism_guard")
    summary["determinism"] = {
        "seed": meta.get("seed"),
        "tasks_sha256": None,  # filled by export_dataset once tasks.jsonl is written
        "code_fingerprint": meta.get("code_fingerprint"),
        **(dict(guard) if isinstance(guard, Mapping) else {}),
    }
    return summary


# ------------------------------------------------------------------ SWE-bench records

def swebench_record(task: Mapping[str, Any], rep: Optional[Mapping[str, Any]] = None,
                    cal: Optional[Mapping[str, Any]] = None, created_at: Optional[str] = None) -> Dict[str, Any]:
    """Convert one ForgeBench task (dict) into a SWE-bench-compatible instance.

    Core SWE-bench fields come first (``instance_id``, ``repo``, ``base_commit``,
    ``problem_statement``, ``hints_text``, ``created_at``, ``version``, ``patch``,
    ``test_patch``, ``FAIL_TO_PASS``, ``PASS_TO_PASS``, ``environment_setup_commit``);
    ForgeBench extras follow and are ignored by SWE-bench harnesses.
    """
    src = task.get("source") or {}
    md = task.get("metadata") or {}
    tests = task.get("tests") or {}
    workspace = task.get("workspace") or []
    framework = str(tests.get("framework") or "pytest")
    f2p, p2p, how = per_test_lists(task, rep)
    if f2p is None:
        ids = static_test_ids(tests.get("files"), framework)
        if rep is None or rep.get("original_fails"):
            # Upper bound: all hidden tests must pass after the fix; per-test status unknown.
            f2p, p2p, how = ids, [], "static_upper_bound"
        else:
            f2p, p2p, how = [], ids, "static"
    reqs = md.get("requirements") if isinstance(md.get("requirements"), list) else []
    statement = str(task.get("prompt", ""))
    if reqs and not all(str(r) in statement for r in reqs):
        statement = statement.rstrip() + "\n\nAcceptance criteria:\n" + "\n".join(f"- {r}" for r in reqs) + "\n"
    cert = ((rep or {}).get("details") or {}).get("certificate")
    return {
        "instance_id": task.get("task_id"),
        "repo": src.get("repo") or f"forgebench/{src.get('seed') or src.get('generator') or 'seeds'}",
        "base_commit": src.get("base_commit") or src.get("commit") or "",
        "problem_statement": statement,
        "hints_text": "",
        "created_at": src.get("created_at") or created_at or _now_iso(),
        "version": "forgebench-0.2",
        "environment_setup_commit": "",
        "patch": unified_patch(workspace, task.get("reference_solution")),
        "test_patch": unified_patch(workspace, tests.get("files")),
        "FAIL_TO_PASS": f2p,
        "PASS_TO_PASS": p2p,
        "test_list_source": how,
        # ForgeBench extras (ignored by SWE-bench harnesses)
        "title": task.get("title"),
        "language": task.get("language"),
        "kind": task.get("kind"),
        "origin": task.get("origin"),
        "parent_id": task.get("parent_id"),
        "family_id": md.get("family_id"),
        "tier": tier_of(task),
        "requirements": reqs,
        "ac_to_tests": md.get("ac_to_tests") if isinstance(md.get("ac_to_tests"), Mapping) else {},
        "difficulty": difficulty_of(task, cal),
        "irt_difficulty": ((cal or {}).get("details") or {}).get("irt_difficulty"),
        "mutation_score": mutation_score_of(rep),
        "amplified": isinstance(md.get("amplification"), Mapping),
        "test_framework": framework,
        "test_command": list(tests.get("command") or []),
        "workspace_files": [f.get("path") for f in workspace if isinstance(f, Mapping)],
        "certificate_sha256": (cert or {}).get("sha256") if isinstance(cert, Mapping) else None,
        "license": src.get("license"),
    }


# ------------------------------------------------------------------ datacard

def _pct(x: Optional[float]) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}%"


def _num(x: Any, nd: int = 3) -> str:
    return "n/a" if not isinstance(x, (int, float)) else (f"{x:.{nd}f}" if isinstance(x, float) else str(x))


def _md_table(counts: Mapping[str, Any], head: Tuple[str, str]) -> str:
    if not counts:
        return "_none_\n"
    lines = [f"| {head[0]} | {head[1]} |", "|---|---:|"]
    lines += [f"| {k} | {v} |" for k, v in counts.items()]
    return "\n".join(lines) + "\n"


def _size_category(n: int) -> str:
    return "n<1K" if n < 1000 else ("1K<n<10K" if n < 10_000 else "10K<n<100K")


def card_yaml(summary: Mapping[str, Any], configs: Sequence[Tuple[str, str]]) -> str:
    """HF dataset-card YAML front matter. ``configs`` = ``[(config_name, data_files path)]``."""
    counts = summary.get("counts") or {}
    tot = summary.get("totals") or {}
    langs = list((counts.get("language") or {}).keys()) or ["python"]
    lines = ["---", "license: other", "language:", "- en", "pretty_name: ForgeBench coding tasks",
             "task_categories:", "- text-generation", "tags:", "- code", "- software-engineering", "- swe-bench",
             "- program-repair", "- benchmark"]
    lines += [f"- {lang}" for lang in langs]
    lines += ["size_categories:", f"- {_size_category(int(tot.get('tasks') or 0))}", "configs:"]
    for i, (name, path) in enumerate(configs):
        lines.append(f"- config_name: {name}")
        if i == 0:
            lines.append("  default: true")
        lines += ["  data_files:", "  - split: test", f"    path: {path}"]
    lines.append("---")
    return "\n".join(lines) + "\n"


def render_datacard(summary: Mapping[str, Any], n_swebench: int,
                    configs: Optional[Sequence[Tuple[str, str]]] = None) -> str:
    tot, val, mut = summary["totals"], summary["validation"], summary["mutation"]
    var, cont, cal = summary["variants"], summary["contamination"], summary["calibration"]
    amp = summary.get("amplification") or {}
    tests = summary.get("tests") or {}
    reqs = summary.get("requirements") or {}
    ctl = summary.get("controls") or {}
    fam = summary.get("families") or {}
    det = summary.get("determinism") or {}
    counts = summary["counts"]
    run = summary.get("run") or {}
    licenses = summary.get("licenses", {})
    solver_rows = "\n".join(
        f"| {name}{' (control)' if s.get('control') else ''} | {s['attempts']} | {s['passed']} | {_pct(s['pass_rate'])} |"
        for name, s in summary.get("solvers", {}).items()) or "| - | 0 | 0 | n/a |"
    funnel = "\n".join(f"| {f['label']} | {f['count']} | {f['detail']} |" for f in summary.get("funnel", []))
    yaml = card_yaml(summary, configs or [("default", SWEBENCH_FILE)])
    seed = det.get("seed", run.get("seed"))
    profile = run.get("profile")
    repro = f"forgebench run --profile {profile} --seed {seed}" if profile else f"forgebench run --seed {seed}"
    return f"""{yaml}
# ForgeBench coding tasks

Run `{run.get('run_id') or run.get('name') or 'unnamed'}` (profile `{profile or 'custom'}`, seed `{seed}`).

## Purpose
ForgeBench is a proof-carrying coding task factory. It points at a codebase (bundled multi-module apps,
seed functions, a local repository or its git history) and mints realistic software-development tasks -
requirements, a reference solution and hidden tests - and *proves* every one of them before export.

## Dataset at a glance
| Metric | Value |
|---|---:|
| Tasks | {tot['tasks']} ({tot['base_tasks']} base + {tot['variants']} variants in {fam.get('families', 'n/a')} families) |
| Candidates validated | {tot['validated']} (valid {_pct(tot['valid_pct'])}) |
| SWE-bench records | {n_swebench} |
| Mutation score (mean / median) | {_pct(mut['mean'])} / {_pct(mut['median'])} |
| Tests auto-hardened (amplification) | {amp.get('hardened', 0)} tasks, +{amp.get('tests_added', 0)} tests |
| FAIL_TO_PASS / PASS_TO_PASS tests | {tests.get('fail_to_pass', 'n/a')} / {tests.get('pass_to_pass', 'n/a')} |
| Acceptance-criteria coverage | {_pct(reqs.get('coverage'))} of {reqs.get('acceptance_criteria', 0)} criteria |
| Controls (null / reference pass) | {ctl.get('null', {}).get('passed', 'n/a')}/{ctl.get('null', {}).get('attempts', 'n/a')} / {ctl.get('reference', {}).get('passed', 'n/a')}/{ctl.get('reference', {}).get('attempts', 'n/a')} |
| Contamination-flagged | {cont['flagged']} (threshold {cont['threshold']}) |
| Mean solver pass rate | {_pct(cal['mean_pass_rate'])} |
| tasks.jsonl SHA-256 | `{det.get('tasks_sha256') or 'n/a'}` |

### Pipeline funnel
| Stage | Tasks | Meaning |
|---|---:|---|
{funnel}

### Task kinds
{_md_table(counts.get('kind', {}), ('Kind', 'Tasks'))}
### Difficulty (from solver pass rates)
{_md_table(counts.get('difficulty', {}), ('Tier', 'Tasks'))}
### Bug types (bug-fix tasks)
{_md_table(counts.get('bug_type', {}), ('Bug type', 'Tasks'))}
### Variation tiers
{_md_table(var.get('by_tier', {}), ('Tier', 'Variants'))}
## Construction
1. **Generate.** Feature templates on bundled multi-module apps (e.g. "add discount codes to a shopping
   app"), bug injection into seed functions and into any local Python repo using its own tests, spec
   tasks, and bug-fix commits mined from git history. Provenance and licence are in `source`.
2. **Proof gate.** Each task runs in an isolated sandbox: the reference passes ({run.get('reruns', 3)} reruns,
   not flaky), the starting state fails, FAIL_TO_PASS / PASS_TO_PASS are measured per test, every
   acceptance criterion maps to a test, mutation score is measured, leakage and stub probes run, and a
   certificate (content hashes + verdicts) is recorded.
3. **Amplify.** Tasks whose mutation score is below {run.get('amplify_target', 'the target')} get extra hidden
   tests generated from surviving mutants (differential testing against the reference) and are re-validated.
4. **Vary.** Each valid task grows a family of variants across surface / structural / semantic tiers; every
   variant is validated again from scratch and linked by `parent_id` / `metadata.family_id`.
5. **Calibrate.** A solver ladder (null and reference controls, heuristic repair, optional local / API LLMs)
   attempts every task; pass rates give difficulty tiers, pass@k and an IRT (Rasch) difficulty.
6. **Screen.** MinHash similarity against bundled public-benchmark signatures (contamination) and a
   parent-vs-variant consistency probe (memorisation).

## Validation guarantees
For every exported task: the untouched workspace **fails** the hidden tests; the workspace with the
reference overlaid **passes** them on every rerun; the null solver fails and the reference solver passes
during calibration (controls); the mutation score is recorded (dataset mean {_pct(mut['mean'])},
{mut['mutants_killed']} of {mut['mutants_total']} mutants killed). Validation yield over all candidates:
reference passes {_pct(val['yield']['reference_passes'])}, original fails {_pct(val['yield']['original_fails'])},
not flaky {_pct(val['yield']['not_flaky'])}, valid {_pct(val['yield']['valid'])}.

### Solver results
| Solver | Attempts | Passed | Pass rate |
|---|---:|---:|---:|
{solver_rows}

## Files
| File | Content |
|---|---|
| `tasks.jsonl` | Full ForgeBench task records (`forgebench.models.Task`) |
| `validation.jsonl` | One `ValidationReport` per candidate (verdict, reasons, mutation score, F2P/P2P, certificate) |
| `calibration.jsonl` | One `CalibrationResult` per calibrated task (attempts, pass rate, pass@k, IRT, contamination) |
| `summary.json` | Aggregate statistics (dashboard + EVIDENCE.md) |
| `{SWEBENCH_FILE}` | SWE-bench-compatible instances: `instance_id`, `problem_statement`, `patch`, `test_patch`, `FAIL_TO_PASS`, `PASS_TO_PASS` |
| `EVIDENCE.md` | Different / Reliable / Repeatable evidence with real numbers |

`test_list_source` says where `FAIL_TO_PASS` / `PASS_TO_PASS` come from: `metadata` / `validation` are measured
per test by the proof gate; `static_upper_bound` lists every hidden test found by static parsing.

## Limitations
- Bundled apps and seed functions are small; tasks are shorter than large real-world issues. Mined tasks
  depend on which repositories are supplied.
- Synthetic bugs come from a fixed operator library, so their distribution is not the natural distribution
  of human bugs.
- Difficulty is relative to the solver ladder of this run; adding stronger solvers moves tasks between tiers.
- A mutation score below 100% means some plausible wrong solutions could still pass the hidden tests.
- Contamination checking compares against bundled signatures only; it cannot prove absence from training data.

## Licence
Dataset annotations are released under CC-BY-4.0. Code in workspaces, reference solutions and tests keeps
the licence of its source, recorded per task in `source.license`:

{_md_table(licenses, ('Source licence', 'Tasks'))}
## Reproduce
```bash
{repro}
forgebench verify-repro --profile {profile or 'demo'} --seed {seed}
```
ForgeBench {run.get('forgebench_version', '0.2.0')} · Python {run.get('python', platform.python_version())} ·
code fingerprint `{(det.get('code_fingerprint') or 'n/a')[:16]}`.
"""


# ------------------------------------------------------------------ main API

def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def _write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> int:
    lines = [json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows]
    _write_text(path, "".join(line + "\n" for line in lines))
    return len(lines)


def swebench_records(T: List[Dict[str, Any]], R: Mapping[str, Dict[str, Any]], C: Mapping[str, Dict[str, Any]],
                     threshold: float, include: str = "valid_clean", created_at: Optional[str] = None
                     ) -> List[Dict[str, Any]]:
    out = []
    for t in T:
        i = t["task_id"]
        rep, cal = R.get(i), C.get(i)
        if include != "all" and R and not is_valid(rep):
            continue
        if include == "valid_clean" and is_contaminated(cal, threshold):
            continue
        out.append(swebench_record(t, rep, cal, created_at=created_at))
    return out


def export_dataset(tasks: Any, reports: Any = None, calibrations: Any = None, out_dir: PathLike = ".",
                   run_meta: Optional[Mapping[str, Any]] = None,
                   contamination_threshold: Optional[float] = None,
                   swebench_include: str = "valid_clean",
                   extras: Optional[Mapping[str, Any]] = None,
                   rejected: Optional[Sequence[Mapping[str, Any]]] = None) -> Dict[str, Any]:
    """Write the dataset files for one run and return the summary dict.

    ``swebench_include``: ``"valid_clean"`` (default: valid and not contamination-flagged),
    ``"valid"`` or ``"all"``. ``tasks.jsonl`` is written in the given order (the
    pipeline passes a deterministic order) and its SHA-256 goes into
    ``summary["determinism"]["tasks_sha256"]``.
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    T = _as_dict_list(tasks)
    R = _by_id(reports)
    C = _by_id(calibrations)
    meta = dict(run_meta or {})
    meta.setdefault("name", out.resolve().name)
    meta.setdefault("python", platform.python_version())
    summary = compute_summary(T, R, C, run_meta=meta, contamination_threshold=contamination_threshold,
                              extras=extras, rejected=rejected)
    thr = summary["contamination"]["threshold"]

    order = [t["task_id"] for t in T]
    in_order = set(order)
    _write_jsonl(out / "tasks.jsonl", T)
    _write_jsonl(out / "validation.jsonl", [R[i] for i in order if i in R] + [r for i, r in R.items() if i not in in_order])
    _write_jsonl(out / "calibration.jsonl", [C[i] for i in order if i in C] + [c for i, c in C.items() if i not in in_order])
    summary["determinism"]["tasks_sha256"] = _sha256_file(out / "tasks.jsonl")
    summary["determinism"]["tasks_jsonl_bytes"] = (out / "tasks.jsonl").stat().st_size

    swe = swebench_records(T, R, C, thr, include=swebench_include, created_at=summary["generated_at"])
    _write_jsonl(out / SWEBENCH_FILE, swe)
    summary["totals"]["swebench_records"] = len(swe)
    summary["files"] = list(EXPORT_FILES)

    _write_text(out / "summary.json", json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    _write_text(out / "datacard.md", render_datacard(summary, len(swe)))
    return summary


__all__ = [
    "export_dataset", "compute_summary", "swebench_record", "swebench_records", "render_datacard", "card_yaml",
    "bug_type_of", "variator_of", "tier_of", "variation_of", "difficulty_of", "mutation_score_of", "is_valid",
    "is_contaminated", "per_test_lists", "ac_ids", "EXPORT_FILES", "SWEBENCH_FILE", "file_diffs",
]
