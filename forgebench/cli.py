"""ForgeBench command line interface (stdlib only).

    forgebench run --profile demo               # generate -> prove -> amplify -> vary -> calibrate -> export
    forgebench run --repo path/to/your/project  # mint bug-fix tasks from your own Python codebase
    forgebench verify-repro --profile demo      # same seed twice -> identical tasks.jsonl SHA-256
    forgebench verify latest                    # re-check every task's validity certificate
    forgebench inspect latest [--task ID]       # run overview or one task card
    forgebench export latest --format hf        # Hugging Face datasets layout (or --format swebench)
    forgebench evidence latest                  # regenerate EVIDENCE.md
    forgebench dashboard                        # FastAPI + React dashboard over out/runs
    forgebench doctor                           # python / pytest / node / docker / ollama checks
    forgebench profiles                         # list run profiles in configs/

``python -m forgebench ...`` works the same. ``RUN_DIR`` accepts a path, a folder
name under ``out/runs`` or ``latest``.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
import textwrap
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import io as fio
from .config import DEFAULT_RUNS_DIR, ConfigError, PipelineConfig, list_profiles, profile_dirs
from .report.console import (
    LiveRenderer,
    Style,
    certificate_box,
    num,
    pct,
    secs,
    simple_table,
    visible_len,
)

RUNS_ROOT = DEFAULT_RUNS_DIR


class CLIError(Exception):
    """User-facing error: printed without a traceback, exit code 2."""


# ------------------------------------------------------------------ helpers

def _version() -> str:
    from .pipeline import _package_version

    return _package_version()


def _style(args: argparse.Namespace, stream=None) -> Style:
    color = False if getattr(args, "no_color", False) else None
    uni = False if getattr(args, "ascii", False) else None
    return Style(stream or sys.stdout, color=color, unicode=uni)


def resolve_run_dir(arg: str, runs_root: str = RUNS_ROOT) -> Path:
    """Path, folder name under ``out/runs``, or ``latest``."""
    if arg in ("latest", "last", "@latest"):
        root = Path(runs_root)
        cands = [p for p in root.iterdir() if p.is_dir() and (p / "tasks.jsonl").is_file()] if root.is_dir() else []
        if not cands:
            raise CLIError(f"no completed runs found in {runs_root}")

        def stamp(p: Path) -> float:
            m = p / "run_manifest.json"
            return (m if m.is_file() else p).stat().st_mtime

        return max(cands, key=stamp)
    p = Path(arg)
    if p.is_dir():
        return p
    q = Path(runs_root) / arg
    if q.is_dir():
        return q
    raise CLIError(f"run folder not found: {arg}")


def _default_out(cfg: PipelineConfig) -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    return os.path.join(RUNS_ROOT, f"{cfg.profile or 'run'}-{stamp}")


def build_config(args: argparse.Namespace) -> PipelineConfig:
    gens = args.generators
    repos = list(args.repo or [])
    git_repos = list(args.git_repo or [])
    if not gens and (repos or git_repos):
        gens = (["repo_bug"] if repos else []) + (["git_miner"] if git_repos else [])
    for p in repos + git_repos:
        if not Path(p).is_dir():
            raise CLIError(f"repository path not found: {p}")
    overrides: Dict[str, Any] = {
        "n_tasks": args.n, "seed": args.seed, "generators": gens, "repo_paths": repos or None,
        "git_repos": git_repos or None, "solvers": args.solvers, "variants_per_task": args.variants,
        "max_mutants": args.max_mutants, "amplify": args.amplify, "out_dir": args.out, "workers": args.workers,
        "samples": args.samples, "runner": args.runner, "kinds": args.kinds, "languages": args.languages,
        "feature_templates": args.templates, "llm_max_tasks": args.llm_max_tasks, "timeout_s": args.timeout,
        "calibrate": False if args.no_calibrate else None, "allow_fallbacks": False if args.strict else None,
    }
    profile = args.profile
    if profile is None and not args.config:
        profile = "demo" if _profile_exists("demo") else None
    cfg = PipelineConfig.load(path=args.config, overrides=overrides, profile=profile)
    if not cfg.out_dir:
        cfg.out_dir = _default_out(cfg)
    return cfg


def _profile_exists(name: str) -> bool:
    return any((d / f"{name}.json").is_file() for d in profile_dirs())


def _banner(st: Style, cfg: PipelineConfig) -> None:
    dot = f" {st(st.sym['dot'], 'gray')} "
    st.write()
    st.write(f"  {st(st.sym['logo'], 'bcyan', 'bold')} {st('ForgeBench', 'bold')} {st(_version(), 'gray')}  "
             f"{st('proof-carrying coding task factory', 'cyan')}")
    parts = [f"profile {st(cfg.profile or 'custom', 'bold')}", f"seed {st(cfg.seed, 'bold')}",
             f"{cfg.n_tasks} base tasks", f"k={cfg.variants_per_task}", f"{cfg.max_mutants} mutants",
             (f"amplify < {cfg.amplify_target}" if cfg.amplify else "no amplify"), f"{cfg.workers} workers"]
    st.write("    " + dot.join(parts))
    st.write("    " + st(f"generators {', '.join(cfg.generators)}{dot}solvers {', '.join(cfg.solvers)}", "gray"))
    if cfg.description:
        st.write("    " + st(textwrap.shorten(cfg.description, width=st.width() - 6), "gray"))
    st.write()


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _run_pipeline(cfg: PipelineConfig, st: Style, verbose: bool = False, quiet: bool = False,
                  progress_jsonl: Optional[str] = None):
    from .pipeline import Pipeline
    from .progress import JsonlProgress, tee

    if verbose:
        h = logging.StreamHandler(sys.stderr)
        h.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        logging.getLogger("forgebench").addHandler(h)
        logging.getLogger("forgebench").setLevel(logging.INFO)
    renderer = None if quiet else LiveRenderer(st, verbose=verbose)
    progress = JsonlProgress(progress_jsonl) if progress_jsonl else None
    pipe = Pipeline(cfg, on_event=tee(renderer, progress))
    try:
        out = pipe.run()
    finally:
        if progress is not None:
            progress.close()
    return pipe, out


# ------------------------------------------------------------------ run

def cmd_run(args: argparse.Namespace) -> int:
    st = _style(args)
    cfg = build_config(args)
    if not args.quiet and not args.json:
        _banner(st, cfg)
    t0 = time.perf_counter()
    try:
        pipe, out = _run_pipeline(cfg, st, verbose=args.verbose, quiet=args.quiet or args.json,
                                  progress_jsonl=getattr(args, "progress_jsonl", None))
    except KeyboardInterrupt:
        st.write()
        st.write(st("  interrupted - partial results and run_manifest.json are in " + str(cfg.out_dir), "byellow"))
        return 130
    except Exception as exc:  # noqa: BLE001
        st.write()
        st.write(st(f"  run failed: {type(exc).__name__}: {exc}", "bred"))
        st.write(st(f"  see {Path(cfg.out_dir) / 'pipeline.log'}", "gray"))
        return 1
    summary = _read_json(out / "summary.json")
    manifest = pipe.manifest or _read_json(out / "run_manifest.json")
    if args.json:
        print(json.dumps({"run_dir": str(out), "status": manifest.get("status"), "totals": summary.get("totals"),
                          "determinism": summary.get("determinism"), "controls": summary.get("controls"),
                          "components": manifest.get("component_counts"),
                          "duration_s": round(time.perf_counter() - t0, 3)}, indent=2))
        return 0 if manifest.get("status") == "completed" else 1
    if not args.quiet:
        st.write()
        st.write(certificate_box(st, summary, manifest, str(out)))
        errors = manifest.get("errors") or []
        warns = manifest.get("warnings") or []
        if errors or warns:
            st.write(st(f"  {len(errors)} error(s), {len(warns)} warning(s) recorded in run_manifest.json / pipeline.log",
                        "byellow" if errors else "gray"))
        st.write(st(f"  next: forgebench inspect {out}   {st.sym['dot']}   forgebench verify {out}   "
                    f"{st.sym['dot']}   {out / 'EVIDENCE.md'}", "gray"))
        st.write()
    return 0 if manifest.get("status") == "completed" else 1


# ------------------------------------------------------------------ verify-repro

def _first_difference(a: Path, b: Path) -> Dict[str, Any]:
    la = a.read_text(encoding="utf-8").splitlines() if a.is_file() else []
    lb = b.read_text(encoding="utf-8").splitlines() if b.is_file() else []
    info: Dict[str, Any] = {"lines_a": len(la), "lines_b": len(lb), "differing_lines": 0}
    for i, (x, y) in enumerate(zip(la, lb)):
        if x != y:
            info["differing_lines"] += 1
            if "first_line" not in info:
                info["first_line"] = i + 1
                try:
                    da, db = json.loads(x), json.loads(y)
                    info["task_ids"] = [da.get("task_id"), db.get("task_id")]
                    info["differing_keys"] = sorted(k for k in set(da) | set(db) if da.get(k) != db.get(k))
                    mda, mdb = da.get("metadata") or {}, db.get("metadata") or {}
                    info["differing_metadata_keys"] = sorted(k for k in set(mda) | set(mdb) if mda.get(k) != mdb.get(k))
                except ValueError:
                    pass
    return info


def cmd_verify_repro(args: argparse.Namespace) -> int:
    from .report.evidence import REPRO_FILE, write_evidence

    st = _style(args)
    base = build_config(args)
    seed = base.seed
    root = Path(args.out or os.path.join("out", "tmp", f"repro-{base.profile or 'custom'}-seed{seed}"))
    plan: List[Tuple[str, int]] = [("A", seed), ("B", seed)]
    if args.different_seed:
        plan.append(("C", seed + 1))
    if not args.quiet:
        _banner(st, base)
        st.write(f"  {st('verify-repro', 'bold')}: {len(plan)} runs "
                 f"({'two with seed ' + str(seed)}{', one with seed ' + str(seed + 1) if args.different_seed else ''})"
                 f" into {root}")
    results: List[Dict[str, Any]] = []
    for label, s in plan:
        run_dir = root / f"run-{label}-seed{s}"
        if run_dir.exists():
            shutil.rmtree(run_dir, ignore_errors=True)
        cfg = base.copy(seed=s, out_dir=str(run_dir))
        if not args.quiet:
            st.write()
            st.write(f"  {st('run ' + label, 'bold', 'bcyan')} {st('seed ' + str(s), 'gray')}")
        t0 = time.perf_counter()
        try:
            pipe, out = _run_pipeline(cfg, st, quiet=args.quiet)
        except KeyboardInterrupt:
            return 130
        sha = fio.file_sha256(out / "tasks.jsonl")
        n = sum(1 for line in (out / "tasks.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()) \
            if sha else 0
        results.append({"label": label, "seed": s, "run_dir": str(out), "tasks_sha256": sha, "tasks": n,
                        "status": (pipe.manifest or {}).get("status"),
                        "duration_s": round(time.perf_counter() - t0, 2)})
    a, b = results[0], results[1]
    same = bool(a["tasks_sha256"]) and a["tasks_sha256"] == b["tasks_sha256"] and a["tasks"] > 0
    diff_seed = None
    if len(results) > 2:
        c = results[2]
        diff_seed = {"seed": c["seed"], "tasks_sha256": c["tasks_sha256"],
                     "differs": bool(c["tasks_sha256"]) and c["tasks_sha256"] != a["tasks_sha256"]}
    ok = same and (diff_seed is None or diff_seed["differs"])
    if same:
        explanation = (f"two independent runs with seed {seed} produced byte-identical tasks.jsonl "
                       f"({a['tasks']} tasks)")
    elif a["tasks"] == 0:
        explanation = "the run produced no tasks, so there is nothing to compare"
    else:
        explanation = "tasks.jsonl differs between two runs with the same seed"
    if diff_seed is not None:
        explanation += ("; a different seed produced a different dataset" if diff_seed["differs"]
                        else "; a different seed produced the SAME dataset (seed is not used)")
    from .pipeline import code_fingerprint

    repro = {
        "verdict": "PASS" if ok else "FAIL", "seed": seed, "profile": base.profile or None, "runs": 2,
        "runs_detail": results, "different_seed": diff_seed, "explanation": explanation,
        "code_fingerprint": code_fingerprint(), "python": platform.python_version(),
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    if not same and a["tasks_sha256"] and b["tasks_sha256"]:
        repro["first_difference"] = _first_difference(Path(a["run_dir"]) / "tasks.jsonl",
                                                      Path(b["run_dir"]) / "tasks.jsonl")
    root.mkdir(parents=True, exist_ok=True)
    fio.write_json(root / REPRO_FILE, repro)
    targets = [Path(a["run_dir"])]
    if args.attach:
        att = resolve_run_dir(args.attach)
        att_sha = fio.file_sha256(att / "tasks.jsonl")
        repro_att = dict(repro, attached_run_matches=bool(att_sha) and att_sha == a["tasks_sha256"])
        fio.write_json(att / REPRO_FILE, repro_att)
        targets.append(att)
    fio.write_json(Path(a["run_dir"]) / REPRO_FILE, repro)
    for t in targets:
        try:
            write_evidence(t)
        except Exception as exc:  # noqa: BLE001
            st.write(st(f"  could not refresh {t / 'EVIDENCE.md'}: {exc}", "byellow"))
    # report
    st.write()
    rows = [[r["label"], str(r["seed"]), (r["tasks_sha256"] or "n/a"), str(r["tasks"]), secs(r["duration_s"])]
            for r in results]
    st.write(simple_table(st, ["run", "seed", "tasks.jsonl sha256", "tasks", "time"], rows))
    st.write()
    verdict = st(" PASS ", "bold", "bgreen") if ok else st(" FAIL ", "bold", "bred")
    st.write(f"  {st.ok(ok)} verify-repro {verdict}  {explanation}")
    if "first_difference" in repro:
        st.write(st(f"    first difference: {json.dumps(repro['first_difference'])[:300]}", "byellow"))
    st.write(st(f"    recorded in {root / REPRO_FILE} and {Path(a['run_dir']) / 'EVIDENCE.md'}", "gray"))
    st.write()
    return 0 if ok else 1


# ------------------------------------------------------------------ verify

def cmd_verify(args: argparse.Namespace) -> int:
    from .registry import Registry, component_state

    st = _style(args)
    run = resolve_run_dir(args.run_dir)
    tasks = fio.load_tasks(run / "tasks.jsonl")
    reports = {r.task_id: r for r in fio.load_reports(run / "validation.jsonl")} \
        if (run / "validation.jsonl").is_file() else {}
    if args.task:
        tasks = [t for t in tasks if t.task_id == args.task or t.task_id.startswith(args.task)]
        if not tasks:
            raise CLIError(f"no task matching {args.task!r} in {run}")
    if args.limit:
        tasks = tasks[: args.limit]
    reg = Registry()
    runner = reg.runner(args.runner)
    verify = reg.analysis("certificate_verify")
    label = reg.components.get("certificate_verify", "?")
    fallback = component_state(label) == "fallback"
    st.write()
    st.write(f"  {st(st.sym['logo'], 'bcyan')} {st('verify', 'bold')} {len(tasks)} task(s) in {run}  "
             + st(f"verifier: {label.split(' (')[0]}", "byellow" if fallback else "gray"))
    st.write()
    t0 = time.perf_counter()

    def one(task):
        rep = reports.get(task.task_id)
        if rep is None:
            return False, ["no validation report for this task"]
        try:
            res = verify(task, rep, runner)
            ok, problems = (res if isinstance(res, tuple) else (bool(res), []))
            return bool(ok), [str(p) for p in (problems or [])]
        except Exception as exc:  # noqa: BLE001
            return False, [f"verifier crashed: {type(exc).__name__}: {exc}"]

    workers = max(1, min(args.workers, len(tasks) or 1))
    with cf.ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(one, tasks))
    # A test run can time out when the machine is busy (parallel sandboxes, other programs). Re-check each
    # failure once, alone; a tampered file fails again deterministically, a load-induced timeout does not.
    retried: Dict[str, bool] = {}
    if workers > 1:
        for i, (task, (ok, _problems)) in enumerate(zip(tasks, results)):
            if not ok and task.task_id in reports:
                results[i] = one(task)
                retried[task.task_id] = results[i][0]
    good = 0
    for task, (ok, problems) in zip(tasks, results):
        good += int(ok)
        note = st("  (passed on serial re-check)", "gray") if retried.get(task.task_id) else ""
        st.write(f"  {st.ok(ok)} {st(task.task_id, 'bold')}  {st(textwrap.shorten(task.title, 60), 'gray')}{note}")
        for p in problems[:4]:
            st.write(st(f"      {p}", "bred" if not ok else "gray"))
    st.write()
    all_ok = good == len(tasks) and bool(tasks)
    st.write(f"  {st.ok(all_ok)} {st(f'{good}/{len(tasks)}', 'bold')} certificates re-verified in "
             f"{secs(time.perf_counter() - t0)}" + (st("  (fallback verifier)", "byellow") if fallback else ""))
    st.write()
    return 0 if all_ok else 1


# ------------------------------------------------------------------ inspect

def _diff_lines(st: Style, diff: str, limit: int = 40) -> List[str]:
    out = []
    for line in diff.splitlines()[:limit]:
        if line.startswith("+++") or line.startswith("---") or line.startswith("diff --git"):
            out.append(st(line, "bold"))
        elif line.startswith("+"):
            out.append(st(line, "bgreen"))
        elif line.startswith("-"):
            out.append(st(line, "bred"))
        elif line.startswith("@@"):
            out.append(st(line, "cyan"))
        else:
            out.append(line)
    if len(diff.splitlines()) > limit:
        out.append(st(f"... {len(diff.splitlines()) - limit} more lines", "gray"))
    return out


def _task_card(st: Style, f: Dict[str, Any], task: Dict[str, Any]) -> None:
    from .report.diffs import unified_patch
    from .report.export import difficulty_of, mutation_score_of, per_test_lists, tier_of, variation_of

    tid = task["task_id"]
    rep = f["reports"].get(tid) or {}
    cal = f["calibrations"].get(tid) or {}
    md = task.get("metadata") or {}
    dot = f" {st(st.sym['dot'], 'gray')} "
    st.write()
    st.write(f"  {st(st.sym['logo'], 'bcyan')} {st(task.get('title'), 'bold')}")
    facts = [tid, str(task.get("kind")), str(task.get("language")), str(task.get("origin")),
             f"family {md.get('family_id', '-')}", f"difficulty {difficulty_of(task, cal)}"]
    if tier_of(task):
        v = variation_of(task)
        facts.append(f"tier {tier_of(task)} ({v.get('variator')}, distance {num(v.get('distance'))})")
    st.write("    " + st(dot.join(facts), "gray"))
    st.write()
    st.write("  " + st("Prompt", "bold"))
    for line in str(task.get("prompt", "")).splitlines()[:18]:
        st.write("    " + line)
    reqs = md.get("requirements") if isinstance(md.get("requirements"), list) else []
    if reqs:
        st.write()
        st.write("  " + st("Requirements -> hidden tests", "bold"))
        amap = md.get("ac_to_tests") if isinstance(md.get("ac_to_tests"), dict) else {}
        from .report.export import ac_ids

        for ac, req in zip(ac_ids(reqs), reqs):
            tests = amap.get(ac) or amap.get(ac.lower()) or []
            st.write(f"    {st.ok(bool(tests))} {req}")
            if tests:
                st.write(st(f"        {st.sym['to']} {', '.join(str(t).split('::')[-1] for t in tests)}", "gray"))
    st.write()
    ws = [b.get("path") for b in task.get("workspace") or []]
    hidden = [b.get("path") for b in (task.get("tests") or {}).get("files") or []]
    st.write("  " + st("Files", "bold") + st(f"  workspace {len(ws)}: {', '.join(ws[:8])}"
                                              f"{' ...' if len(ws) > 8 else ''}  |  hidden tests: {', '.join(hidden)}", "gray"))
    patch = unified_patch(task.get("workspace"), task.get("reference_solution"))
    st.write()
    st.write("  " + st("Reference solution (diff)", "bold"))
    for line in _diff_lines(st, patch, limit=28):
        st.write("    " + line)
    st.write()
    f2p, p2p, how = per_test_lists(task, rep)
    proof = [f"valid {st.ok(bool(rep.get('valid')))}"]
    checks = (rep.get("details") or {}).get("checks")
    if isinstance(checks, dict) and checks:
        okc = sum(1 for v in checks.values() if (v.get("ok") if isinstance(v, dict) else v))
        proof.append(f"checks {okc}/{len(checks)}")
    if f2p is not None:
        proof.append(f"F2P {len(f2p)}")
        proof.append(f"P2P {len(p2p or [])}")
    ms = mutation_score_of(rep)
    proof.append(f"mutation {num(ms)} ({rep.get('mutants_killed', 0)}/{rep.get('mutants_total', 0)})")
    amp = md.get("amplification")
    if isinstance(amp, dict):
        proof.append(f"amplified {num(amp.get('before'))}{st.sym['to']}{num(amp.get('after'))}")
    cert = (rep.get("details") or {}).get("certificate")
    if isinstance(cert, dict):
        proof.append(f"certificate {str(cert.get('sha256', ''))[:12]}")
    st.write("  " + st("Proof", "bold") + "  " + dot.join(proof))
    if f2p:
        st.write(st(f"    FAIL_TO_PASS: {', '.join(x.split('::')[-1] for x in f2p[:8])}{' ...' if len(f2p) > 8 else ''}",
                    "gray"))
    if cal:
        atts = []
        for a in cal.get("attempts") or []:
            atts.append(f"{a.get('solver')} {st.ok(bool(a.get('passed')))}")
        extra = []
        d = cal.get("details") or {}
        if d.get("irt_difficulty") is not None:
            extra.append(f"IRT {num(d.get('irt_difficulty'))}")
        extra.append(f"contamination {num(cal.get('contamination_score'))}")
        st.write("  " + st("Calibration", "bold") + "  " + dot.join(atts + [f"pass rate {num(cal.get('pass_rate'))}"] + extra))
    st.write()


def _overview(st: Style, f: Dict[str, Any], run: Path) -> None:
    from .report.export import difficulty_of, mutation_score_of, tier_of

    s, m = f["summary"], f["manifest"]
    st.write()
    st.write(certificate_box(st, s, m, str(run)))
    timings = m.get("timings_s") or {}
    if timings:
        st.write()
        st.write("  " + st("Stage timings", "bold") + "  " + f" {st.sym['dot']} ".join(
            f"{k} {secs(v)}" for k, v in timings.items() if v is not None))
    rows = []
    for t in f["tasks"][:25]:
        rep = f["reports"].get(t["task_id"]) or {}
        cal = f["calibrations"].get(t["task_id"])
        rows.append([t["task_id"], str(t.get("kind")), str(t.get("origin")), tier_of(t) or "-",
                     difficulty_of(t, cal), num(mutation_score_of(rep)), textwrap.shorten(str(t.get("title")), 44)])
    st.write()
    st.write(simple_table(st, ["task", "kind", "origin", "tier", "difficulty", "mutation", "title"], rows))
    if len(f["tasks"]) > 25:
        st.write(st(f"  ... {len(f['tasks']) - 25} more (forgebench inspect {run} --task <id>)", "gray"))
    st.write()


def cmd_inspect(args: argparse.Namespace) -> int:
    from .report.evidence import load_run_files

    st = _style(args)
    run = resolve_run_dir(args.run_dir)
    f = load_run_files(run)
    if args.task:
        matches = [t for t in f["tasks"] if t["task_id"] == args.task or t["task_id"].startswith(args.task)]
        if not matches:
            needle = args.task.lower()
            matches = [t for t in f["tasks"] if needle in str(t.get("title", "")).lower()]
        if not matches:
            raise CLIError(f"no task matching {args.task!r} in {run}")
        if args.json:
            t = matches[0]
            print(json.dumps({"task": t, "validation": f["reports"].get(t["task_id"]),
                              "calibration": f["calibrations"].get(t["task_id"])}, indent=2, ensure_ascii=False))
            return 0
        _task_card(st, f, matches[0])
        if len(matches) > 1:
            st.write(st(f"  ({len(matches) - 1} more matches)", "gray"))
        return 0
    if args.json:
        print(json.dumps(f["summary"], indent=2, ensure_ascii=False))
        return 0
    _overview(st, f, run)
    return 0


# ------------------------------------------------------------------ export / evidence

def cmd_export(args: argparse.Namespace) -> int:
    st = _style(args)
    run = resolve_run_dir(args.run_dir)
    if args.format == "hf":
        from .report.hf_export import SWEBENCH_PATH, TASKS_PATH, export_hf

        out = export_hf(run, args.out or (run / "hf"))
        n_tasks = sum(1 for _ in open(out / TASKS_PATH, encoding="utf-8"))
        n_swe = sum(1 for _ in open(out / SWEBENCH_PATH, encoding="utf-8"))
        st.write(f"  {st.ok(True)} Hugging Face layout written to {st(out, 'bold')}: {n_tasks} task rows, "
                 f"{n_swe} SWE-bench rows, README.md dataset card")
        return 0
    from .report.evidence import load_run_files
    from .report.export import SWEBENCH_FILE, swebench_records

    f = load_run_files(run)
    thr = float(((f["summary"].get("contamination") or {}).get("threshold")) or 0.8)
    recs = swebench_records(f["tasks"], f["reports"], f["calibrations"], thr,
                            created_at=str(f["summary"].get("generated_at") or "") or None)
    out = Path(args.out) if args.out else run / SWEBENCH_FILE
    if out.is_dir() or (args.out and not out.suffix):
        out = out / SWEBENCH_FILE
    fio.write_jsonl(out, recs)
    st.write(f"  {st.ok(True)} {len(recs)} SWE-bench-compatible records written to {st(out, 'bold')}")
    return 0


def cmd_evidence(args: argparse.Namespace) -> int:
    from .report.evidence import write_evidence

    st = _style(args)
    run = resolve_run_dir(args.run_dir)
    path = write_evidence(run)
    st.write(f"  {st.ok(True)} {path} ({sum(1 for _ in open(path, encoding='utf-8'))} lines)")
    return 0


# ------------------------------------------------------------------ dashboard

def cmd_dashboard(args: argparse.Namespace) -> int:
    from .registry import Registry

    st = _style(args)
    reg = Registry()
    serve = reg.dashboard_serve()
    if serve is None:
        st.write(st(f"  dashboard unavailable: {reg.components.get('dashboard')}", "bred"))
        st.write(st("  it needs the dashboard/ package plus fastapi and uvicorn (pip install -e .[dashboard])", "gray"))
        return 1
    st.write(f"  {st(st.sym['logo'], 'bcyan')} ForgeBench dashboard on {st(f'http://{args.host}:{args.port}', 'bold')} "
             f"(runs: {args.runs})  - Ctrl+C to stop")
    try:
        serve(runs_root=args.runs, host=args.host, port=args.port)
    except KeyboardInterrupt:
        pass
    return 0


# ------------------------------------------------------------------ doctor

def _cmd_version(cmd: Sequence[str], timeout: float = 8.0) -> Tuple[bool, str]:
    exe = shutil.which(cmd[0])
    if not exe:
        return False, "not found on PATH"
    try:
        p = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0)
        out = (p.stdout or p.stderr or "").strip().splitlines()
        return p.returncode == 0, (out[0] if out else f"exit {p.returncode}")
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"{type(exc).__name__}: {exc}"


def _ollama_base() -> str:
    host = os.environ.get("FORGEBENCH_OLLAMA_URL") or os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434"
    if not host.startswith("http"):
        host = "http://" + host
    return host.rstrip("/")


def doctor_checks(model: str = "qwen2.5:7b", sandbox: bool = True) -> List[Dict[str, Any]]:
    """Environment checks: ``{name, level: required|optional, ok, detail}``."""
    checks: List[Dict[str, Any]] = []

    def add(name: str, level: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "level": level, "ok": bool(ok), "detail": detail})

    v = sys.version_info
    add("python", "required", v >= (3, 10), f"{platform.python_version()} ({sys.executable})")
    try:
        import pytest  # noqa: F401

        add("pytest", "required", True, f"{pytest.__version__} (graders run hidden tests with it)")
    except Exception as exc:  # noqa: BLE001
        add("pytest", "required", False, f"missing: {exc}")
    from .registry import describe_components

    comps = describe_components()
    core = ["runner:subprocess", "validator", "mutation_tester", "amplifier", "variation_engine", "calibrator",
            "contamination_checker", "generator:synthetic", "generator:spec", "generator:repo_feature",
            "generator:repo_bug", "generator:git_miner", "solver:make_solver", "irt", "memorization",
            "report_card", "diversity", "certificate_verify", "exporter", "evidence", "hf_export", "dashboard"]
    missing = [r for r in core if comps.get(r) != "ok"]
    add("forgebench components", "optional", not missing,
        f"{len(core) - len(missing)}/{len(core)} real modules importable"
        + (f"; missing/broken: {', '.join(missing)}" if missing else ""))
    if sandbox:
        try:
            from .models import FileBlob
            from .registry import Registry

            runner = Registry().runner("subprocess")
            t0 = time.perf_counter()
            res = runner.run([FileBlob("test_doctor.py", "def test_ok():\n    assert 1 + 1 == 2\n")],
                             ["python", "-m", "pytest", "-q"], 60)
            add("sandbox smoke test", "required", res.passed,
                f"pytest in {type(runner).__name__}: {'pass' if res.passed else 'FAIL'} in {time.perf_counter() - t0:.2f}s")
        except Exception as exc:  # noqa: BLE001
            add("sandbox smoke test", "required", False, f"{type(exc).__name__}: {exc}")
    ok, out = _cmd_version(["node", "--version"])
    major = 0
    if ok:
        try:
            major = int(out.lstrip("v").split(".")[0])
        except ValueError:
            major = 0
    add("node", "optional", ok and major >= 18, f"{out} (JavaScript tasks need node >= 18)")
    ok, out = _cmd_version(["docker", "--version"])
    if ok:
        dok, dout = _cmd_version(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=8.0)
        add("docker", "optional", dok, f"{out}; daemon {'running ' + dout if dok else 'not reachable'} "
            "(DockerRunner = stronger isolation, optional)")
    else:
        add("docker", "optional", False, "CLI not found (optional; subprocess sandbox is used)")
    base = _ollama_base()
    try:
        with urllib.request.urlopen(base + "/api/tags", timeout=3) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        models = [m.get("name") for m in data.get("models") or []]
        add("ollama", "optional", True, f"{base} up; models: {', '.join(models) or 'none'}")
        add(f"model {model}", "optional", model in models,
            "present (local LLM solver ready)" if model in models else f"not pulled (ollama pull {model})")
    except Exception as exc:  # noqa: BLE001
        add("ollama", "optional", False, f"{base} not reachable ({type(exc).__name__}); LLM solver disabled")
    try:
        import litellm  # type: ignore # noqa: F401

        add("litellm", "optional", True, "installed (LiteLLMSolver available)")
    except Exception:  # noqa: BLE001
        add("litellm", "optional", False, "not installed (optional: pip install -e .[llm])")
    try:
        import fastapi  # noqa: F401
        import uvicorn  # noqa: F401

        add("fastapi + uvicorn", "optional", True, f"fastapi {fastapi.__version__}, uvicorn {uvicorn.__version__}")
    except Exception as exc:  # noqa: BLE001
        add("fastapi + uvicorn", "optional", False, f"missing ({exc}); dashboard disabled")
    dist = Path(__file__).resolve().parent.parent / "dashboard" / "web" / "dist" / "index.html"
    add("dashboard front-end", "optional", dist.is_file(), str(dist) if dist.is_file() else "dashboard/web/dist not built")
    profs = list_profiles()
    add("run profiles", "optional", bool(profs), ", ".join(sorted(profs)) or "no configs/*.json found")
    try:
        Path(RUNS_ROOT).mkdir(parents=True, exist_ok=True)
        probe = Path(RUNS_ROOT) / ".doctor_write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        add("output folder", "required", True, f"{Path(RUNS_ROOT).resolve()} writable")
    except OSError as exc:
        add("output folder", "required", False, f"{RUNS_ROOT} not writable: {exc}")
    return checks


def cmd_doctor(args: argparse.Namespace) -> int:
    st = _style(args)
    checks = doctor_checks(model=args.model, sandbox=not args.no_sandbox)
    if args.json:
        print(json.dumps(checks, indent=2))
    else:
        st.write()
        st.write(f"  {st(st.sym['logo'], 'bcyan')} {st('ForgeBench doctor', 'bold')} {st(_version(), 'gray')}")
        st.write()
        for c in checks:
            if c["ok"]:
                mark = st.ok(True)
            elif c["level"] == "required":
                mark = st.ok(False)
            else:
                mark = st(st.sym["warn"], "byellow", "bold")
            st.write(f"  {mark} {st(c['name'].ljust(22), 'bold')} {st(c['detail'], 'gray')}")
        st.write()
    bad = [c for c in checks if c["level"] == "required" and not c["ok"]]
    if not args.json:
        if bad:
            st.write(st(f"  {len(bad)} required check(s) failed", "bred"))
        else:
            st.write(f"  {st.ok(True)} ready: {st('forgebench run --profile demo', 'bold')}")
        st.write()
    return 1 if bad else 0


def cmd_profiles(args: argparse.Namespace) -> int:
    st = _style(args)
    profs = list_profiles()
    if not profs:
        st.write("  no profiles found in " + ", ".join(str(d) for d in profile_dirs()))
        return 1
    st.write()
    for name, desc in sorted(profs.items()):
        st.write(f"  {st(name.ljust(8), 'bold', 'bcyan')} {desc}")
    st.write()
    return 0


# ------------------------------------------------------------------ parser

def _add_run_options(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("run options (override the profile)")
    g.add_argument("--profile", help="run profile from configs/ (demo | full | llm | path/to/profile.json); default demo")
    g.add_argument("--config", help="extra JSON/TOML config file applied after the profile")
    g.add_argument("--n", type=int, help="number of base tasks to generate")
    g.add_argument("--seed", type=int, help="random seed (same seed -> identical tasks.jsonl)")
    g.add_argument("--generators", help="comma list: repo_feature, synthetic, spec, repo_bug, git_miner")
    g.add_argument("--repo", action="append", metavar="PATH",
                   help="local Python codebase to mint tasks from (repo_bug / repo_feature); repeatable")
    g.add_argument("--git-repo", action="append", metavar="PATH", help="local git repo to mine bug-fix commits from")
    g.add_argument("--solvers", help="comma list: null, reference, heuristic, ollama[:model], openai[:model], litellm:<model>")
    g.add_argument("--samples", type=int, help="attempts per solver per task (pass@k)")
    g.add_argument("--llm-max-tasks", type=int, dest="llm_max_tasks", help="LLM solvers only see the first N tasks")
    g.add_argument("--variants", type=int, help="variants per valid task (k)")
    g.add_argument("--max-mutants", type=int, dest="max_mutants", help="mutants per task for the mutation score")
    g.add_argument("--amplify", dest="amplify", action="store_true", default=None,
                   help="harden weak hidden tests (mutation-guided amplification)")
    g.add_argument("--no-amplify", dest="amplify", action="store_false")
    g.add_argument("--templates", help="repo_feature templates to use (comma list)")
    g.add_argument("--kinds", help="keep only these task kinds (bug_fix, feature, ...)")
    g.add_argument("--languages", help="keep only these languages (python, javascript)")
    g.add_argument("--runner", choices=["subprocess", "docker", "auto"], help="sandbox runner")
    g.add_argument("--timeout", type=int, help="override every task's test timeout (seconds)")
    g.add_argument("--no-calibrate", action="store_true", help="skip the solver ladder")
    g.add_argument("--strict", action="store_true", help="fail instead of using built-in fallback components")
    g.add_argument("--out", help="run folder (default out/runs/<profile>-<timestamp>)")
    g.add_argument("--workers", type=int, help="parallel sandbox workers")


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--no-color", action="store_true", help="disable ANSI colours (NO_COLOR is honoured too)")
    common.add_argument("--ascii", action="store_true", help="ASCII symbols only")

    parser = argparse.ArgumentParser(
        prog="forgebench", parents=[common],
        description="ForgeBench - proof-carrying coding task factory: mint realistic coding tasks from a codebase, "
                    "prove every one, vary, calibrate against solvers and export SWE-bench / HF datasets.",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"forgebench {_version()}")
    sub = parser.add_subparsers(dest="cmd", metavar="COMMAND")

    p = sub.add_parser("run", parents=[common], help="run the full pipeline")
    _add_run_options(p)
    p.add_argument("--quiet", action="store_true", help="no live output")
    p.add_argument("--verbose", action="store_true", help="stream the pipeline log instead of the live view")
    p.add_argument("--json", action="store_true", help="print a JSON result instead of the certificate box")
    p.add_argument("--progress-jsonl", dest="progress_jsonl", metavar="PATH",
                   help="also append every pipeline event (stages, per-task proof results) to this JSON Lines file")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("verify-repro", parents=[common], help="run twice with the same seed and compare tasks.jsonl SHA-256")
    _add_run_options(p)
    p.add_argument("--different-seed", dest="different_seed", action="store_true", default=True,
                   help="also run seed+1 and check the dataset changes (default on)")
    p.add_argument("--no-different-seed", dest="different_seed", action="store_false")
    p.add_argument("--attach", metavar="RUN_DIR", help="also record the result in this run folder's EVIDENCE.md")
    p.add_argument("--quiet", action="store_true")
    p.set_defaults(func=cmd_verify_repro)

    p = sub.add_parser("verify", parents=[common], help="re-check validity certificates of a run")
    p.add_argument("run_dir", nargs="?", default="latest")
    p.add_argument("--task", help="task id (or prefix)")
    p.add_argument("--limit", type=int, default=0, help="verify only the first N tasks")
    p.add_argument("--runner", default="subprocess", choices=["subprocess", "docker", "auto"])
    p.add_argument("--workers", type=int, default=max(1, min(8, os.cpu_count() or 2)))
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("inspect", parents=[common], help="show a run overview or one task card")
    p.add_argument("run_dir", nargs="?", default="latest")
    p.add_argument("--task", help="task id, id prefix or title words")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_inspect)

    p = sub.add_parser("export", parents=[common], help="export a run as SWE-bench JSONL or a Hugging Face dataset folder")
    p.add_argument("run_dir", nargs="?", default="latest")
    p.add_argument("--format", choices=["swebench", "hf"], default="swebench")
    p.add_argument("--out", help="output file (swebench) or folder (hf)")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("evidence", parents=[common], help="(re)write EVIDENCE.md for a run")
    p.add_argument("run_dir", nargs="?", default="latest")
    p.set_defaults(func=cmd_evidence)

    p = sub.add_parser("dashboard", parents=[common], help="serve the dashboard over a runs folder")
    p.add_argument("--runs", default=RUNS_ROOT)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.set_defaults(func=cmd_dashboard)

    p = sub.add_parser("doctor", parents=[common], help="check python, pytest, node, docker, ollama and components")
    p.add_argument("--model", default="qwen2.5:7b", help="Ollama model to look for")
    p.add_argument("--no-sandbox", action="store_true", help="skip the sandbox smoke test")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("profiles", parents=[common], help="list run profiles")
    p.set_defaults(func=cmd_profiles)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if not getattr(args, "cmd", None):
        parser.print_help()
        return 0
    try:
        return int(args.func(args) or 0)
    except (CLIError, ConfigError) as exc:
        st = _style(args, sys.stderr)
        st.write(st(f"forgebench {args.cmd}: {exc}", "bred"))
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
