"""Calibrator: run a solver ladder against a task's hidden tests and measure it.

``Calibrator(runner, solvers, samples=1).calibrate(task) -> CalibrationResult``

Per solver and sample: solve (visible info only) -> sanitise the patch (path policy,
anti reward hacking) -> syntax check -> overlay workspace + patch + hidden tests ->
run in the sandbox -> classify the outcome.

Failure modes (``details.solvers[<name>].modes``):
    passed         hidden tests pass
    no_patch       solver proposed no change
    invalid_patch  every proposed file was rejected (tests, conftest, outside workspace ...)
    syntax_error   a proposed Python file does not compile, or the run died on a SyntaxError
    tests_failed   hidden tests fail (FAIL_TO_PASS not fixed)
    regression     FAIL_TO_PASS fixed but a PASS_TO_PASS test now fails (needs per-test ids)
    timeout        the hidden test run hit the time limit (e.g. an infinite loop)
    crash          the solver raised an exception
    backend_error  the LLM endpoint was unreachable / timed out (infrastructure, EXCLUDED from rates)

Metrics (docs/status/F6.md has the full definitions):
- ``pass_rate``  = mean over graded (non-control, non-infra) solvers of c_s / n_s
- tiers          = docs/METRICS.md section 5 (easy >= 0.67, medium >= 0.34, hard > 0, unsolved)
- ``pass@k``     = unbiased estimator of Chen et al. (2021) for every k <= n
- controls       = null must fail, reference must pass; violations are flagged, never hidden
"""
from __future__ import annotations

import re
import time
from collections import Counter
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from forgebench.models import CalibrationResult, Difficulty, FileBlob, RunResult, SolverAttempt, Task

from . import _compat
from .base import BACKEND_ERROR, CRASH, INVALID_PATCH, SolveOutcome
from .metrics import DEFAULT_TIERS, difficulty_from_pass_rate, is_control, pass_at_k
from .parsing import MAX_FILE_CHARS, PathPolicy

SCHEMA = "forgebench.calibration/v1"
INFRA_MODES = frozenset({"backend_error"})
DEFAULT_KS = (1, 2, 5, 10)
_META_KEYS = ("cache_key", "cached", "model", "backend", "chosen", "chosen_tag", "chosen_score", "self_check",
              "n_candidates", "generator", "parse", "llm", "context", "response_chars", "reason", "control",
              "backend_error_kind", "examples", "checked")


def solver_name(solver: Any) -> str:
    return str(getattr(solver, "name", None) or type(solver).__name__)


def _invoke(solver: Any, task: Task, sample_idx: int) -> SolveOutcome:
    if callable(getattr(solver, "attempt", None)):
        out = solver.attempt(task, sample_idx=sample_idx)
        if isinstance(out, SolveOutcome):
            return out
        return SolveOutcome(list(out or []))
    return SolveOutcome(list(solver.solve(task) or []))


def sanitize_patch(files: Sequence[FileBlob], task: Task) -> Tuple[List[FileBlob], List[Dict[str, str]]]:
    """Apply the solver path policy to a patch from any (possibly third-party) solver."""
    lang = getattr(task.language, "value", task.language)
    kind = getattr(task.kind, "value", task.kind)
    policy = PathPolicy(task.workspace, lang, allow_tests=(kind == "test_writing"))
    hidden = {b.path.replace("\\", "/") for b in task.tests.files}
    kept: List[FileBlob] = []
    rejected: List[Dict[str, str]] = []
    for blob in files:
        path, _warn, reason = policy.resolve(blob.path)
        if reason is None and path in hidden:
            reason = "collides with a hidden test file"
        if reason is None and len(blob.content or "") > MAX_FILE_CHARS:
            reason = f"file larger than {MAX_FILE_CHARS} chars"
        if reason:
            rejected.append({"path": blob.path, "reason": reason})
            continue
        kept.append(FileBlob(policy.output_path(path), blob.content))
    return kept, rejected


def python_syntax_errors(files: Iterable[FileBlob]) -> List[str]:
    errs = []
    for blob in files:
        if not blob.path.endswith(".py"):
            continue
        try:
            compile(blob.content, blob.path, "exec", dont_inherit=True)
        except SyntaxError as exc:
            errs.append(f"{blob.path}:{exc.lineno}: {exc.msg}")
        except ValueError as exc:  # e.g. null bytes
            errs.append(f"{blob.path}: {exc}")
    return errs


def _canon_source(path: str, content: str) -> str:
    """Comment/format-insensitive form for Python (AST dump), whitespace-trimmed text otherwise."""
    if path.endswith(".py"):
        try:
            import ast
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                return ast.dump(ast.parse(content))
        except (SyntaxError, ValueError):
            pass
    return "\n".join(line.rstrip() for line in content.replace("\r\n", "\n").strip().split("\n"))


def patch_matches_reference(task: Task, patch: Sequence[FileBlob]) -> bool:
    """True when workspace+patch equals workspace+reference on every non-test file (up to comments/format)."""
    try:
        got = _compat.as_map(_compat.overlay(list(task.workspace), list(patch)))
        want = _compat.as_map(_compat.overlay(list(task.workspace), list(task.reference_solution)))
    except Exception:  # noqa: BLE001
        return False
    paths = {p for p in set(got) | set(want) if not _compat.is_test_path(p)}
    return all(_canon_source(p, got.get(p, "")) == _canon_source(p, want.get(p, "")) for p in sorted(paths))


_FAILED_ID = re.compile(r"^(?:FAILED|ERROR)\s+(\S+::\S+)", re.M)


def failing_test_ids(run: RunResult, framework: str = "pytest") -> Optional[Dict[str, bool]]:
    """Per-test outcomes: F4's parser when present, else failing pytest ids from the short summary."""
    try:
        from forgebench.sandbox.results import per_test_outcomes  # type: ignore[import-not-found]
        out = per_test_outcomes(run, framework)
        if isinstance(out, dict) and out:
            return {str(k): bool(v) for k, v in out.items()}
    except Exception:  # noqa: BLE001 - sibling module missing or mid-edit
        pass
    if framework != "pytest":
        return None
    ids = _FAILED_ID.findall((run.stdout or "") + "\n" + (run.stderr or ""))
    return {i.split(" ")[0]: False for i in ids} or None


def _tail(text: str, n: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else "..." + text[-n:]


class Calibrator:
    """Runs solvers through the sandbox and turns their results into a CalibrationResult."""

    def __init__(self, runner: Any = None, solvers: Optional[Sequence[Any]] = None, samples: int = 1,
                 ks: Sequence[int] = DEFAULT_KS, tiers: Optional[Mapping[str, float]] = None,
                 timeout_s: Optional[int] = None, keep_output_chars: int = 400, sanitize: bool = True,
                 **_ignored: Any) -> None:
        self.runner = runner if runner is not None else _compat.default_runner()
        if solvers is None:
            from .solvers import default_solvers
            solvers = default_solvers()
        self.solvers = list(solvers)
        self.samples = max(1, int(samples or 1))
        self.ks = sorted({int(k) for k in ks if int(k) >= 1})
        self.tiers = dict(DEFAULT_TIERS)
        self.tiers.update(tiers or {})
        self.timeout_s = timeout_s
        self.keep_output_chars = int(keep_output_chars)
        self.sanitize = sanitize

    # ------------------------------------------------------------------ one attempt
    def _attempt(self, task: Task, solver: Any, name: str, control: bool, sample_idx: int) -> Dict[str, Any]:
        t0 = time.perf_counter()
        try:
            outcome = _invoke(solver, task, sample_idx)
        except Exception as exc:  # noqa: BLE001 - a broken solver must not kill calibration
            outcome = SolveOutcome([], error=f"{type(exc).__name__}: {exc}"[:400], error_kind=CRASH)
        solve_s = time.perf_counter() - t0
        files = list(outcome.files or [])
        rejected: List[Dict[str, str]] = []
        if self.sanitize and not control:
            files, rejected = sanitize_patch(files, task)
        rec: Dict[str, Any] = {"sample": sample_idx, "passed": False, "mode": None, "solve_s": round(solve_s, 3),
                               "test_s": 0.0, "files": [b.path for b in files]}
        if rejected:
            rec["rejected_files"] = rejected[:10]
        meta = {k: outcome.meta[k] for k in _META_KEYS if k in (outcome.meta or {})}
        if meta:
            rec["meta"] = meta
        error = outcome.error
        if outcome.error_kind == BACKEND_ERROR:
            rec["mode"] = "backend_error"
        elif outcome.error_kind == CRASH:
            rec["mode"] = "crash"
        elif not files and not control:
            rec["mode"] = "invalid_patch" if (rejected or outcome.error_kind == INVALID_PATCH) else "no_patch"
            if rejected and not error:
                error = f"all files rejected: {rejected[0]['reason']}"
        if rec["mode"] is None:
            syntax = [] if control else python_syntax_errors(files)
            if syntax:
                rec["mode"] = "syntax_error"
                error = syntax[0]
            else:
                rec.update(self._grade(task, files))
                error = rec.pop("_error", None) or error
        if rec["passed"] and not control:
            # False-pass audit signal: a passing patch that is not equivalent to the reference
            # is either an alternative correct fix or a sign of weak tests (expert review).
            rec["matches_reference"] = patch_matches_reference(task, files)
        rec["duration_s"] = round(time.perf_counter() - t0, 3)
        if error and not rec["passed"]:
            rec["error"] = str(error)[:400]
        return rec

    def _grade(self, task: Task, patch: List[FileBlob]) -> Dict[str, Any]:
        t0 = time.perf_counter()
        try:
            run = _compat.hidden_test_run(self.runner, task, patch, self.timeout_s)
        except Exception as exc:  # noqa: BLE001
            return {"passed": False, "mode": "crash", "test_s": round(time.perf_counter() - t0, 3),
                    "_error": f"runner raised {type(exc).__name__}: {exc}"}
        out: Dict[str, Any] = {"passed": bool(run.passed), "test_s": round(time.perf_counter() - t0, 3),
                               "tests_passed": int(run.tests_passed or 0), "tests_failed": int(run.tests_failed or 0)}
        total = out["tests_passed"] + out["tests_failed"]
        out["pass_fraction"] = round(out["tests_passed"] / total, 4) if total else (1.0 if run.passed else None)
        text = f"{run.stdout or ''}\n{run.stderr or ''}"
        if run.passed:
            out["mode"] = "passed"
            return out
        if run.timed_out:
            out["mode"] = "timeout"
        elif re.search(r"\b(SyntaxError|IndentationError|TabError)\b", text):
            out["mode"] = "syntax_error"
        else:
            out["mode"] = "tests_failed"
            per_test = failing_test_ids(run, task.tests.framework)
            f2p = [str(x) for x in task.metadata.get("fail_to_pass") or []]
            p2p = [str(x) for x in task.metadata.get("pass_to_pass") or []]
            if per_test:
                failed = {k for k, v in per_test.items() if not v}
                out["failed_tests"] = sorted(failed)[:20]
                if f2p and p2p and failed and not (failed & set(f2p)) and failed <= set(p2p):
                    out["mode"] = "regression"
        out["output_tail"] = _tail(text, self.keep_output_chars)
        out["_error"] = f"{out['mode']}: {out['tests_failed']} failed, {out['tests_passed']} passed"
        return out

    # ------------------------------------------------------------------ one task
    def calibrate(self, task: Task) -> CalibrationResult:
        attempts: List[SolverAttempt] = []
        solvers_detail: Dict[str, Dict[str, Any]] = {}
        cache_keys: List[str] = []
        for solver in self.solvers:
            name = solver_name(solver)
            control = is_control(name, solver)
            n_draw = self.samples if (getattr(solver, "stochastic", False) and not control) else 1
            recs = [self._attempt(task, solver, name, control, i) for i in range(n_draw)]
            for r in recs:
                attempts.append(SolverAttempt(solver=name, passed=bool(r["passed"]), duration_s=r["duration_s"],
                                              error=(f"{r['mode']}: {r.get('error', '')}".strip(": ")[:300]
                                                     if not r["passed"] else None)))
                key = (r.get("meta") or {}).get("cache_key")
                if key:
                    cache_keys.append(key)
            graded = [r for r in recs if r["mode"] not in INFRA_MODES]
            n, c = len(graded), sum(1 for r in graded if r["passed"])
            fractions = [r["pass_fraction"] for r in graded if isinstance(r.get("pass_fraction"), (int, float))]
            detail = {
                "control": control, "n": n, "c": c, "draws": n_draw,
                "pass_at_k": {str(k): (round(v, 6) if v is not None else None)
                              for k in self.ks if k <= max(n, 1) for v in [pass_at_k(n, c, k)]},
                "modes": dict(Counter(r["mode"] for r in recs)),
                "mean_pass_fraction": round(sum(fractions) / len(fractions), 4) if fractions else None,
                "attempts": recs,
            }
            if name in solvers_detail:   # two solvers with the same name: keep both, suffix the second
                name = f"{name}#{len(solvers_detail)}"
            solvers_detail[name] = detail

        graded_names = [s for s, d in solvers_detail.items() if not d["control"] and d["n"] > 0]
        excluded = {s: "every attempt hit a backend error" for s, d in solvers_detail.items()
                    if not d["control"] and d["n"] == 0}
        rates = [solvers_detail[s]["c"] / solvers_detail[s]["n"] for s in graded_names]
        pass_rate = sum(rates) / len(rates) if rates else 0.0
        difficulty = difficulty_from_pass_rate(pass_rate, self.tiers) if rates else Difficulty.UNSOLVED

        controls: Dict[str, Dict[str, Any]] = {}
        violations: List[str] = []
        for s, d in solvers_detail.items():
            if not d["control"] or d["n"] == 0:
                continue
            base = s.split(":", 1)[0].split("#", 1)[0]
            passed = d["c"] == d["n"]
            expect = base != "null"
            ok = passed == expect
            controls[s] = {"passed": passed, "expected_pass": expect, "ok": ok}
            if not ok:
                violations.append("null control passed: the untouched workspace already passes (trivial task?)"
                                  if base == "null" else
                                  "reference control failed: harness / overlay problem or flaky tests")
        details: Dict[str, Any] = {
            "schema": SCHEMA, "samples": self.samples, "ks": self.ks,
            "solvers": solvers_detail,
            "pass_at_k": {s: d["pass_at_k"] for s, d in solvers_detail.items()},
            "graded_solvers": graded_names,
            "tier_rule": dict(self.tiers),
            "tier_basis": "mean c/n over graded solvers" if rates else "no graded solvers -> unsolved",
            "controls": controls, "control_violations": violations, "harness_ok": not violations,
            "runner": str(getattr(self.runner, "name", type(self.runner).__name__)),
        }
        if excluded:
            details["excluded_solvers"] = excluded
        if cache_keys:
            details["llm_cache_keys"] = sorted(set(cache_keys))
        return CalibrationResult(task_id=task.task_id, attempts=attempts, pass_rate=round(pass_rate, 6),
                                 difficulty=difficulty, details=details)

    def calibrate_many(self, tasks: Iterable[Task]) -> List[CalibrationResult]:
        return [self.calibrate(t) for t in tasks]

    def describe(self) -> Dict[str, Any]:
        def desc(s: Any) -> Dict[str, Any]:
            fn = getattr(s, "describe", None)
            return fn() if callable(fn) else {"name": solver_name(s), "class": type(s).__name__}
        return {"schema": SCHEMA, "samples": self.samples, "ks": self.ks, "tiers": dict(self.tiers),
                "runner": str(getattr(self.runner, "name", type(self.runner).__name__)),
                "solvers": [desc(s) for s in self.solvers]}
