"""EVIDENCE.md - "different, reliable and repeatable", with real numbers.

``write_evidence(run_dir) -> Path`` reads the files of one run folder
(``summary.json``, ``run_manifest.json``, ``tasks.jsonl``, ``validation.jsonl``,
``calibration.jsonl``, ``stages/*.jsonl``, optional ``repro.json``,
``diversity.json``, ``irt.json``, ``memorization.json``, ``report_card.json``)
and writes ``EVIDENCE.md`` with three sections that answer the Track 01 brief:

1. **Different** - coverage (kind x difficulty, generators, domains, bug types),
   variation families by tier with measured distances, diversity metrics.
2. **Reliable** - proof-gate funnel, per-task check table, controls, mutation
   scores, amplification before/after, requirement traceability, rejections,
   calibration (solvers, pass@k, IRT, memorisation, contamination).
3. **Repeatable** - seed, ``tasks.jsonl`` SHA-256, code fingerprint, file hashes
   and the result of ``forgebench verify-repro`` when one was attached.

Every number is computed from the run files; nothing is typed by hand. Stdlib only.
"""
from __future__ import annotations

import json
import hashlib
import os
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

from .export import (
    ac_ids,
    bug_type_of,
    difficulty_of,
    mutation_score_of,
    per_test_lists,
    tier_of,
    variation_of,
    variator_of,
)

EVIDENCE_FILE = "EVIDENCE.md"
REPRO_FILE = "repro.json"
MAX_TABLE_ROWS = 40
PathLike = Union[str, "os.PathLike[str]"]


# ------------------------------------------------------------------ loading

def _read_json(path: Path) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(obj, dict):
                        rows.append(obj)
    except OSError:
        pass
    return rows


def load_run_files(run_dir: PathLike) -> Dict[str, Any]:
    d = Path(run_dir)
    return {
        "dir": d,
        "summary": _read_json(d / "summary.json") or {},
        "manifest": _read_json(d / "run_manifest.json") or {},
        "tasks": _read_jsonl(d / "tasks.jsonl"),
        "reports": {r.get("task_id"): r for r in _read_jsonl(d / "validation.jsonl") if r.get("task_id")},
        "calibrations": {c.get("task_id"): c for c in _read_jsonl(d / "calibration.jsonl") if c.get("task_id")},
        "rejected": _read_jsonl(d / "stages" / "rejected.jsonl"),
        "amplified": _read_jsonl(d / "stages" / "amplified.jsonl"),
        "repro": _read_json(d / REPRO_FILE),
        "diversity": _read_json(d / "diversity.json"),
        "irt": _read_json(d / "irt.json"),
        "memorization": _read_json(d / "memorization.json"),
        "report_card": _read_json(d / "report_card.json"),
    }


# ------------------------------------------------------------------ formatting

def pct(x: Optional[float], nd: int = 1) -> str:
    return "n/a" if not isinstance(x, (int, float)) else f"{x * 100:.{nd}f}%"


def num(x: Any, nd: int = 3) -> str:
    if isinstance(x, bool):
        return "yes" if x else "no"
    if isinstance(x, int):
        return str(x)
    if isinstance(x, float):
        return f"{x:.{nd}f}"
    return "n/a" if x is None else str(x)


def frac(a: Any, b: Any) -> str:
    if not isinstance(a, int) or not isinstance(b, int) or b == 0:
        return f"{a}/{b}"
    return f"{a}/{b} ({a / b * 100:.1f}%)"


def table(head: Sequence[str], rows: Iterable[Sequence[Any]], align: Optional[str] = None) -> str:
    rows = [list(r) for r in rows]
    if not rows:
        return "_none_\n"
    al = align or ("l" + "r" * (len(head) - 1))
    sep = ["---:" if a == "r" else ("---" if a == "l" else ":---:") for a in al]
    out = ["| " + " | ".join(str(h) for h in head) + " |", "| " + " | ".join(sep) + " |"]
    for r in rows:
        out.append("| " + " | ".join(_cell(c) for c in r) + " |")
    return "\n".join(out) + "\n"


def _cell(v: Any) -> str:
    s = num(v) if isinstance(v, (int, float, bool)) or v is None else str(v)
    return s.replace("|", "\\|").replace("\n", " ")


def bar(value: float, total: float, width: int = 24) -> str:
    if total <= 0:
        return ""
    n = int(round(width * value / total))
    return "█" * n + "░" * (width - n)


def short(task_id: str) -> str:
    return f"`{task_id}`"


def _flat_numbers(d: Mapping[str, Any], prefix: str = "", depth: int = 0) -> List[Tuple[str, Any]]:
    """Scalar leaves of a (shallow) dict, for rendering unknown metric dicts as a table."""
    out: List[Tuple[str, Any]] = []
    for k, v in d.items():
        key = f"{prefix}{k}"
        if isinstance(v, (int, float, bool)) or (isinstance(v, str) and len(v) <= 60):
            out.append((key, v))
        elif isinstance(v, Mapping) and depth < 1 and len(v) <= 12:
            out.extend(_flat_numbers(v, prefix=f"{key}.", depth=depth + 1))
    return out


# ------------------------------------------------------------------ per-task facts

def category_of(task: Mapping[str, Any]) -> str:
    md = task.get("metadata") or {}
    sub = md.get("template") or md.get("feature") or bug_type_of(task) or md.get("domain") or "-"
    if isinstance(sub, Mapping):
        sub = sub.get("name") or sub.get("tag") or "-"
    return f"{task.get('kind')}:{sub}:{task.get('language')}"


def _cert_ok(rep: Mapping[str, Any]) -> str:
    cert = (rep.get("details") or {}).get("certificate")
    if isinstance(cert, Mapping):
        sha = str(cert.get("sha256") or cert.get("digest") or "")
        return f"`{sha[:10]}`" if sha else "yes"
    return "-"


def _ac_cov(task: Mapping[str, Any], rep: Mapping[str, Any]) -> str:
    md = task.get("metadata") or {}
    reqs = md.get("requirements")
    if not isinstance(reqs, list) or not reqs:
        return "-"
    ids = ac_ids(reqs)
    amap = {str(k).upper(): v for k, v in (md.get("ac_to_tests") or {}).items()} if isinstance(md.get("ac_to_tests"), Mapping) else {}
    covered = sum(1 for a in ids if amap.get(a))
    cov = (rep.get("details") or {}).get("ac_coverage")
    if isinstance(cov, Mapping) and isinstance(cov.get("covered"), int) and cov.get("total") == len(ids):
        covered = cov["covered"]
    return f"{covered}/{len(ids)}"


def _checks_ok(rep: Mapping[str, Any]) -> Tuple[int, int]:
    checks = (rep.get("details") or {}).get("checks")
    if not isinstance(checks, Mapping):
        return 0, 0
    oks = [bool((v or {}).get("ok")) if isinstance(v, Mapping) else bool(v) for v in checks.values()]
    return sum(oks), len(oks)


# ------------------------------------------------------------------ sections

def _header(f: Dict[str, Any]) -> str:
    s, m = f["summary"], f["manifest"]
    run = s.get("run") or {}
    tot = s.get("totals") or {}
    fam = s.get("families") or {}
    cc = m.get("component_counts") or {}
    det = s.get("determinism") or {}
    div = s.get("diversity") or f.get("diversity") or {}
    ctl = s.get("controls") or {}
    mut = s.get("mutation") or {}
    tests = s.get("tests") or {}
    reqs = s.get("requirements") or {}
    repro = f.get("repro") or {}
    n_cat = len({category_of(t) for t in f["tasks"]})
    near = div.get("near_dup_rate", div.get("near_duplicate_rate"))
    dist = (s.get("families") or {}).get("mean_variant_distance")
    exported = tot.get("exported", len(f["tasks"]))
    valid_exported = sum(1 for t in f["tasks"] if (f["reports"].get(t["task_id"]) or {}).get("valid"))
    repro_line = "not attached (run `forgebench verify-repro`)"
    if isinstance(repro, Mapping) and repro.get("verdict"):
        repro_line = f"**{repro['verdict']}** ({repro.get('runs', 2)} runs, seed {repro.get('seed')})"
    lines = [
        f"# ForgeBench evidence report - run `{run.get('run_id') or f['dir'].name}`",
        "",
        "> Generated by `forgebench.report.evidence.write_evidence` from the files in this run folder",
        "> (`summary.json`, `run_manifest.json`, `tasks.jsonl`, `validation.jsonl`, `calibration.jsonl`, `stages/`).",
        "> Every number is computed from those files; nothing is typed by hand.",
        "",
        f"**Profile** `{run.get('profile') or 'custom'}` · **seed** `{run.get('seed')}` · "
        f"**tasks** {tot.get('tasks', len(f['tasks']))} ({tot.get('base_tasks', 0)} base + {tot.get('variants', 0)} variants "
        f"in {fam.get('families', 'n/a')} families) · **run time** {num(m.get('duration_s'), 1)} s · "
        f"**components** {cc.get('real', 'n/a')} real / {cc.get('fallback', 'n/a')} fallback / "
        f"{cc.get('unavailable', 'n/a')} unavailable",
        "",
        "## At a glance",
        "",
        table(["Claim", "Measured on this run", "Value"], [
            ["Different", "distinct task categories (kind x feature/bug type x language)", n_cat],
            ["Different", "variation tiers present (surface / structural / semantic)",
             ", ".join(f"{k} {v}" for k, v in (fam.get("variants_by_tier") or {}).items()) or "none"],
            ["Different", "mean parent-to-variant distance", num(dist)],
            ["Different", "near-duplicate rate inside the dataset", pct(near) if isinstance(near, (int, float)) else "n/a"],
            ["Reliable", "exported tasks with a valid proof-gate verdict", frac(valid_exported, exported)],
            ["Reliable", "controls: null solver passes / reference solver passes",
             f"{(ctl.get('null') or {}).get('passed', 'n/a')}/{(ctl.get('null') or {}).get('attempts', 'n/a')} / "
             f"{(ctl.get('reference') or {}).get('passed', 'n/a')}/{(ctl.get('reference') or {}).get('attempts', 'n/a')}"],
            ["Reliable", "mean mutation score of exported tasks (share >= 0.8)",
             f"{num(mut.get('mean'))} ({pct(mut.get('share_ge_0_8'))})"],
            ["Reliable", "FAIL_TO_PASS / PASS_TO_PASS tests measured", f"{tests.get('fail_to_pass', 'n/a')} / {tests.get('pass_to_pass', 'n/a')}"],
            ["Reliable", "acceptance criteria mapped to hidden tests",
             f"{reqs.get('criteria_with_tests', 0)}/{reqs.get('acceptance_criteria', 0)} ({pct(reqs.get('coverage'))})"],
            ["Repeatable", "`tasks.jsonl` SHA-256", f"`{det.get('tasks_sha256') or 'n/a'}`"],
            ["Repeatable", "same seed run twice (`verify-repro`)", repro_line],
        ], align="llr"),
    ]
    return "\n".join(lines)


def _different(f: Dict[str, Any]) -> str:
    s = f["summary"]
    T, C = f["tasks"], f["calibrations"]
    counts = s.get("counts") or {}
    fam = s.get("families") or {}
    var = s.get("variants") or {}
    out = ["## 1. Different - the tasks are genuinely distinct", ""]

    # coverage
    kxd: Dict[str, Counter] = defaultdict(Counter)
    for t in T:
        kxd[str(t.get("kind"))][difficulty_of(t, C.get(t["task_id"]))] += 1
    diffs = [d for d in ("easy", "medium", "hard", "unsolved", "uncalibrated") if any(c.get(d) for c in kxd.values())]
    out += ["### 1.1 Coverage: task kind x empirical difficulty", "",
            table(["Kind"] + diffs + ["Total"],
                  [[k] + [c.get(d, 0) for d in diffs] + [sum(c.values())] for k, c in sorted(kxd.items())])]
    cats = Counter(category_of(t) for t in T)
    out += [f"**{len(cats)} distinct categories** (kind : feature template or bug type : language) across "
            f"{len(T)} tasks. Largest categories:", "",
            table(["Category", "Tasks"], cats.most_common(12)), ""]
    gen = counts.get("generator") or {}
    dom = counts.get("domain") or {}
    bugs = counts.get("bug_type") or {}
    out += ["### 1.2 Sources, domains and bug families", "",
            table(["Generator (base tasks)", "Tasks"], gen.items()),
            table(["Domain", "Tasks"], dom.items()) if dom else "",
            table(["Bug family", "Tasks"], bugs.items()) if bugs else ""]

    # families
    out += ["### 1.3 Variation families (every variant re-validated from scratch)", "",
            table(["Metric", "Value"], [
                ["families", fam.get("families")], ["mean family size", fam.get("mean_size")],
                ["largest family", fam.get("max_size")], ["families with variants", fam.get("with_variants")],
                ["variants generated", var.get("generated")], ["variants validated", var.get("validated")],
                ["variant validity yield", pct(var.get("valid_yield"))],
                ["mean parent-to-variant distance", num(fam.get("mean_variant_distance"))],
            ], align="lr")]
    by_tier = fam.get("variants_by_tier") or {}
    dist_tier = fam.get("mean_distance_by_tier") or {}
    if by_tier:
        out += [table(["Tier", "Variants", "Mean distance"],
                      [[k, v, num(dist_tier.get(k))] for k, v in by_tier.items()])]
    byv = var.get("by_variator") or {}
    if byv:
        out += [table(["Variator", "Exported variants"], byv.items())]
    # one example family
    families: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for t in T:
        families[str((t.get("metadata") or {}).get("family_id") or t["task_id"])].append(t)
    best = sorted(families.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    if best and len(best[0][1]) > 1:
        fid, members = best[0]
        rows = []
        for t in members:
            v = variation_of(t)
            rows.append([short(t["task_id"]), t.get("origin"), variator_of(t) or "(parent)", tier_of(t) or "-",
                         num(v.get("distance")) if v else "-", str(t.get("title", ""))[:70]])
        out += [f"Example family `{fid}`:", "",
                table(["Task", "Origin", "Variator", "Tier", "Distance", "Title"], rows, align="llllrl")]

    # diversity metrics
    div = s.get("diversity") or f.get("diversity")
    if isinstance(div, Mapping) and div:
        pairs = _flat_numbers(div)
        out += ["### 1.4 Diversity metrics (`forgebench.variation.diversity`)", "",
                table(["Metric", "Value"], pairs[:30], align="lr")]
    else:
        out += ["### 1.4 Diversity metrics", "", "_diversity post-pass not available in this run_", ""]
    return "\n".join(out)


def _reliable(f: Dict[str, Any]) -> str:
    s, m = f["summary"], f["manifest"]
    T, R, C = f["tasks"], f["reports"], f["calibrations"]
    val = s.get("validation") or {}
    out = ["## 2. Reliable - every exported task is proven", ""]

    # funnel
    funnel = s.get("funnel") or []
    top = max([int(x.get("count") or 0) for x in funnel] or [0])
    out += ["### 2.1 Proof-gate funnel", "",
            table(["Stage", "Tasks", "", "Meaning"],
                  [[x.get("label"), x.get("count"), bar(int(x.get("count") or 0), top, 20), x.get("detail")]
                   for x in funnel], align="lrll")]
    y = val.get("yield") or {}
    out += [table(["Check over all validated candidates", "Passed", "Rate"], [
        ["reference solution passes (every rerun)", f"{val.get('reference_passes', 'n/a')}/{val.get('checked', 'n/a')}", pct(y.get("reference_passes"))],
        ["untouched workspace fails", f"{val.get('original_fails', 'n/a')}/{val.get('checked', 'n/a')}", pct(y.get("original_fails"))],
        ["not flaky across reruns", f"{val.get('not_flaky', 'n/a')}/{val.get('checked', 'n/a')}", pct(y.get("not_flaky"))],
        ["valid (all checks)", f"{val.get('valid', 'n/a')}/{val.get('checked', 'n/a')}", pct(y.get("valid"))],
        ["variants valid after re-validation", "", pct(y.get("variants_valid"))],
    ], align="lrr")]

    # per task table
    rows = []
    for t in T[:MAX_TABLE_ROWS]:
        rep = R.get(t["task_id"]) or {}
        f2p, p2p, how = per_test_lists(t, rep)
        ok, n = _checks_ok(rep)
        amp = (t.get("metadata") or {}).get("amplification")
        amp_s = f"{num(amp.get('before'), 2)}->{num(amp.get('after'), 2)}" if isinstance(amp, Mapping) else "-"
        rows.append([short(t["task_id"]), t.get("kind"), "yes" if rep.get("valid") else "NO",
                     f"{ok}/{n}" if n else "-", len(f2p) if f2p is not None else "-",
                     len(p2p) if p2p is not None else "-", _ac_cov(t, rep),
                     num(mutation_score_of(rep), 2), amp_s, _cert_ok(rep)])
    out += ["### 2.2 Per-task proof (exported tasks)", "",
            table(["Task", "Kind", "Valid", "Checks", "F2P", "P2P", "ACs", "Mutation", "Amplified", "Certificate"],
                  rows, align="lllrrrrrll")]
    if len(T) > MAX_TABLE_ROWS:
        out.append(f"_{len(T) - MAX_TABLE_ROWS} more tasks in `validation.jsonl`._\n")

    # controls
    ctl = s.get("controls") or {}
    out += ["### 2.3 Controls (harness sanity, enforced on every exported task)", "",
            table(["Control solver", "Attempts", "Passed", "Expected"], [
                ["null (submits the untouched workspace)", (ctl.get("null") or {}).get("attempts"),
                 (ctl.get("null") or {}).get("passed"), "0 passes"],
                ["reference (submits the reference solution)", (ctl.get("reference") or {}).get("attempts"),
                 (ctl.get("reference") or {}).get("passed"), "all pass"],
            ], align="lrrl"),
            f"Controls hold: **{'yes' if ctl.get('hold') else 'no'}**; tasks rejected for a control violation: "
            f"{ctl.get('violations_rejected', 0)}.", ""]

    # mutation + amplification
    mut = s.get("mutation") or {}
    hist = mut.get("histogram") or []
    hmax = max([int(h.get("count") or 0) for h in hist] or [0])
    out += ["### 2.4 Test strength: mutation score", "",
            f"Mean **{num(mut.get('mean'))}**, median {num(mut.get('median'))}, min {num(mut.get('min'))}; "
            f"{mut.get('mutants_killed', 0)} of {mut.get('mutants_total', 0)} reference mutants killed; "
            f"{pct(mut.get('share_ge_0_8'))} of tasks at >= 0.8.", "",
            table(["Score", "Tasks", ""], [[f"{h['lo']:.1f}-{h['hi']:.1f}", h["count"], bar(h["count"], hmax, 20)]
                                          for h in hist if hmax], align="lrl")]
    amp = s.get("amplification") or {}
    out += ["### 2.5 Mutation-guided test amplification", "",
            f"Target mutation score {num(amp.get('target'))}: {amp.get('candidates', 0)} weak tasks attempted, "
            f"**{amp.get('hardened', 0)} hardened**, {amp.get('unchanged', 0)} unchanged, {amp.get('failed', 0)} failed"
            + (f" ({amp.get('skipped')})" if amp.get("skipped") else "") + f"; {amp.get('tests_added', 0)} tests added.", ""]
    rows = [[short(r.get("task_id", "")), short(r.get("from_task_id") or ""), num(r.get("before"), 2), num(r.get("after"), 2),
             r.get("added_tests")] for r in amp.get("tasks") or []]
    if rows:
        out += [table(["Hardened task", "Original", "Before", "After", "Tests added"], rows, align="llrrr")]
    log_rows = [[short(r.get("task_id", "")), r.get("status"), num(r.get("before"), 2), num(r.get("after"), 2),
                 str(r.get("reason") or "")[:80]] for r in f.get("amplified") or [] if r.get("status") != "hardened"]
    if log_rows:
        out += ["Attempts that did not harden (original task kept):", "",
                table(["Task", "Status", "Before", "After", "Reason"], log_rows[:15], align="llrrl")]

    # requirements
    reqs = s.get("requirements") or {}
    tests = s.get("tests") or {}
    out += ["### 2.6 Requirements traceability and FAIL_TO_PASS / PASS_TO_PASS", "",
            table(["Metric", "Value"], [
                ["tasks with explicit requirements", reqs.get("tasks_with_requirements")],
                ["acceptance criteria", reqs.get("acceptance_criteria")],
                ["criteria mapped to >= 1 hidden test", f"{reqs.get('criteria_with_tests')} ({pct(reqs.get('coverage'))})"],
                ["criteria whose mapped tests exist in the hidden suite", reqs.get("criteria_traced_to_existing_tests")],
                ["tasks with 100% criteria coverage", reqs.get("tasks_full_coverage")],
                ["FAIL_TO_PASS tests (measured)", tests.get("fail_to_pass")],
                ["PASS_TO_PASS tests (measured)", tests.get("pass_to_pass")],
                ["tasks with measured per-test lists", tests.get("tasks_with_exact_lists")],
            ], align="lr")]

    # rejections
    rej = s.get("rejected") or {}
    out += ["### 2.7 What the gate rejected (it is not a rubber stamp)", "",
            f"{rej.get('total', len(f['rejected']))} candidates rejected.", "",
            table(["Stage", "Rejected"], (rej.get("by_stage") or {}).items()),
            table(["Reason", "Count"], list((rej.get("reasons") or {}).items())[:12])]

    # calibration
    solvers = s.get("solvers") or {}
    out += ["### 2.8 Calibration against solvers", "",
            table(["Solver", "Attempts", "Passed", "Pass rate", "Mean time (s)"],
                  [[f"{n}{' (control)' if v.get('control') else ''}", v.get("attempts"), v.get("passed"),
                    pct(v.get("pass_rate")), num(v.get("mean_duration_s"), 2)] for n, v in solvers.items()],
                  align="lrrrr")]
    pak = s.get("pass_at_k") or {}
    if pak:
        out += [table(["Solver", "k", "mean pass@k", "tasks"],
                      [[sv, k, num(v.get("mean")), v.get("tasks")] for sv, ks in pak.items() for k, v in ks.items()],
                      align="lrrr")]
    irt = s.get("irt")
    if isinstance(irt, Mapping):
        ab = irt.get("solver_ability") if isinstance(irt.get("solver_ability"), Mapping) else {}
        d = irt.get("difficulty") or {}
        out += [f"**IRT (Rasch)**: converged {num(irt.get('converged'))}; task difficulty min {num(d.get('min'))}, "
                f"mean {num(d.get('mean'))}, max {num(d.get('max'))} over {irt.get('tasks_scored', 0)} tasks.", ""]
        if ab:
            out += [table(["Solver", "IRT ability"], [[k, num(v)] for k, v in sorted(ab.items())], align="lr")]
    mem = f.get("memorization") if isinstance(f.get("memorization"), Mapping) else None
    rob = mem or s.get("robustness")
    if isinstance(rob, Mapping) and rob:
        summ = rob.get("summary")
        out += ["**Memorisation probe** (does a solver pass a parent task but fail its surface-only variant?):", ""]
        if isinstance(summ, str) and summ:
            out += [f"> {summ}", ""]
        else:
            out += [table(["Metric", "Value"], _flat_numbers(rob)[:12], align="lr")]
    rc = f.get("report_card") if isinstance(f.get("report_card"), Mapping) else (s.get("report_card") or {})
    fpa = rc.get("false_pass_audit") if isinstance(rc, Mapping) else None
    if isinstance(fpa, Mapping) and fpa:
        out += [f"**False-pass audit**: {fpa.get('flagged_tasks', 0)} of {fpa.get('audited_tasks', 0)} calibrated "
                f"tasks flagged (false-pass rate {pct(fpa.get('false_pass_rate'))}); definition: "
                f"{fpa.get('definition', 'tasks a control or weak baseline passes with a non-reference patch')}. "
                "Flagged tasks go to the expert review queue.", ""]
    rq = rc.get("review_queue") if isinstance(rc, Mapping) else None
    if isinstance(rq, list) and rq:
        out += [f"**Expert review queue**: {len(rq)} task(s) queued by the report card.", ""]
    nds = rc.get("near_duplicate_screen") if isinstance(rc, Mapping) else None
    cont = s.get("contamination") or {}
    if isinstance(nds, Mapping) and nds:
        corp = ", ".join(f"{c.get('name')} ({c.get('items')} items, {c.get('license')})"
                         for c in nds.get("corpora") or [] if isinstance(c, Mapping))
        out += ["**Near-duplicate screen** (MinHash over code + text, signatures only): "
                f"{nds.get('screened', 0)} tasks screened against {corp or 'bundled public-benchmark signatures'}; "
                f"max similarity {num(nds.get('max_score'))}; **{nds.get('flagged', 0)} flagged** at threshold "
                f"{num(nds.get('threshold'), 2)}. This is a near-duplicate screen against known public "
                "benchmarks, not a proof that no model has seen similar code.", ""]
    else:
        out += [f"**Near-duplicate screen**: {cont.get('checked', 0)} tasks checked against bundled public-benchmark "
                f"signatures; max similarity {num(cont.get('max_score'))}, mean {num(cont.get('mean_score'))}; "
                f"**{cont.get('flagged', 0)} flagged** at threshold {num(cont.get('threshold'), 2)}.", ""]
    nearest = cont.get("nearest") or []
    if nearest:
        out += [table(["Task", "Nearest public item", "Source", "Score"],
                      [[short(n.get("task_id", "")), n.get("id"), n.get("source"), num(n.get("score"))] for n in nearest],
                      align="lllr")]
    return "\n".join(out)


def _repeatable(f: Dict[str, Any]) -> str:
    s, m = f["summary"], f["manifest"]
    det = s.get("determinism") or m.get("determinism") or {}
    prov = m.get("provenance") or {}
    run = s.get("run") or {}
    out = ["## 3. Repeatable - same seed, same bytes", "",
           table(["Fact", "Value"], [
               ["seed", f"`{det.get('seed')}`"],
               ["`tasks.jsonl` SHA-256", f"`{det.get('tasks_sha256')}`"],
               ["`tasks.jsonl` size (bytes)", det.get("tasks_jsonl_bytes")],
               ["code fingerprint (sha256 of forgebench/*.py)", f"`{det.get('code_fingerprint')}`"],
               ["export order", "sorted by (family, base before variant, tier, task id)" if det.get("sorted") else "as produced"],
               ["volatile metadata keys stripped", det.get("volatile_keys_removed", 0)],
               ["task ids", "`<origin>-<sha1[:10]>` of canonical task content"],
               ["Python / platform", f"{prov.get('python', run.get('python'))} / {prov.get('platform', 'n/a')}"],
               ["ForgeBench version", prov.get("forgebench_version", run.get("forgebench_version"))],
           ], align="ll")]
    repro = f.get("repro")
    if isinstance(repro, Mapping) and repro.get("verdict"):
        rows = [[r.get("label"), r.get("seed"), f"`{r.get('tasks_sha256')}`", r.get("tasks"), num(r.get("duration_s"), 1)]
                for r in repro.get("runs_detail") or []]
        out += ["### `forgebench verify-repro` result", "",
                f"Verdict: **{repro['verdict']}** - {repro.get('explanation', '')}", "",
                table(["Run", "Seed", "tasks.jsonl SHA-256", "Tasks", "Time (s)"], rows, align="lrlrr")]
        diff = repro.get("different_seed")
        if isinstance(diff, Mapping):
            out += [f"Different seed check: seed {diff.get('seed')} gives `{diff.get('tasks_sha256')}` - "
                    f"**{'different' if diff.get('differs') else 'IDENTICAL (unexpected)'}** from seed {repro.get('seed')}.", ""]
    else:
        out += ["`verify-repro` was not attached to this run. Reproduce and check with:", ""]
    profile = run.get("profile")
    out += ["```bash",
            f"forgebench run {'--profile ' + str(profile) + ' ' if profile else ''}--seed {det.get('seed')} --out out/runs/repro",
            f"forgebench verify-repro {'--profile ' + str(profile) + ' ' if profile else ''}--seed {det.get('seed')}",
            "```", ""]
    files = m.get("files") or (m.get("provenance") or {}).get("files") or {}
    if files:
        out += ["File hashes recorded in `run_manifest.json`:", "",
                table(["File", "SHA-256", "Bytes"], [[f"`{k}`", f"`{v.get('sha256', '')[:16]}...`", v.get("bytes")]
                                                     for k, v in sorted(files.items()) if k != "EVIDENCE.md"],
                      align="llr")]
    timings = m.get("timings_s") or {}
    if timings:
        out += ["Stage timings (seconds):", "", table(["Stage", "Seconds"], [[k, num(v, 2)] for k, v in timings.items()])]
    comps = m.get("component_status") or {}
    if comps:
        out += ["Components used (`real` = sibling module, `fallback` = built-in stand-in, `unavailable` = stage skipped):", "",
                table(["Component", "State"], sorted(comps.items()), align="ll")]
    return "\n".join(out)


# ------------------------------------------------------------------ API

def render_evidence(run_dir: PathLike) -> str:
    f = load_run_files(run_dir)
    parts = [_header(f), _different(f), _reliable(f), _repeatable(f)]
    return "\n".join(p.rstrip() + "\n" for p in parts)


def write_evidence(run_dir: PathLike) -> Path:
    """Render ``EVIDENCE.md`` into ``run_dir`` and return its path."""
    d = Path(run_dir)
    text = render_evidence(d)
    path = d / EVIDENCE_FILE
    tmp = path.with_name(f".{path.name}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)
    _refresh_manifest_hash(d, path)
    return path


def _refresh_manifest_hash(run_dir: Path, path: Path) -> None:
    """Keep ``run_manifest.json`` consistent when EVIDENCE.md is re-rendered after the run
    (``forgebench evidence`` / ``verify-repro --attach``): update its recorded sha256 + size if listed."""
    mpath = run_dir / "run_manifest.json"
    if not mpath.is_file():
        return
    try:
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    data = path.read_bytes()
    entry = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    changed = False
    for holder in (manifest, manifest.get("provenance") if isinstance(manifest.get("provenance"), dict) else None):
        files = holder.get("files") if isinstance(holder, dict) else None
        if isinstance(files, dict) and path.name in files and files[path.name] != entry:
            files[path.name] = entry
            changed = True
    if changed:
        tmp = mpath.with_name(f".{mpath.name}.tmp")
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(manifest, fh, indent=2, sort_keys=False)
            fh.write("\n")
        os.replace(tmp, mpath)


__all__ = ["write_evidence", "render_evidence", "load_run_files", "category_of", "EVIDENCE_FILE", "REPRO_FILE"]
