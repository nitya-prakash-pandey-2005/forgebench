"""Mutation-guided test amplification: harden weak hidden tests automatically.

``TestAmplifier(runner, max_new_tests=12, time_budget_s=60).amplify(task) -> (new_task, report)``

Idea (mutation-guided differential testing, cf. EvoSuite / Pynguin assertion
generation and DSpot amplification):

1. Mutation-test the reference (``MutationTester``); keep the SURVIVING mutants.
2. Harvest calls from the existing hidden tests whose arguments are literals
   (``is_leap(1900)``, ``mod.count_in_range([1, 2], 0, 5)``) and derive
   candidate inputs: one argument at a time replaced by boundary values
   (v-1, v+1, 0, 1, -1, -v, empty / shortened / reversed containers, ...) and
   by the integer / string constants of the reference code (+-1).
3. One sandbox run of a stdlib-only probe (``_amp_probe.py``) evaluates every
   candidate on the reference (twice: results must be identical) and on every
   surviving mutant, and reports which candidates make each mutant disagree.
4. Greedy set cover picks at most ``max_new_tests`` candidates that kill the
   most survivors; a second probe run prints the reference values for exactly
   those calls.
5. A new hidden test file (deterministic text) pins those values:
   ``assert is_leap(2000) is True`` / ``with pytest.raises(ValueError): ...``.
6. Proof: the reference must pass the new suite in the in-process harness
   (normal + reversed order) AND in 2 independent sandbox runs; tests the
   reference fails are dropped; added tests that kill no mutant in the real
   pytest run are dropped. ``after`` is measured on the SAME mutant set.

Only Python + pytest tasks are amplified; JavaScript returns the task unchanged
with a reason. Every phase checks ``time_budget_s``.
"""
from __future__ import annotations

import ast
import copy
import json
import os
import posixpath
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from forgebench.models import FileBlob, Task
from forgebench.sandbox.runner import overlay
from forgebench.validate import common, pysource
from forgebench.validate.executor import Variant
from forgebench.validate.mutation import Mutant, MutationTester

__all__ = ["TestAmplifier", "harvest_calls", "candidate_calls"]

PROBE_PATH = ".forgebench/amp_probe.py"
JOB_PATH = ".forgebench/amp_job.json"
_LINE_RE = re.compile(r"^@@AMP(-REF|-VAL|-END)? (\{.*\})\s*$")
_SKIP_CALLEES = {"print", "len", "sorted", "set", "list", "dict", "tuple", "str", "int", "float", "bool", "repr",
                 "isinstance", "range", "abs", "round", "type", "sum", "min", "max", "any", "all", "zip", "map",
                 "filter", "enumerate", "reversed", "iter", "next", "getattr", "setattr", "hasattr", "frozenset",
                 "bytes", "open", "id", "hash", "vars", "dir", "super", "object"}
MAX_CANDIDATES = 400
_PROBE_SOURCE: Optional[str] = None


def probe_source() -> str:
    global _PROBE_SOURCE
    if _PROBE_SOURCE is None:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "_amp_probe.py"), "r",
                  encoding="utf-8") as fh:
            _PROBE_SOURCE = fh.read()
    return _PROBE_SOURCE


# ============================================================================ harvesting

def _callee_text(func: ast.AST) -> Optional[str]:
    if isinstance(func, ast.Name):
        return None if func.id in _SKIP_CALLEES or func.id.startswith("_") else func.id
    if isinstance(func, ast.Attribute):
        parts = [func.attr]
        node = func.value
        while isinstance(node, ast.Attribute):
            parts.append(node.attr)
            node = node.value
        if isinstance(node, ast.Name) and node.id not in ("pytest", "self", "cls"):
            parts.append(node.id)
            return ".".join(reversed(parts))
    return None


def _literal(node: ast.AST) -> Tuple[bool, Any]:
    try:
        return True, ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return False, None


def harvest_calls(test_files: Dict[str, str]) -> Tuple[List[Tuple[str, List[Any], Dict[str, Any]]], List[str]]:
    """``([(callee, args, kwargs)], import_lines)`` from pytest files (literal arguments only)."""
    calls: List[Tuple[str, List[Any], Dict[str, Any]]] = []
    imports: List[str] = []
    seen = set()
    for path in sorted(test_files):
        if not path.endswith(".py"):
            continue
        tree = pysource.parse(test_files[path])
        if tree is None:
            continue
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)) and not (isinstance(node, ast.ImportFrom) and node.level):
                line = ast.unparse(node)
                if line not in imports:
                    imports.append(line)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            callee = _callee_text(node.func)
            if callee is None or any(isinstance(a, ast.Starred) for a in node.args) \
                    or any(k.arg is None for k in node.keywords):
                continue
            vals = [_literal(a) for a in node.args]
            kvals = {k.arg: _literal(k.value) for k in node.keywords}
            if not all(ok for ok, _ in vals) or not all(ok for ok, _ in kvals.values()):
                continue
            args = [v for _, v in vals]
            kwargs = {k: v for k, (_, v) in sorted(kvals.items())}
            key = _render(callee, args, kwargs)
            if key not in seen:
                seen.add(key)
                calls.append((callee, args, kwargs))
    return calls, imports


def _constants(sources: Sequence[str]) -> Tuple[List[int], List[float], List[str]]:
    ints: Set[int] = set()
    floats: Set[float] = set()
    strs: Set[str] = set()
    for src in sources:
        tree = pysource.parse(src)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and not isinstance(node.value, bool):
                v = node.value
                if isinstance(v, int) and abs(v) <= 10 ** 6:
                    ints.add(v)
                elif isinstance(v, float) and abs(v) <= 1e6:
                    floats.add(v)
                elif isinstance(v, str) and 0 < len(v) <= 20 and "\n" not in v:
                    strs.add(v)
    return sorted(ints), sorted(floats), sorted(strs)


def _variants_of(v: Any, pool: Tuple[List[int], List[float], List[str]]) -> List[Any]:
    ints, floats, strs = pool
    out: List[Any] = []
    if isinstance(v, bool):
        out = [not v]
    elif isinstance(v, int):
        base = [v - 1, v + 1, 0, 1, -1, -v]
        near = []
        for c in ints:
            near += [c, c - 1, c + 1]
        out = base + near
    elif isinstance(v, float):
        out = [v - 1, v + 1, 0.0, -v, v / 2, v * 2] + [float(c) for c in floats] + [float(c) for c in ints[:6]]
    elif isinstance(v, str):
        out = ["", v[:1], v[:-1], v[1:], v + v, v.upper(), v.lower(), " " + v + " ", v[::-1]] + strs
    elif isinstance(v, (list, tuple)):
        seq = list(v)
        cands = [[], seq[:1], seq[:-1], seq[1:], seq[::-1], seq + seq[-1:]]
        if seq and all(isinstance(x, int) and not isinstance(x, bool) for x in seq):
            cands += [[x + 1 for x in seq], [x - 1 for x in seq], seq[:-1] + [seq[-1] + 1], [seq[0] - 1] + seq[1:]]
            cands += [seq + [c] for c in ints[:6]]
        out = [type(v)(c) if isinstance(v, tuple) else c for c in cands]
    elif isinstance(v, dict):
        items = sorted(v.items(), key=lambda kv: repr(kv[0]))
        out = [{}] + [dict(items[:i] + items[i + 1:]) for i in range(min(len(items), 4))]
    uniq: List[Any] = []
    reprs = {repr(v)}
    for c in out:
        r = repr(c)
        if r not in reprs and len(r) <= 200:
            reprs.add(r)
            uniq.append(c)
    return uniq[:24]


def _render(callee: str, args: Sequence[Any], kwargs: Dict[str, Any]) -> str:
    parts = [repr(a) for a in args] + [f"{k}={v!r}" for k, v in sorted(kwargs.items())]
    return f"{callee}({', '.join(parts)})"


def candidate_calls(harvested: Sequence[Tuple[str, List[Any], Dict[str, Any]]], ref_sources: Sequence[str],
                    limit: int = MAX_CANDIDATES) -> List[Tuple[str, str]]:
    """Deterministic ``[(callee, args_text)]``: one-argument perturbations of the harvested calls."""
    pool = _constants(ref_sources)
    existing = {_render(c, a, k) for c, a, k in harvested}
    per_callee: Dict[str, List[Tuple[str, str]]] = {}
    seen: Set[str] = set()
    for callee, args, kwargs in harvested:
        bucket = per_callee.setdefault(callee, [])
        positions: List[Tuple[str, Any]] = [(str(i), a) for i, a in enumerate(args)] + sorted(kwargs.items())
        for pos, val in positions:
            for alt in _variants_of(val, pool):
                if pos.isdigit():
                    new_args = list(args)
                    new_args[int(pos)] = alt
                    new_kwargs = dict(kwargs)
                else:
                    new_args, new_kwargs = list(args), dict(kwargs, **{pos: alt})
                text = _render(callee, new_args, new_kwargs)
                if text in existing or text in seen:
                    continue
                seen.add(text)
                bucket.append((callee, text[len(callee) + 1:-1]))
    out: List[Tuple[str, str]] = []
    queues = [per_callee[c] for c in sorted(per_callee)]
    while len(out) < limit and any(queues):  # round-robin across callees
        for q in queues:
            if q and len(out) < limit:
                out.append(q.pop(0))
    return out


# ============================================================================ amplifier

class TestAmplifier:
    """See module doc. ``max_mutants`` is the mutation budget used for before/after."""

    __test__ = False  # not a pytest test class

    def __init__(self, runner: Any, max_new_tests: int = 12, time_budget_s: float = 60, max_mutants: int = 20,
                 mutation_tester: Optional[MutationTester] = None, **_ignored: Any) -> None:
        self.runner = runner
        self.max_new_tests = max(1, int(max_new_tests))
        self.time_budget_s = float(time_budget_s)
        self.max_mutants = max(1, int(max_mutants or 20))
        self.mutation = mutation_tester if mutation_tester is not None else MutationTester(runner)

    # ------------------------------------------------------------------ public
    def amplify(self, task: Task) -> Tuple[Task, Dict[str, Any]]:
        deadline = time.monotonic() + self.time_budget_s
        info: Dict[str, Any] = {"before": None, "after": None, "added_tests": [], "file": None,
                                "method": "mutation-guided differential testing"}
        if common.is_js(task) or common.pytest_args(task.tests.command) is None:
            info["reason"] = "amplification supports Python + pytest tasks only"
            return task, info
        res = self.mutation.run(task, self.max_mutants)
        if res.error or not res.total:
            info["reason"] = res.error or "no mutants to evaluate"
            return task, info
        before = res.killed / res.total
        info.update(before=round(before, 4), after=round(before, 4), mutants_total=res.total,
                    killed_before=res.killed, killed_after=res.killed)
        survivors = res.surviving()
        info["survivors_before"] = [m.id for m in survivors]
        if not survivors:
            info["reason"] = "no surviving mutants"
            return task, info
        tests_map = common.as_map(task.tests.files)
        harvested, imports = harvest_calls(tests_map)
        changed = common.changed_source_files(task)
        ref_map = common.as_map(task.reference_solution)
        cands = candidate_calls(harvested, [ref_map[p] for p in changed])
        info["candidates"] = len(cands)
        if not cands:
            info["reason"] = "no literal calls in the hidden tests to derive inputs from"
            return task, info
        setup = "\n".join(imports) + "\n"

        # phase 1: kill sets ---------------------------------------------------------
        if deadline - time.monotonic() <= 2:
            info["reason"] = f"time budget ({self.time_budget_s:g} s) exhausted after mutation testing"
            return task, info
        kills, usable, why = self._probe_kills(task, setup, cands, survivors, deadline)
        if kills is None:
            info["reason"] = why
            return task, info
        info["usable_candidates"] = usable
        chosen = self._greedy(kills, [m.id for m in survivors], self.max_new_tests)
        if not chosen:
            info["reason"] = "no candidate input distinguishes a surviving mutant from the reference"
            return task, info

        # phase 2: reference values of the chosen calls --------------------------------
        if time.monotonic() > deadline:
            info["reason"] = "time budget exhausted before test emission"
            return task, info
        values = self._probe_values(task, setup, cands, chosen, deadline)
        chosen = [i for i in chosen if i in values]
        if not chosen:
            info["reason"] = "reference values could not be recorded deterministically"
            return task, info

        # phase 3: emit + prove ----------------------------------------------------------
        test_path = self._test_path(task)
        mut_by_id = {m.id: m for m in survivors}
        specs = []
        for n, i in enumerate(chosen, start=1):
            callee, args = cands[i]
            killed_ids = sorted(m for m, ks in kills.items() if i in ks)
            specs.append({"index": i, "name": f"test_amplified_{n:02d}_{_ident(callee)}", "callee": callee,
                          "args": args, "value": values[i], "kills": killed_ids})
        new_task, killed_real, problems = self._prove(task, test_path, imports, specs, mut_by_id, deadline)
        info["proof"] = problems
        if new_task is None:
            info["reason"] = "; ".join(problems) or "amplified tests failed the proof"
            return task, info
        after_killed = res.killed + len(killed_real)
        info.update(after=round(after_killed / res.total, 4), killed_after=after_killed,
                    added_tests=[f"{test_path}::{s['name']}" for s in new_task.metadata["amplification"]["specs"]],
                    file=test_path, killed_mutants=sorted(killed_real))
        new_task.metadata["amplification"] = {k: info[k] for k in ("before", "after", "added_tests", "file")}
        return new_task, info

    # ------------------------------------------------------------------ probe runs
    def _probe(self, task: Task, job: Dict[str, Any], timeout_s: float) -> Tuple[List[Tuple[str, Dict[str, Any]]], str]:
        files = overlay(common.reference_files(task), [FileBlob(PROBE_PATH, probe_source()),
                                                       FileBlob(JOB_PATH, json.dumps(job, ensure_ascii=False))])
        res = common.run(self.runner, files, ["python", PROBE_PATH, JOB_PATH], max(5.0, timeout_s))
        recs = []
        for line in (res.stdout or "").splitlines():
            m = _LINE_RE.match(line.strip())
            if m:
                try:
                    recs.append((m.group(1) or "", json.loads(m.group(2))))
                except ValueError:
                    continue
        err = ((res.stderr or "").strip().splitlines() or [""])[-1][:200]
        return recs, err

    def _ref_variants(self) -> List[Dict[str, Any]]:
        return [{"id": "ref", "reference": True, "files": {}}, {"id": "ref#2", "reference": True, "files": {}}]

    def _probe_kills(self, task: Task, setup: str, cands: List[Tuple[str, str]], survivors: List[Mutant],
                     deadline: float) -> Tuple[Optional[Dict[str, Set[int]]], int, str]:
        calls = [list(c) for c in cands]
        dropped: Set[int] = set()
        pending = list(survivors)
        kills: Dict[str, Set[int]] = {}
        usable = 0
        for _attempt in range(len(survivors) + 6):
            remaining = deadline - time.monotonic()
            if remaining <= 2 or not pending:
                break
            live_calls = [c if i not in dropped else ["_forgebench_dropped", ""] for i, c in enumerate(calls)]
            job = {"setup": setup, "calls": live_calls, "variant_budget_s": 3.0, "max_list": 60, "mode": "kills",
                   "variants": self._ref_variants() + [{"id": m.id, "files": {m.path: m.source}} for m in pending]}
            recs, err = self._probe(task, job, min(remaining, 30 + 3.0 * (len(pending) + 2)))
            if not any(tag == "-REF" for tag, _ in recs):
                ref_to = [r for tag, r in recs if tag == "" and r.get("timeout") and str(r.get("id", "")).startswith("ref")]
                if ref_to and isinstance(ref_to[0].get("index"), int) and ref_to[0]["index"] >= 0:
                    dropped.add(ref_to[0]["index"])  # a candidate that is too slow on the reference
                    continue
                return None, 0, "differential probe failed on the reference: " + (err or "no output")
            usable = max([r.get("usable", 0) for tag, r in recs if tag == "-REF"] + [usable])
            done = set()
            for tag, r in recs:
                if tag != "" or str(r.get("id", "")).startswith("ref"):
                    continue
                mid = str(r.get("id"))
                done.add(mid)
                if r.get("timeout"):
                    kills.setdefault(mid, set())
                else:
                    kills[mid] = {int(i) for i in r.get("kills", []) if int(i) not in dropped}
            if not done:
                break
            pending = [m for m in pending if m.id not in done]
        return kills, usable, ""

    def _probe_values(self, task: Task, setup: str, cands: List[Tuple[str, str]], chosen: List[int],
                      deadline: float) -> Dict[int, Tuple[str, str]]:
        job = {"setup": setup, "calls": [list(c) for c in cands], "variant_budget_s": 5.0, "mode": "values",
               "want": list(chosen), "variants": self._ref_variants()}
        recs, _err = self._probe(task, job, min(max(5.0, deadline - time.monotonic()), 40))
        return {int(r["i"]): (str(r["kind"]), str(r["repr"])) for tag, r in recs if tag == "-VAL"}

    @staticmethod
    def _greedy(kills: Dict[str, Set[int]], order: List[str], k: int) -> List[int]:
        left = {m: set(s) for m, s in kills.items() if s}
        chosen: List[int] = []
        while left and len(chosen) < k:
            score: Dict[int, int] = {}
            for m in order:
                for i in left.get(m, ()):
                    score[i] = score.get(i, 0) + 1
            if not score:
                break
            best = min(score, key=lambda i: (-score[i], i))
            chosen.append(best)
            left = {m: s for m, s in left.items() if best not in s}
        return chosen

    # ------------------------------------------------------------------ emission + proof
    @staticmethod
    def _test_path(task: Task) -> str:
        py_tests = sorted(common.norm(b.path) for b in task.tests.files if b.path.endswith(".py"))
        folder = posixpath.dirname(py_tests[0]) if py_tests else "tests"
        changed = list(common.changed_source_files(task)) or ["code"]
        stem = posixpath.basename(changed[0]).rsplit(".", 1)[0]
        taken = set(common.as_map(task.tests.files)) | set(common.as_map(task.workspace))
        n = 1
        while True:
            name = f"test_amplified_{_ident(stem)}{'' if n == 1 else '_' + str(n)}.py"
            path = posixpath.join(folder, name) if folder else name
            if path not in taken:
                return path
            n += 1

    @staticmethod
    def render_file(imports: List[str], specs: List[Dict[str, Any]], mutants: Dict[str, Mutant]) -> str:
        need_pytest = any(s["value"][0] == "raise" for s in specs)
        lines = ['"""Amplified hidden tests - generated by ForgeBench (mutation-guided differential testing).',
                 "",
                 "Each test pins the reference behaviour on an input where a surviving mutant of the",
                 "reference disagrees with it. Deterministic output; regenerate instead of editing.",
                 '"""']
        imps = list(imports)
        if need_pytest and not any(re.match(r"^import pytest\b", x) for x in imps):
            imps.insert(0, "import pytest")
        lines += imps + ["", ""]
        for s in specs:
            call = f"{s['callee']}({s['args']})"
            kind, text = s["value"]
            lines.append(f"def {s['name']}():")
            for mid in s["kills"][:3]:
                m = mutants.get(mid)
                desc = (f": `{_clip(m.original)}` -> `{_clip(m.replacement)}`" if m is not None and m.original
                        else "")
                lines.append(f"    # kills {mid}{desc}")
            if kind == "raise":
                lines += [f"    with pytest.raises({text}):", f"        {call}"]
            elif text in ("True", "False", "None"):
                lines.append(f"    assert {call} is {text}")
            else:
                lines.append(f"    assert {call} == {text}")
            lines += ["", ""]
        return "\n".join(lines).rstrip() + "\n"

    def _prove(self, task: Task, test_path: str, imports: List[str], specs: List[Dict[str, Any]],
               mutants: Dict[str, Mutant], deadline: float) -> Tuple[Optional[Task], Set[str], List[str]]:
        problems: List[str] = []
        specs = list(specs)
        for _round in range(3):
            if not specs:
                return None, set(), problems + ["no amplified test survived the proof"]
            if time.monotonic() > deadline:
                return None, set(), problems + ["time budget exhausted during proof"]
            content = self.render_file(imports, specs, mutants)
            if pysource.compile_error(content, test_path) is not None:
                return None, set(), problems + ["generated test file does not compile"]
            new_task = _with_tests(task, test_path, content)
            ids = {f"{test_path}::{s['name']}": s for s in specs}
            variants = [Variant("baseline"), Variant("stress:reverse", order="reverse")] + \
                       [Variant(m.id, {m.path: m.source}) for m in mutants.values()]
            files = common.run_files(new_task, new_task.reference_solution)
            with ThreadPoolExecutor(max_workers=2) as pool:  # grading-semantics reruns overlap the harness run
                reruns = [pool.submit(common.run, self.runner, files, new_task.tests.command,
                                      new_task.tests.timeout_s) for _ in range(2)]
                raw, _xinfo = self.mutation.executor.run(new_task, variants, self.mutation.variant_timeout(1.0),
                                                         None, "auto")
                rerun_results = [f.result() for f in reruns]
            base, rev = raw.get("baseline"), raw.get("stress:reverse")
            bad_ref = set()
            for r in (base, rev):
                if r is not None:
                    bad_ref |= {t for t in r.bad if t in ids}
            if base is None or not base.passed or (rev is not None and not rev.passed):
                if bad_ref:
                    problems.append("dropped tests the reference fails: " + ", ".join(sorted(bad_ref)))
                    specs = [s for s in specs if f"{test_path}::{s['name']}" not in bad_ref]
                    continue
                return None, set(), problems + ["reference fails the amplified suite: "
                                                + (base.tail[-160:] if base is not None else "no result")]
            # real kill matrix -> keep only added tests that kill something
            useful: Set[str] = set()
            killed_real: Set[str] = set()
            for mid in mutants:
                r = raw.get(mid)
                if r is None:
                    continue
                hit = {t for t in r.bad if t in ids}
                if hit or r.status in ("timeout", "crash"):
                    if hit:
                        killed_real.add(mid)
                        useful |= hit
            pruned = [s for s in specs if f"{test_path}::{s['name']}" in useful]
            if len(pruned) != len(specs):
                problems.append(f"dropped {len(specs) - len(pruned)} test(s) that kill no mutant under pytest")
                specs = pruned
                continue
            # independent sandbox reruns of the reference (grading semantics, flakiness)
            for k, rr in enumerate(rerun_results):
                if not rr.passed:
                    return None, set(), problems + [f"reference failed sandbox rerun {k + 1} of the amplified suite"]
            new_task.metadata = dict(new_task.metadata)
            new_task.metadata["amplification"] = {"specs": [{"name": s["name"], "kills": s["kills"]} for s in specs]}
            return new_task, killed_real, problems
        return None, set(), problems + ["proof did not converge"]


def _clip(text: str, n: int = 28) -> str:
    t = " ".join(str(text).split()).replace("`", "'")
    return t if len(t) <= n else t[: n - 3] + "..."


def _ident(text: str) -> str:
    out = re.sub(r"\W+", "_", text.split(".")[-1]).strip("_").lower()
    return out or "call"


def _with_tests(task: Task, path: str, content: str) -> Task:
    new = copy.deepcopy(task)
    new.tests.files = [b for b in new.tests.files if common.norm(b.path) != path] + [FileBlob(path, content)]
    new.task_id = ""
    try:
        from forgebench.io import stable_task_id
        new.task_id = stable_task_id(new)
    except Exception:  # noqa: BLE001 - id is re-derived by the pipeline anyway
        new.task_id = (task.task_id or "task") + "-amp"
    return new
