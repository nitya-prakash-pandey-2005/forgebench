"""Dataset report card: one JSON dict that summarises a run for EVIDENCE.md and the dashboard.

``build(tasks, reports, calibrations)`` accepts model objects or plain dicts (as read
from ``tasks.jsonl`` / ``validation.jsonl`` / ``calibration.jsonl``) and never raises on
missing or partial fields: absent data is reported as ``None`` / ``n = 0`` with a note,
never as a made-up number.

Sections: counts (kind, language, origin, difficulty, tier, domain, generator),
validity, mutation score distribution, amplification, AC coverage, FAIL_TO_PASS /
PASS_TO_PASS totals, solver ladder with pass@k, IRT summary (if fitted), near-duplicate
screen (if run), memorisation probe (if passed in), and the **false-pass audit**: tasks
that a weak solver (``null`` control or ``heuristic``) passes, flagged for expert review.
A heuristic pass whose patch is equivalent to the reference (``matches_reference``) is
listed as "genuine pattern fix" and excluded from the false-pass rate; any other pass is
a candidate false pass (weak tests or an alternative fix: an expert decides).
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from .metrics import is_control, mean_pass_at_k, quantile

SCHEMA = "forgebench.report_card/v1"
WEAK_SOLVERS = ("heuristic",)
MUTATION_BINS = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)
SCREEN_LABEL = "near-duplicate screen (MinHash, signatures only)"


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _val(x: Any) -> Any:
    return getattr(x, "value", x)


def _dict(x: Any) -> Dict[str, Any]:
    return x if isinstance(x, dict) else {}


def _list(x: Any) -> List[Any]:
    return list(x) if isinstance(x, (list, tuple)) else []


def _counts(values: Iterable[Any]) -> Dict[str, int]:
    c = Counter(str(v) for v in values)
    return {k: c[k] for k in sorted(c)}


def _dist(values: Sequence[float]) -> Dict[str, Any]:
    vals = sorted(float(v) for v in values)
    if not vals:
        return {"n": 0}
    return {"n": len(vals), "min": round(vals[0], 4), "p25": round(quantile(vals, 0.25), 4),
            "median": round(quantile(vals, 0.5), 4), "p75": round(quantile(vals, 0.75), 4),
            "max": round(vals[-1], 4), "mean": round(sum(vals) / len(vals), 4)}


def _tier(task: Any) -> str:
    meta = _dict(_get(task, "metadata", {}))
    var = _dict(meta.get("variation"))
    if var.get("tier"):
        return str(var["tier"])
    for tag in _list(_get(task, "tags", [])):
        if isinstance(tag, str) and tag.startswith("tier:"):
            return tag.split(":", 1)[1]
    return "original"


def _ac_coverage(task: Any, report: Any) -> Optional[Dict[str, Any]]:
    """``{total, covered}`` from the validator's ``details.ac_coverage`` or the task's ``ac_to_tests``."""
    det = _dict(_get(report, "details", {}))
    acc = det.get("ac_coverage")
    if isinstance(acc, dict):
        total = acc.get("total", acc.get("n_acs"))
        covered = acc.get("covered", acc.get("n_covered"))
        if isinstance(total, int) and isinstance(covered, int):
            return {"total": total, "covered": covered, "source": "validator"}
        per = acc.get("per_ac") or acc.get("map")
        if isinstance(per, dict) and per:
            return {"total": len(per), "covered": sum(1 for v in per.values() if v), "source": "validator"}
    meta = _dict(_get(task, "metadata", {}))
    reqs = [r for r in _list(meta.get("requirements")) if isinstance(r, str)]
    ac_map = _dict(meta.get("ac_to_tests"))
    ids = {r.split(":", 1)[0].strip() for r in reqs if r.strip().upper().startswith("AC") and ":" in r}
    ids |= set(ac_map)
    if not ids:
        return None
    return {"total": len(ids), "covered": sum(1 for a in ids if _list(ac_map.get(a))), "source": "task metadata"}


def _test_ids(task: Any, report: Any, key: str) -> Optional[List[str]]:
    det = _dict(_get(report, "details", {}))
    if isinstance(det.get(key), list):
        return [str(x) for x in det[key]]
    meta = _dict(_get(task, "metadata", {}))
    if isinstance(meta.get(key), list):
        return [str(x) for x in meta[key]]
    return None


def _solver_records(cal: Any) -> Dict[str, Dict[str, Any]]:
    """``{solver: {n, c, control, modes, matches_reference: [bool]}}`` from details or attempts."""
    out: Dict[str, Dict[str, Any]] = {}
    per = _dict(_dict(_get(cal, "details", {})).get("solvers"))
    if per:
        for name, d in per.items():
            if not isinstance(d, dict):
                continue
            atts = [a for a in _list(d.get("attempts")) if isinstance(a, dict)]
            out[str(name)] = {"n": int(d.get("n") or 0), "c": int(d.get("c") or 0),
                              "control": bool(d.get("control", is_control(name))),
                              "modes": _dict(d.get("modes")),
                              "matches_reference": [a.get("matches_reference") for a in atts if a.get("passed")]}
        return out
    for a in _list(_get(cal, "attempts", [])):
        name = str(_get(a, "solver", "?"))
        err = str(_get(a, "error", "") or "")
        rec = out.setdefault(name, {"n": 0, "c": 0, "control": is_control(name), "modes": {},
                                    "matches_reference": []})
        if err.startswith("backend_error"):
            continue
        rec["n"] += 1
        if _get(a, "passed", False):
            rec["c"] += 1
            rec["matches_reference"].append(None)
    return out


def _base(name: str) -> str:
    return name.split(":", 1)[0].split("#", 1)[0].split("@", 1)[0].strip().lower()


def build(tasks: Iterable[Any], reports: Iterable[Any], calibrations: Iterable[Any],
          irt: Optional[Mapping[str, Any]] = None, memorization: Optional[Mapping[str, Any]] = None,
          diversity: Optional[Mapping[str, Any]] = None, min_mutation_score: float = 0.6,
          weak_solvers: Sequence[str] = WEAK_SOLVERS) -> Dict[str, Any]:
    """Per-dataset report card (see module docstring). Robust to missing / partial fields."""
    tasks = [t for t in (tasks or []) if t is not None]
    reports = [r for r in (reports or []) if r is not None]
    cals = [c for c in (calibrations or []) if c is not None]
    rep_by = {str(_get(r, "task_id")): r for r in reports if _get(r, "task_id")}
    cal_by = {str(_get(c, "task_id")): c for c in cals if _get(c, "task_id")}
    ids = [str(_get(t, "task_id", "")) for t in tasks]
    notes: List[str] = []

    # ---------------------------------------------------------------- counts
    def difficulty(t: Any) -> str:
        c = cal_by.get(str(_get(t, "task_id")))
        d = _get(c, "difficulty") if c is not None else None
        d = d if d is not None else _get(t, "difficulty")
        return str(_val(d)) if d is not None else "uncalibrated"

    def domain(t: Any) -> str:
        meta = _dict(_get(t, "metadata", {}))
        if meta.get("domain"):
            return str(meta["domain"])
        return "unknown"

    counts = {
        "tasks": len(tasks),
        "kind": _counts(_val(_get(t, "kind", "unknown")) for t in tasks),
        "language": _counts(_val(_get(t, "language", "unknown")) for t in tasks),
        "origin": _counts(_val(_get(t, "origin", "unknown")) for t in tasks),
        "difficulty": _counts(difficulty(t) for t in tasks),
        "tier": _counts(_tier(t) for t in tasks),
        "domain": _counts(domain(t) for t in tasks),
        "generator": _counts(_dict(_get(t, "source", {})).get("generator", "unknown") for t in tasks),
        "families": len({str(_dict(_get(t, "metadata", {})).get("family_id") or _get(t, "parent_id")
                             or _get(t, "task_id")) for t in tasks}),
    }

    # ---------------------------------------------------------------- validity
    reported = [rep_by[i] for i in ids if i in rep_by]
    n_valid = sum(1 for r in reported if _get(r, "valid", False))
    reasons = Counter()
    checks: Dict[str, List[int]] = {}
    for r in reported:
        for why in _list(_get(r, "reasons", [])):
            reasons[str(why).split(":", 1)[0][:80]] += 1
        for name, chk in _dict(_dict(_get(r, "details", {})).get("checks")).items():
            ok = chk.get("ok") if isinstance(chk, dict) else chk
            if isinstance(ok, bool):
                s = checks.setdefault(str(name), [0, 0])
                s[0] += int(ok)
                s[1] += 1
    validity = {
        "reports": len(reported), "tasks_without_report": len(ids) - len(reported), "valid": n_valid,
        "valid_rate": round(n_valid / len(reported), 4) if reported else None,
        "flaky": sum(1 for r in reported if _get(r, "flaky", False)),
        "reference_passes": sum(1 for r in reported if _get(r, "reference_passes", False)),
        "original_fails": sum(1 for r in reported if _get(r, "original_fails", False)),
        "top_reasons": dict(reasons.most_common(8)),
        "checks": {k: {"passed": v[0], "total": v[1], "rate": round(v[0] / v[1], 4)} for k, v in sorted(checks.items())},
    }
    if not reported:
        notes.append("no validation reports: validity is unknown, not zero")

    # ---------------------------------------------------------------- mutation + amplification
    scores = [float(_get(r, "mutation_score")) for r in reported
              if isinstance(_get(r, "mutation_score"), (int, float))]
    hist = {}
    for lo, hi in zip(MUTATION_BINS, MUTATION_BINS[1:]):
        last = hi >= 1.0
        hist[f"{lo:.1f}-{hi:.1f}"] = sum(1 for s in scores if lo <= s < hi or (last and s == hi))
    weak = sorted(str(_get(r, "task_id")) for r in reported if isinstance(_get(r, "mutation_score"), (int, float))
                  and float(_get(r, "mutation_score")) < min_mutation_score)
    mutation = dict(_dist(scores), histogram=hist, threshold=min_mutation_score, below_threshold=len(weak),
                    below_threshold_ids=weak[:50],
                    mutants_total=sum(int(_get(r, "mutants_total", 0) or 0) for r in reported),
                    mutants_killed=sum(int(_get(r, "mutants_killed", 0) or 0) for r in reported))
    amp_before, amp_after, amp_added = [], [], 0
    for t in tasks:
        r = rep_by.get(str(_get(t, "task_id")))
        amp = _dict(_dict(_get(r, "details", {})).get("amplification")) or \
            _dict(_dict(_get(t, "metadata", {})).get("amplification"))
        if isinstance(amp.get("before"), (int, float)) and isinstance(amp.get("after"), (int, float)):
            amp_before.append(float(amp["before"]))
            amp_after.append(float(amp["after"]))
            added = amp.get("added_tests")
            amp_added += len(added) if isinstance(added, list) else int(added or 0) if isinstance(added, int) else 0
    amplification = {"tasks_amplified": len(amp_before), "tests_added": amp_added,
                     "mean_before": round(sum(amp_before) / len(amp_before), 4) if amp_before else None,
                     "mean_after": round(sum(amp_after) / len(amp_after), 4) if amp_after else None}

    # ---------------------------------------------------------------- AC coverage + F2P / P2P
    acs = [a for a in (_ac_coverage(t, rep_by.get(str(_get(t, "task_id")))) for t in tasks) if a]
    ac_total = sum(a["total"] for a in acs)
    ac_cov = sum(a["covered"] for a in acs)
    ac_coverage = {"tasks_with_acs": len(acs), "acs_total": ac_total, "acs_covered": ac_cov,
                   "coverage": round(ac_cov / ac_total, 4) if ac_total else None,
                   "tasks_fully_covered": sum(1 for a in acs if a["total"] and a["covered"] == a["total"])}
    f2p_n = p2p_n = known = 0
    no_f2p = []
    for t in tasks:
        tid = str(_get(t, "task_id"))
        f2p = _test_ids(t, rep_by.get(tid), "fail_to_pass")
        p2p = _test_ids(t, rep_by.get(tid), "pass_to_pass")
        if f2p is None and p2p is None:
            continue
        known += 1
        f2p_n += len(f2p or [])
        p2p_n += len(p2p or [])
        if not f2p:
            no_f2p.append(tid)
    tests = {"tasks_with_test_ids": known, "fail_to_pass_total": f2p_n, "pass_to_pass_total": p2p_n,
             "tasks_without_fail_to_pass": sorted(no_f2p)[:50]}

    # ---------------------------------------------------------------- solver ladder
    per_solver: Dict[str, Dict[str, Any]] = {}
    recs_by_task = {tid: _solver_records(cal_by[tid]) for tid in ids if tid in cal_by}
    for tid, recs in recs_by_task.items():
        for name, r in recs.items():
            s = per_solver.setdefault(name, {"control": r["control"], "pairs": [], "modes": Counter(), "tasks": 0})
            s["tasks"] += 1
            if r["n"] > 0:
                s["pairs"].append((r["n"], r["c"]))
            s["modes"].update({str(k): int(v) for k, v in r["modes"].items()})
    ladder = []
    for name, s in per_solver.items():
        pairs = s["pairs"]
        ks = sorted({1} | {k for k in (2, 5, 10) if pairs and all(n >= k for n, _c in pairs)})
        ladder.append({
            "solver": name, "control": s["control"], "tasks": s["tasks"], "graded_tasks": len(pairs),
            "solved_tasks": sum(1 for n, c in pairs if c > 0),
            "pass_rate": round(sum(c / n for n, c in pairs) / len(pairs), 4) if pairs else None,
            "pass_at_k": {str(k): (round(v, 4) if v is not None else None)
                          for k in ks for v in [mean_pass_at_k(pairs, k)]} if pairs else {},
            "modes": dict(sorted(s["modes"].items())),
        })
    ladder.sort(key=lambda e: (e["pass_rate"] is None, e["pass_rate"] if e["pass_rate"] is not None else 0,
                               e["solver"]))
    if not cals:
        notes.append("no calibration results: solver ladder, IRT and screen sections are empty")

    # ---------------------------------------------------------------- IRT
    irt_block: Dict[str, Any] = {"available": False}
    if irt and isinstance(irt.get("task_difficulty"), dict) and irt["task_difficulty"]:
        b = [float(v) for v in irt["task_difficulty"].values() if isinstance(v, (int, float))]
        irt_block = {"available": True, "source": "fit", "tasks": len(b), "difficulty": _dist(b),
                     "solver_ability": {k: (round(v, 3) if isinstance(v, (int, float)) else v)
                                        for k, v in sorted(_dict(irt.get("solver_ability")).items())},
                     "converged": irt.get("converged")}
    else:
        b = [float(_dict(_get(c, "details", {})).get("irt_difficulty")) for c in cals
             if isinstance(_dict(_get(c, "details", {})).get("irt_difficulty"), (int, float))]
        if b:
            irt_block = {"available": True, "source": "calibration details", "tasks": len(b), "difficulty": _dist(b)}
        elif cals:
            try:  # analysis order in the pipeline may run the card before IRT is attached: fit here
                from .irt import fit_from_calibrations
                fit = fit_from_calibrations(cals)
                tb = [float(v) for v in (fit.get("task_difficulty") or {}).values() if isinstance(v, (int, float))]
                if tb and int(fit.get("n_solvers") or 0) >= 1:
                    irt_block = {"available": True, "source": "fit (computed by report card)", "tasks": len(tb),
                                 "difficulty": _dist(tb), "converged": fit.get("converged"),
                                 "solver_ability": {k: (round(v, 3) if isinstance(v, (int, float)) else v)
                                                    for k, v in sorted(_dict(fit.get("solver_ability")).items())}}
            except Exception as exc:  # noqa: BLE001
                irt_block = {"available": False, "error": f"{type(exc).__name__}: {exc}"[:200]}

    # ---------------------------------------------------------------- near-duplicate screen
    screened, flagged, top = 0, [], []
    for tid in ids:
        c = cal_by.get(tid)
        if c is None:
            continue
        m = _dict(_dict(_get(c, "details", {})).get("contamination_match"))
        score = m.get("score", _get(c, "contamination_score"))
        if not m and not _get(c, "contamination_score"):
            continue
        if m.get("note") or m.get("error"):
            continue
        screened += 1
        hit = bool(m.get("contaminated", _get(c, "contaminated", False)))
        if hit:
            flagged.append(tid)
        if isinstance(score, (int, float)):
            top.append({"task_id": tid, "score": round(float(score), 4), "nearest": m.get("id"),
                        "source": m.get("source"), "code_similarity": m.get("code_similarity")})
    top.sort(key=lambda r: (-r["score"], r["task_id"]))
    corpora: List[Dict[str, Any]] = []
    threshold = None
    try:
        from .contamination import ContaminationChecker
        chk = ContaminationChecker()
        info = chk.corpus_info()
        threshold = chk.threshold
        corpora = [{k: s.get(k) for k in ("name", "license", "items")} for s in info.get("sources") or []]
    except Exception:  # noqa: BLE001 - report card must not fail on the screen
        pass
    screen = {"label": SCREEN_LABEL, "corpora": corpora, "threshold": threshold, "screened": screened,
              "flagged": len(flagged), "flagged_ids": sorted(flagged),
              "max_score": top[0]["score"] if top else None, "top": top[:5],
              "wording": ("A near-duplicate screen against hashed signatures of public benchmarks. A low score "
                          "does not prove a task is contamination-free: paraphrases can evade n-gram screens.")}

    # ---------------------------------------------------------------- false-pass audit
    weak_bases = {_base(w) for w in weak_solvers}
    audit: List[Dict[str, Any]] = []
    genuine: List[Dict[str, Any]] = []
    audited = 0
    for tid in ids:
        recs = recs_by_task.get(tid)
        if not recs:
            continue
        audited += 1
        for name, r in sorted(recs.items()):
            base = _base(name)
            if r["c"] <= 0:
                continue
            if base == "null":
                audit.append({"task_id": tid, "solver": name, "reason": "untouched workspace passes the hidden "
                              "tests (null control): task is trivial or tests do not test the change"})
            elif base in weak_bases and not r["control"]:
                matches = [m for m in r["matches_reference"] if m is not None]
                if matches and all(matches):
                    genuine.append({"task_id": tid, "solver": name})
                else:
                    audit.append({"task_id": tid, "solver": name,
                                  "reason": ("weak-solver patch passes but differs from the reference: weak tests "
                                             "or an alternative valid fix; expert review"
                                             if matches else "weak-solver patch passes (no reference comparison "
                                             "recorded); expert review")})
    flagged_tasks = sorted({a["task_id"] for a in audit})
    false_pass = {"weak_solvers": sorted(weak_bases | {"null"}), "audited_tasks": audited,
                  "flagged_tasks": len(flagged_tasks),
                  "false_pass_rate": round(len(flagged_tasks) / audited, 4) if audited else None,
                  "items": audit, "genuine_pattern_fixes": genuine,
                  "definition": ("share of calibrated tasks that the null control or a weak baseline passes with "
                                 "a patch not equivalent to the reference; each is queued for expert review")}

    review = sorted(set(flagged_tasks) | set(flagged) | set(weak))
    card: Dict[str, Any] = {
        "schema": SCHEMA, "counts": counts, "validity": validity, "mutation": mutation,
        "amplification": amplification, "ac_coverage": ac_coverage, "tests": tests,
        "solver_ladder": ladder, "irt": irt_block, "near_duplicate_screen": screen,
        "false_pass_audit": false_pass, "review_queue": review, "notes": notes,
    }
    if not memorization and tasks and cals:
        try:
            from .memorization import probe
            memorization = probe(tasks, cals)
        except Exception:  # noqa: BLE001
            memorization = None
    if memorization:
        card["memorization"] = {k: memorization.get(k) for k in ("n_pairs", "summary", "flagged_families", "caveat")}
    if diversity:
        card["diversity"] = dict(diversity)
    return card
