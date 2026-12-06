"""Repository-level BUG-FIX tasks injected into an existing codebase (owner: F3).

Point it at any local Python repository with a pytest suite (or use the bundled
ShopCart / LendLib seed apps) and it mints SWE-bench-style bug-fix tasks:

1. **Coverage map** - the suite runs once with a tiny ``sys.settrace`` tracer
   (:func:`repo_utils.run_variants`), giving, per passing test, the source lines
   it executes.
2. **Covered injections only** - realistic single-site bugs from the shared
   operator library (:mod:`forgebench.generators.bug_ops`) are proposed only on
   lines that at least one passing test executes.
3. **Kill check** - each candidate runs against the tests that cover it (all
   candidates in one driver process). Injections that no test detects, that
   time out (infinite loops) or that break a large part of the suite are
   dropped. The tests that fail become FAIL_TO_PASS; every other test that
   passed on the clean repo is PASS_TO_PASS.
4. **Task** - the workspace is the buggy repository without the test files that
   contain FAIL_TO_PASS tests (those files are the hidden tests); the reference
   is the original module; the prompt is an issue report (symptom, failing
   example, expected vs. actual) that never names the faulty line or the fix.
5. **Proof** - with ``verify=True`` (default) every emitted task is re-checked
   end to end with :func:`repo_utils.verify_task` (F2P fail before / pass after,
   P2P pass on both).

Public API (SPEC section 6)::

    RepoBugGenerator(repo_paths=None).generate(n, seed=0)   # None => bundled seed repos
"""
from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from ..io import stable_task_id
from ..models import FileBlob, Language, Origin, Task, TaskKind, TestSpec
from . import bug_ops
from .repo_utils import (
    RepoSnapshot,
    Variant,
    bundled_repo,
    bundled_repo_paths,
    load_repo,
    run_variants,
    verify_task,
    describe_divergence,
    function_spans,
    module_name_for,
    probe_divergence,
)

__all__ = ["RepoBugGenerator", "coverage_map", "BugCandidate", "quarantine_tests", "SLOW_TEST_S"]

GENERATOR_NAME = "repo_bug"

#: Tags whose injections usually hang (infinite loops) - tried last, with a short timeout.
SLOW_TAGS = ("loop",)


@dataclass
class BugCandidate:
    """A verified injection: the bug, the tests it breaks and the tests that still pass."""

    path: str
    injection: bug_ops.Injection
    fail_to_pass: List[str]
    pass_to_pass: List[str]
    messages: Dict[str, str]


#: A test of an outside repository slower than this (seconds, untraced) is quarantined: every proof-gate
#: check re-runs the whole suite many times, so one slow test would dominate the cost of every task.
SLOW_TEST_S = 5.0
#: Time limit for one whole-suite run when a minted task is re-checked end to end.
VERIFY_TIMEOUT_S = 120.0
#: Time limit for one clean run of a whole suite (coverage baseline).
BASELINE_TIMEOUT_S = 900.0

_BASELINE: Dict[str, Tuple[List[str], Dict[str, Dict[str, List[int]]]]] = {}
_QUARANTINE: Dict[str, Dict[str, str]] = {}


def coverage_map(snapshot: RepoSnapshot) -> Tuple[List[str], Dict[str, Dict[str, List[int]]]]:
    """``(passing test ids, {test id: {source path: [executed lines]}})`` for the clean repo (cached).

    For an outside (non-bundled) repository the clean suite runs twice - once traced, once plain - and tests
    whose outcome differs between the two runs (flaky), that fail in both (environment) or that take longer than :data:`SLOW_TEST_S` (slow) are
    quarantined: they are left out of FAIL_TO_PASS / PASS_TO_PASS, deselected in every task's test command and
    recorded with their reason in ``snapshot.quarantined``. Bundled seed repos keep the single run, so their
    tasks are unchanged.
    """
    key = snapshot.digest
    if key not in _BASELINE:
        # the traced run of a large suite (more-itertools: ~800 tests) can take minutes on a busy machine
        result = run_variants(snapshot.files, [Variant("baseline")], trace=snapshot.source_modules,
                              sys_path=snapshot.pythonpath, variant_timeout_s=BASELINE_TIMEOUT_S)[0]
        passed = result.passed
        quarantine: Dict[str, str] = {}
        if not snapshot.bundled:
            plain = run_variants(snapshot.files, [Variant("baseline-plain")], sys_path=snapshot.pythonpath,
                                 variant_timeout_s=BASELINE_TIMEOUT_S)[0]
            quarantine = quarantine_tests(result, plain)
            passed = [t for t in passed if t not in quarantine]
        coverage = {tid: result.coverage.get(tid, {}) for tid in passed}
        _BASELINE[key] = (passed, coverage)
        _QUARANTINE[key] = quarantine
    if not snapshot.bundled:
        snapshot.quarantined = dict(_QUARANTINE.get(key, {}))
    passed, coverage = _BASELINE[key]
    return list(passed), {k: dict(v) for k, v in coverage.items()}


def quarantine_tests(first: Any, second: Any, slow_s: float = SLOW_TEST_S) -> Dict[str, str]:
    """``{test id: reason}`` for tests that are flaky across two clean runs, fail on both (usually the environment,
    e.g. a test that needs the package installed) or are slower than ``slow_s``."""
    out: Dict[str, str] = {}
    for tid in sorted(set(first.outcomes) | set(second.outcomes)):
        a, b = first.outcomes.get(tid), second.outcomes.get(tid)
        if a is not None and b is not None and a != b and "passed" in (a, b):
            out[tid] = f"flaky: {a or 'not run'} then {b or 'not run'} on the clean repository"
            continue
        if a == b and a in ("failed", "error"):
            msg = (second.messages.get(tid) or first.messages.get(tid) or "").strip().splitlines()
            out[tid] = "fails on the clean repository" + (f": {msg[0][:120]}" if msg else "")
            continue
        dur = second.durations.get(tid, 0.0)
        if b == "passed" and dur > slow_s:
            # no measured time in the reason: task content must not depend on machine speed
            out[tid] = f"slow: over {slow_s:.0f} s on the clean repository"
    return out


def _derive(seed: int, *parts: Any) -> int:
    text = json.dumps([seed, *parts], sort_keys=True, default=str)
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:12], 16)


class RepoBugGenerator:
    """Inject realistic bugs into a codebase and keep only the ones its own tests catch.

    Parameters
    ----------
    repo_paths: local repository directories (each with a pytest suite); ``None`` = bundled seed repos.
    operators: restrict to these ``bug_ops`` operator names (``None`` = all).
    exclude_tags: bug families to skip (e.g. ``("loop",)``).
    max_f2p: drop injections that break more tests than this (too blunt to be a realistic bug).
    max_rejects: give up on a repository after this many end-to-end verification failures in a row.
    verify: re-run every emitted task end to end (recommended).
    """

    name = GENERATOR_NAME

    def __init__(self, repo_paths: Optional[Sequence[Union[str, Path]]] = None, *,
                 operators: Optional[Sequence[str]] = None, exclude_tags: Sequence[str] = (),
                 max_f2p: int = 12, verify: bool = True, batch_size: int = 4,
                 variant_timeout_s: float = 15.0, max_rejects: int = 30) -> None:
        self.repo_paths = [Path(p) for p in repo_paths] if repo_paths is not None else None
        self.operators = list(operators) if operators is not None else None
        self.exclude_tags = tuple(exclude_tags)
        self.max_f2p = max_f2p
        self.verify = verify
        self.batch_size = max(1, batch_size)
        self.variant_timeout_s = variant_timeout_s
        self.max_rejects = max(1, int(max_rejects))   # per repo: stop after this many verify failures in a row
        self._reject_streak: Dict[str, int] = {}
        self.rejected: List[Dict[str, Any]] = []     # verification failures (for reports / debugging)

    # ------------------------------------------------------------------ repos
    def snapshots(self) -> List[RepoSnapshot]:
        if self.repo_paths is None:
            return [bundled_repo(p.name) for p in bundled_repo_paths()]
        return [load_repo(p) for p in self.repo_paths]

    # ------------------------------------------------------------- candidates
    def candidates(self, snapshot: RepoSnapshot, seed: int = 0) -> List[Tuple[str, bug_ops.Injection, List[str]]]:
        """Every injection on a covered line, as ``(path, injection, covering tests)``, in seeded order."""
        passed, coverage = coverage_map(snapshot)
        covering: Dict[Tuple[str, int], List[str]] = {}
        for tid in passed:
            for path, lines in coverage.get(tid, {}).items():
                for line in lines:
                    covering.setdefault((path, line), []).append(tid)
        found: List[Tuple[str, bug_ops.Injection, List[str]]] = []
        for path in sorted(snapshot.source_modules):
            try:
                injections = bug_ops.candidate_injections(snapshot.files[path], operators=self.operators)
            except Exception:  # noqa: BLE001 - unparsable or unsupported module
                continue
            for inj in injections:
                if inj.tag in self.exclude_tags:
                    continue
                tests = sorted(set(covering.get((path, inj.lineno), [])))
                if tests:
                    found.append((path, inj, tests))
        rng = random.Random(_derive(seed, snapshot.name, snapshot.digest[:16]))
        # round-robin over operators so frequent syntax does not dominate, shuffled within each operator
        by_op: Dict[str, List[Tuple[str, bug_ops.Injection, List[str]]]] = {}
        for item in found:
            by_op.setdefault(item[1].operator, []).append(item)
        ops = sorted(by_op)
        rng.shuffle(ops)
        for op in ops:
            rng.shuffle(by_op[op])
        ordered: List[Tuple[str, bug_ops.Injection, List[str]]] = []
        while any(by_op[op] for op in ops):
            for op in ops:
                if by_op[op]:
                    ordered.append(by_op[op].pop(0))
        fast = [c for c in ordered if c[1].tag not in SLOW_TAGS]
        slow = [c for c in ordered if c[1].tag in SLOW_TAGS]
        return fast + slow

    def killed(self, snapshot: RepoSnapshot, batch: Sequence[Tuple[str, bug_ops.Injection, List[str]]]
               ) -> List[Optional[BugCandidate]]:
        """Run each injection against its covering tests; ``None`` for survivors / hangs / blunt bugs."""
        passed, _ = coverage_map(snapshot)
        variants = [Variant(f"bug{i}", write={path: inj.source}, select=list(tests))
                    for i, (path, inj, tests) in enumerate(batch)]
        results = run_variants(snapshot.files, variants, sys_path=snapshot.pythonpath,
                               variant_timeout_s=self.variant_timeout_s)
        out: List[Optional[BugCandidate]] = []
        for (path, inj, tests), res in zip(batch, results):
            failed = sorted(t for t in res.failed if t in tests)
            if res.timed_out or res.crashed or res.collect_errors or not failed or len(failed) > self.max_f2p:
                out.append(None)
                continue
            p2p = sorted(t for t in passed if t not in failed)
            out.append(BugCandidate(path, inj, failed, p2p, {t: res.messages.get(t, "") for t in failed}))
        return out

    # ------------------------------------------------------------------ tasks
    def generate(self, n: int, seed: int = 0) -> List[Task]:
        """``n`` verified bug-fix tasks, round-robin over the repositories (deterministic for a seed)."""
        if n <= 0:
            return []
        snaps = self.snapshots()
        queues = {s.name: self.candidates(s, seed) for s in snaps}
        cursor = {s.name: 0 for s in snaps}
        ready: Dict[str, List[Task]] = {s.name: [] for s in snaps}
        seen_sources: set = set()
        tasks: List[Task] = []
        while len(tasks) < n:
            progressed = False
            for snap in snaps:
                if len(tasks) >= n:
                    break
                if not ready[snap.name]:
                    self._fill(snap, queues[snap.name], cursor, ready[snap.name], seen_sources, seed,
                               want=n - len(tasks))
                if ready[snap.name]:
                    tasks.append(ready[snap.name].pop(0))
                    progressed = True
            if not progressed:
                break
        return tasks

    def _fill(self, snap: RepoSnapshot, queue: List[Tuple[str, bug_ops.Injection, List[str]]],
              cursor: Dict[str, int], out: List[Task], seen: set, seed: int, want: int) -> None:
        while not out and cursor[snap.name] < len(queue):
            if self._reject_streak.get(snap.name, 0) >= self.max_rejects:
                return  # the suite itself is unsuitable (e.g. environment-dependent): give up on this repo
            start = cursor[snap.name]
            size = min(len(queue) - start, max(self.batch_size, want + 2))
            batch = queue[start:start + size]
            cursor[snap.name] = start + size
            for cand in self.killed(snap, batch):
                if cand is None:
                    continue
                key = hashlib.sha1(cand.injection.source.encode("utf-8")).hexdigest()
                if key in seen:
                    continue
                task = self.build_task(snap, cand, seed)
                if self.verify:
                    report = verify_task(task, variant_timeout_s=max(VERIFY_TIMEOUT_S, self.variant_timeout_s))
                    if not report["ok"]:
                        self.rejected.append({"repo": snap.name, "bug": cand.injection.meta(),
                                              "problems": report["problems"][:5]})
                        self._reject_streak[snap.name] = self._reject_streak.get(snap.name, 0) + 1
                        continue
                    self._reject_streak[snap.name] = 0
                seen.add(key)
                out.append(task)

    def build_task(self, snap: RepoSnapshot, cand: BugCandidate, seed: int = 0) -> Task:
        inj = cand.injection
        hidden_files = sorted({tid.split("::", 1)[0] for tid in cand.fail_to_pass})
        workspace = {path: text for path, text in snap.files.items() if path not in hidden_files}
        workspace[cand.path] = inj.source
        div = probe_bug(snap, cand)
        prompt = _issue_prompt(snap, cand, div)
        domain = snap.domain
        task = Task(
            task_id="",
            kind=TaskKind.BUG_FIX,
            language=Language.PYTHON,
            origin=Origin.SYNTHETIC,
            title=f"[{snap.name}] {_issue_title(cand, snap, div)}",
            prompt=prompt,
            workspace=[FileBlob(path, text) for path, text in sorted(workspace.items())],
            reference_solution=[FileBlob(cand.path, snap.files[cand.path])],
            tests=TestSpec(framework="pytest", files=[FileBlob(p, snap.files[p]) for p in hidden_files],
                           command=list(snap.test_command), timeout_s=120),
            tags=[inj.tag, domain, f"repo:{snap.name}", "kind:bug_fix", "repo-level", f"op:{inj.operator}"],
            source={
                "generator": GENERATOR_NAME,
                "seed": int(seed),
                "repo": snap.name,
                "commit": snap.commit,
                "path": cand.path,
                "license": snap.license or "unknown",
                "bundled": snap.bundled,
                "repo_digest": snap.digest[:16],
                **_outside_provenance(snap),
            },
            metadata={
                "bug": {"operator": inj.operator, "tag": inj.tag, "file": cand.path, "lineno": inj.lineno,
                        "function": inj.function, "description": inj.description},
                "fail_to_pass": list(cand.fail_to_pass),
                "pass_to_pass": list(cand.pass_to_pass),
                "domain": domain,
                "files_touched": [cand.path],
                "entrypoint": cand.path,
                "hidden_test_files": hidden_files,
                "difficulty_knobs": {"fail_to_pass": len(cand.fail_to_pass), "hidden_test_files": len(hidden_files),
                                     "module_lines": snap.files[cand.path].count("\n") + 1},
                **({"quarantined_tests": dict(sorted(snap.quarantined.items()))}
                   if not snap.bundled and snap.quarantined else {}),
            },
        )
        task.task_id = stable_task_id(task)
        return task


def _outside_provenance(snap: RepoSnapshot) -> Dict[str, Any]:
    """Extra provenance for an outside repository (empty for bundled seeds, so their tasks stay byte-identical)."""
    if snap.bundled:
        return {}
    out: Dict[str, Any] = {}
    if snap.remote:
        out["url"] = snap.remote
    if snap.license_file:
        out["license_file"] = snap.license_file
    quarantined = getattr(snap, "quarantined", None)
    if quarantined:
        out["quarantined_tests"] = len(quarantined)
    return out


# ---------------------------------------------------------------- prompts

def probe_bug(snap: RepoSnapshot, cand: BugCandidate) -> Optional[Dict[str, Any]]:
    """Run the failing scenarios on the buggy and the clean module and find the first call that differs."""
    module = module_name_for(cand.path, snap.pythonpath)
    if module is None:
        return None
    first = cand.injection.function
    names = [first] if first else []
    names += [q for q, _, _ in function_spans(snap.files[cand.path]) if q != first]
    targets = [(module, q) for q in names]
    try:
        return probe_divergence(snap.files, {cand.path: cand.injection.source}, {}, cand.fail_to_pass, targets,
                                sys_path=snap.pythonpath)
    except Exception:  # noqa: BLE001 - the prompt falls back to a prose description
        return None


def _module_of(cand: BugCandidate, snap: RepoSnapshot) -> str:
    return module_name_for(cand.path, snap.pythonpath) or cand.path


def _issue_title(cand: BugCandidate, snap: RepoSnapshot, div: Optional[Dict[str, Any]]) -> str:
    if div is not None:
        qual = div["target"].partition(":")[2]
        return f"`{qual}` gives a wrong result"
    return f"Regression in `{_module_of(cand, snap)}`"


def _leaks(text: str, inj: bug_ops.Injection) -> bool:
    """True if ``text`` would reveal the faulty or the original line."""
    for snippet in (inj.original_snippet, inj.mutated_snippet):
        s = (snippet or "").strip()
        if len(s) >= 6 and s in text:
            return True
    return False


def _error_kinds(cand: BugCandidate) -> List[str]:
    kinds = set()
    for message in cand.messages.values():
        head = (message or "").split(":", 1)[0].strip()
        if head and head.isidentifier() and head not in ("AssertionError", "assert", "Failed"):
            kinds.add(head)
    return sorted(kinds)


def _issue_prompt(snap: RepoSnapshot, cand: BugCandidate, div: Optional[Dict[str, Any]]) -> str:
    """An issue report in words: observed vs expected behaviour, never test ids, test code or the fix."""
    inj = cand.injection
    module = _module_of(cand, snap)
    lines = [f"# Bug report: {_issue_title(cand, snap, div)}", ""]
    if snap.description:
        lines += [f"**Codebase:** `{snap.name}` - {snap.description}", ""]
    lines += ["## What happens"]
    sentence = describe_divergence(div) if div is not None else ""
    if sentence and not _leaks(sentence, inj):
        lines += [f"After a recent change, `{module}` misbehaves. A minimal reproduction:", "", sentence]
    else:
        lines += [f"After a recent change, code in `{module}` gives wrong results in {len(cand.fail_to_pass)} "
                  "scenario(s) that used to work."]
    kinds = _error_kinds(cand)
    if kinds:
        lines += ["", "Some affected scenarios now fail with: " + ", ".join(f"`{k}`" for k in kinds) + "."]
    lines += ["", "## Expected behaviour",
              "The library behaves as it did before (and as its docstrings describe); everything that works today "
              "keeps working.", "", "## Notes",
              "- The cause is a single faulty spot in the library code.",
              "- Hidden acceptance tests reproduce the problem and will be run against your fix."]
    return "\n".join(lines).strip() + "\n"
