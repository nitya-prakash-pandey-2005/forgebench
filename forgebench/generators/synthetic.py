"""Synthetic bug-fix tasks from the bundled seed-function library (owner F2).

``SyntheticBugGenerator(seeds_dir=None, languages=None, n_bugs=1)`` (registry alias
``synthetic``) turns every documented seed function into issue-style bug-fix tasks:

1. a realistic bug is injected with :mod:`forgebench.generators.bug_ops`
   (``n_bugs`` > 1 injects bugs into several functions of the same module);
2. the seed's own test-suite is executed in-process against the buggy module: an
   injection is kept only if at least one test catches it (those tests become
   FAIL_TO_PASS, the rest PASS_TO_PASS) and no test runs away (endless loop);
3. the bug report is written like a real issue: symptom + a reproducible failing
   example (``call -> actual`` vs ``expected``) computed by *running* the original
   and the buggy code on documented example calls. The fix, the operator and the
   hidden test code never appear in the prompt.

Everything is deterministic for a given ``seed``: ``generate(n, seed)`` returns a
prefix of ``generate(n + k, seed)``.

Seed layout (one folder per module; see docs/status/F2.md)::

    seeds/functions/<module>/<module>.py        implementation (several functions)
    seeds/functions/<module>/test_<module>.py   pytest suite (plain test_* functions)
    seeds/functions/<module>/seed.json          domain, summary, per-function ACs -> tests, example calls
    seeds/js/<module>/<module>.js               CommonJS module (module.exports = {...})
    seeds/js/<module>/<module>.test.js          node:test suite (synchronous test(name, fn))
    seeds/js/<module>/seed.json

This module also hosts the shared seed loader and the in-process test harnesses
used by :mod:`forgebench.generators.spec`.
"""
from __future__ import annotations

import ast
import hashlib
import json
import random
import shutil
import subprocess
import sys
import types
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from forgebench.generators import bug_ops
from forgebench.io import stable_task_id
from forgebench.models import FileBlob, Language, Origin, Task, TaskKind, TestSpec

__all__ = [
    "SEEDS_ROOT",
    "SeedModule",
    "SeedFunction",
    "SuiteResult",
    "load_seeds",
    "run_python_suite",
    "run_js_suite",
    "eval_examples",
    "function_span",
    "SyntheticBugGenerator",
]

SEEDS_ROOT = Path(__file__).resolve().parent / "seeds"
LICENSE = "MIT"
PY_LINE_BUDGET = 200_000        # traced events per test / example (endless-loop guard)
JS_TIMEOUT_MS = 1000            # per test / example inside node's vm
_NODE = shutil.which("node")


# =================================================================== seed model

@dataclass
class SeedFunction:
    name: str
    requirements: List[Dict[str, Any]]      # [{"text": ..., "tests": [test names]}]
    examples: List[str]                     # call expressions in the seed's language
    module: "SeedModule" = field(repr=False, default=None)  # type: ignore[assignment]

    @property
    def qualname(self) -> str:
        return f"{self.module.name}:{self.name}"

    def requirement_lines(self, start: int = 1) -> List[str]:
        return [f"AC{start + i}: {r['text']}" for i, r in enumerate(self.requirements)]

    def ac_to_tests(self, start: int = 1) -> Dict[str, List[str]]:
        return {f"AC{start + i}": [self.module.test_id(t) for t in r["tests"]]
                for i, r in enumerate(self.requirements)}


@dataclass
class SeedModule:
    language: str                           # "python" | "javascript"
    name: str
    domain: str
    summary: str
    directory: Path
    source: str
    tests_source: str
    functions: Dict[str, SeedFunction]

    @property
    def path(self) -> str:                  # path inside the task workspace
        return f"{self.name}.py" if self.language == "python" else f"{self.name}.js"

    @property
    def test_path(self) -> str:
        return f"tests/test_{self.name}.py" if self.language == "python" else f"{self.name}.test.js"

    @property
    def repo_path(self) -> str:             # provenance path inside the ForgeBench repo
        sub = "functions" if self.language == "python" else "js"
        return f"forgebench/generators/seeds/{sub}/{self.name}/{self.path}"

    def test_id(self, test_name: str) -> str:
        return f"{self.test_path}::{test_name}"

    def tests_spec(self) -> TestSpec:
        files = [FileBlob(self.test_path, self.tests_source)]
        if self.language == "python":
            return TestSpec(framework="pytest", files=files, command=["python", "-m", "pytest", "-q"], timeout_s=60)
        return TestSpec(framework="node:test", files=files, command=["node", "--test"], timeout_s=60)


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8").replace("\r\n", "\n")


def load_seeds(seeds_dir: Optional[str] = None, languages: Optional[Iterable[str]] = None) -> List[SeedModule]:
    """Load every seed module (sorted by language, then name).

    ``seeds_dir`` points at a folder holding ``functions/`` and / or ``js/`` (default:
    the bundled library). ``languages`` filters (``python`` / ``javascript``).
    """
    root = Path(seeds_dir) if seeds_dir else SEEDS_ROOT
    langs = sorted({bug_ops.normalise_language(x) for x in languages}) if languages else ["javascript", "python"]
    out: List[SeedModule] = []
    for lang in ("python", "javascript"):
        if lang not in langs:
            continue
        base = root / ("functions" if lang == "python" else "js")
        if not base.is_dir():
            continue
        for d in sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith(("_", "."))):
            meta_p = d / "seed.json"
            if not meta_p.is_file():
                continue
            meta = json.loads(_read(meta_p))
            name = meta.get("module", d.name)
            if lang == "python":
                src_p, test_p = d / f"{name}.py", d / f"test_{name}.py"
            else:
                src_p, test_p = d / f"{name}.js", d / f"{name}.test.js"
            if not (src_p.is_file() and test_p.is_file()):
                continue
            mod = SeedModule(language=lang, name=name, domain=str(meta.get("domain", "general")),
                             summary=str(meta.get("summary", "")), directory=d, source=_read(src_p),
                             tests_source=_read(test_p), functions={})
            for fname in sorted(meta.get("functions", {})):
                spec = meta["functions"][fname]
                mod.functions[fname] = SeedFunction(name=fname, requirements=list(spec.get("requirements", [])),
                                                    examples=list(spec.get("examples", [])), module=mod)
            out.append(mod)
    return out


# ============================================================ python harness

class _Budget(BaseException):
    """Raised by the tracer once a test / example exceeds its step budget."""


class _Tracer:
    def __init__(self, budget: int) -> None:
        self.budget = budget
        self.steps = 0
        self.hit = False

    def __call__(self, frame, event, arg):  # noqa: ANN001 - sys.settrace protocol
        self.steps += 1
        if self.steps > self.budget:
            self.hit = True
            raise _Budget()
        return self


def _guarded(fn, budget: int = PY_LINE_BUDGET):
    """Run ``fn()`` under a step budget. Returns (ok, value_or_exc, budget_hit)."""
    tracer = _Tracer(budget)
    old = sys.gettrace()
    sys.settrace(tracer)
    try:
        value = fn()
        return True, value, False
    except _Budget:
        return False, None, True
    except RecursionError as exc:
        return False, exc, True
    except KeyboardInterrupt:
        raise
    except BaseException as exc:  # noqa: BLE001 - incl. pytest's Failed (a BaseException) and SystemExit
        return False, exc, tracer.hit
    finally:
        sys.settrace(old)


@dataclass
class SuiteResult:
    tests: Dict[str, bool]                  # test name -> passed (definition order)
    runaway: bool = False                   # some test / example hit the step budget or timeout
    load_error: Optional[str] = None
    examples: List[Tuple[str, str]] = field(default_factory=list)  # (comparison key, display text)

    @property
    def failed(self) -> List[str]:
        return [t for t, ok in self.tests.items() if not ok]

    @property
    def passed(self) -> List[str]:
        return [t for t, ok in self.tests.items() if ok]


_EXAMPLE_GLOBALS = {"Decimal": Decimal, "date": date, "datetime": datetime, "timedelta": timedelta}


def _load_py_module(name: str, source: str) -> Tuple[Optional[types.ModuleType], Optional[str], bool]:
    mod = types.ModuleType(name)
    mod.__file__ = f"{name}.py"
    try:
        code = compile(source, f"{name}.py", "exec", dont_inherit=True)
    except SyntaxError as exc:
        return None, f"SyntaxError: {exc}", False
    ok, err, runaway = _guarded(lambda: exec(code, mod.__dict__))
    if not ok:
        return None, f"{type(err).__name__}: {err}" if err is not None else "import runaway", runaway
    return mod, None, False


def _clip(text: str, limit: int = 140) -> str:
    """Shorten a long value for the bug report (the comparison key stays exact)."""
    if len(text) <= limit:
        return text
    return f"{text[:limit - 30]} ... {text[-20:]} ({len(text)} chars)"


def _py_outcome(ok: bool, value: Any) -> Tuple[str, str]:
    if ok:
        r = repr(value)
        return "ret:" + r, f"returns `{_clip(r)}`"
    if value is None:
        return "runaway", "never returns (runs away)"
    msg = str(value)
    shown = _clip(f"{type(value).__name__}: {msg}" if msg else type(value).__name__)
    return "exc:" + type(value).__name__, f"raises `{shown}`"


def run_python_suite(module_name: str, source: str, tests_source: str,
                     examples: Sequence[str] = ()) -> SuiteResult:
    """Execute a seed's pytest-style suite (plain ``test_*`` functions) in-process.

    The module is loaded fresh from ``source`` and registered in ``sys.modules`` only
    while the test file is executed (so ``from <module> import f`` binds to it).
    Every test and example call runs under a step budget, so an injected endless
    loop is reported as ``runaway`` instead of hanging the generator.
    """
    mod, err, runaway = _load_py_module(module_name, source)
    test_ns: Dict[str, Any] = {"__name__": f"test_{module_name}"}
    saved = sys.modules.get(module_name)
    try:
        if mod is not None:
            sys.modules[module_name] = mod
        code = compile(tests_source, f"test_{module_name}.py", "exec", dont_inherit=True)
        if mod is not None:
            exec(code, test_ns)
        else:
            for node in ast.parse(tests_source).body:  # names only, so F2P lists stay complete
                if isinstance(node, ast.FunctionDef) and node.name.startswith("test"):
                    test_ns[node.name] = None
    finally:
        if saved is not None:
            sys.modules[module_name] = saved
        else:
            sys.modules.pop(module_name, None)
    names = [k for k, v in test_ns.items() if k.startswith("test") and (v is None or callable(v))]
    res = SuiteResult(tests={}, runaway=runaway, load_error=err)
    for name in names:
        fn = test_ns[name]
        if mod is None or fn is None:
            res.tests[name] = False
            continue
        ok, _val, hit = _guarded(fn)
        res.tests[name] = ok
        res.runaway |= hit
    if examples:
        res.examples = eval_examples("python", module_name, source, examples, _mod=mod)
    return res


def eval_examples(language: str, module_name: str, source: str, examples: Sequence[str],
                  _mod: Optional[types.ModuleType] = None) -> List[Tuple[str, str]]:
    """Evaluate example call expressions in order on ONE fresh module instance.

    Returns ``(key, display)`` per example: ``key`` compares behaviour (value repr or
    exception type), ``display`` is the issue-report wording (``returns `x``` ...).
    """
    if bug_ops.normalise_language(language) == "javascript":
        return run_js_suite(module_name, [source], "", examples)[0].examples
    mod = _mod
    if mod is None:
        mod, err, _ = _load_py_module(module_name, source)
        if mod is None:
            return [("load-error", f"fails to import (`{err}`)")] * len(examples)
    ns = dict(_EXAMPLE_GLOBALS)
    ns.update(mod.__dict__)
    out = []
    for expr in examples:
        ok, val, _hit = _guarded(lambda e=expr: eval(e, ns))  # noqa: S307 - bundled, trusted seed examples
        out.append(_py_outcome(ok, val))
    return out


# ================================================================ JS harness

_JS_HARNESS = r"""
'use strict';
const vm = require('vm');
const util = require('util');
const assert = require('assert');
const data = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const TIMEOUT = data.timeout;
function show(v) { return util.inspect(v, {depth: 6, breakLength: Infinity, compact: true}); }
function errText(e) {
  if (e && typeof e === 'object' && 'name' in e) return e.message ? e.name + ': ' + e.message : e.name;
  return String(e);
}
const results = [];
for (const src of data.sources) {
  const row = {tests: {}, runaway: false, load_error: null, examples: []};
  const ctx = vm.createContext({console: {log() {}, error() {}, warn() {}}});
  const mod = {exports: {}};
  const tests = [];
  const testFn = function (name, a, b) { tests.push([String(name), typeof a === 'function' ? a : b]); };
  testFn.test = testFn; testFn.it = testFn;
  ctx.__mod = mod;
  ctx.__req = function (name) {
    if (name === 'node:test' || name === 'test') return testFn;
    if (name === 'node:assert' || name === 'assert') return assert;
    if (name === 'node:assert/strict' || name === 'assert/strict') return assert.strict;
    if (name === './' + data.module || name === './' + data.module + '.js') return mod.exports;
    throw new Error('module not available in the seed harness: ' + name);
  };
  let loaded = true;
  try {
    vm.runInContext('(function (module, exports, require) {' + src + '\n})(__mod, __mod.exports, __req);', ctx,
                    {timeout: TIMEOUT, filename: data.module + '.js'});
  } catch (e) {
    loaded = false;
    row.load_error = errText(e);
    if (e && e.code === 'ERR_SCRIPT_EXECUTION_TIMEOUT') row.runaway = true;
  }
  if (data.tests) {
    const tmod = {exports: {}};
    ctx.__tmod = tmod;
    try {
      vm.runInContext('(function (module, exports, require) {' + data.tests + '\n})(__tmod, __tmod.exports, __req);',
                      ctx, {timeout: TIMEOUT, filename: data.module + '.test.js'});
    } catch (e) {
      row.load_error = row.load_error || ('test file: ' + errText(e));
    }
    for (const [name, fn] of tests) {
      if (!loaded || typeof fn !== 'function') { row.tests[name] = false; continue; }
      ctx.__t = fn;
      try {
        const r = vm.runInContext('__t()', ctx, {timeout: TIMEOUT});
        row.tests[name] = !(r && typeof r.then === 'function');  // async tests are not supported in seeds
      } catch (e) {
        row.tests[name] = false;
        if (e && e.code === 'ERR_SCRIPT_EXECUTION_TIMEOUT') row.runaway = true;
      }
    }
  }
  const names = Object.keys(mod.exports || {}).filter((k) => /^[A-Za-z_$][\w$]*$/.test(k));
  for (const expr of data.examples) {
    if (!loaded) { row.examples.push(['load-error', 'fails to load (`' + row.load_error + '`)']); continue; }
    try {
      const v = vm.runInContext('(() => { const {' + names.join(', ') + '} = __mod.exports; return (' + expr +
                                '); })()', ctx, {timeout: TIMEOUT});
      const s = show(v);
      row.examples.push(['ret:' + s, 'returns `' + s + '`']);
    } catch (e) {
      if (e && e.code === 'ERR_SCRIPT_EXECUTION_TIMEOUT') {
        row.runaway = true;
        row.examples.push(['runaway', 'never returns (runs away)']);
      } else {
        row.examples.push(['exc:' + (e && e.name ? e.name : 'Error'), 'throws `' + errText(e) + '`']);
      }
    }
  }
  results.push(row);
}
process.stdout.write(JSON.stringify(results));
"""


def _clip_display(display: str) -> str:
    """Clip the value inside a ``returns `...``` / ``throws `...``` display string."""
    head, sep, rest = display.partition("`")
    if not sep or not rest.endswith("`"):
        return display
    return f"{head}`{_clip(rest[:-1])}`"


def node_available() -> bool:
    return _NODE is not None


def run_js_suite(module_name: str, sources: Sequence[str], tests_source: str,
                 examples: Sequence[str] = ()) -> List[SuiteResult]:
    """Run a node:test-style suite against several module sources in ONE node process.

    Each source gets a fresh ``vm`` context; ``require('node:test')`` is replaced by a
    collector (synchronous ``test(name, fn)`` only) and every test / example runs with a
    timeout, so an injected endless loop is reported as ``runaway``.
    """
    if not sources:
        return []
    if _NODE is None:
        raise RuntimeError("node is not installed: JavaScript seeds are unavailable")
    payload = json.dumps({"module": module_name, "sources": list(sources), "tests": tests_source,
                          "examples": list(examples), "timeout": JS_TIMEOUT_MS})
    proc = subprocess.run([_NODE, "-e", _JS_HARNESS], input=payload, capture_output=True, text=True,
                          encoding="utf-8", timeout=60 + 3 * len(sources))
    if proc.returncode != 0:
        raise RuntimeError(f"JS seed harness failed: {proc.stderr[-800:]}")
    rows = json.loads(proc.stdout)
    return [SuiteResult(tests={k: bool(v) for k, v in r["tests"].items()}, runaway=bool(r["runaway"]),
                        load_error=r["load_error"], examples=[(k, _clip_display(d)) for k, d in r["examples"]])
            for r in rows]


# ======================================================== function spans

def function_span(language: str, source: str, name: str) -> Optional[Tuple[int, int]]:
    """Character span of the top-level function ``name`` (decorators / JSDoc excluded)."""
    if bug_ops.normalise_language(language) == "python":
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return None
        lines = source.splitlines(keepends=True)
        starts = [0]
        for ln in lines:
            starts.append(starts[-1] + len(ln))
        for st in tree.body:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)) and st.name == name:
                first = min([st.lineno] + [d.lineno for d in st.decorator_list])
                return starts[first - 1], starts[st.end_lineno]
        return None
    toks = [t for t in bug_ops._js_tokenize(source) if t.kind not in ("ws", "comment")]
    match = bug_ops._js_match(toks)
    depth = 0
    for i, t in enumerate(toks):
        if t.kind == "punct" and t.text in ("(", "[", "{"):
            depth += 1
        elif t.kind == "punct" and t.text in (")", "]", "}"):
            depth -= 1
        elif depth == 0 and t.text == "function" and i + 2 < len(toks) and toks[i + 1].text == name \
                and toks[i + 2].text == "(":
            k = match[i + 2] + 1
            if k < len(toks) and toks[k].text == "{":
                return t.start, toks[match[k]].end
    return None


def js_body_span(source: str, name: str) -> Optional[Tuple[int, int, str]]:
    """(start, end, signature) of the *inside* of a top-level JS function body."""
    span = function_span("javascript", source, name)
    if span is None:
        return None
    s, e = span
    toks = [t for t in bug_ops._js_tokenize(source[s:e]) if t.kind not in ("ws", "comment")]
    match = bug_ops._js_match(toks)
    k = match[2] + 1
    sig = source[s + toks[2].start: s + toks[match[2]].end]
    return s + toks[k].end, s + toks[match[k]].start, f"{name}{sig}"


# ================================================================ generator

_BUG_TITLE = {
    "wrong": "`{fn}()` returns a wrong result",
    "accepts": "`{fn}()` accepts invalid input",
    "crash": "`{fn}()` crashes on valid input",
    "error": "`{fn}()` raises the wrong error",
    "hang": "`{fn}()` never returns",
}


def _classify(expected_key: str, actual_key: str) -> str:
    if actual_key == "runaway":
        return "hang"
    e_exc, a_exc = expected_key.startswith("exc:"), actual_key.startswith("exc:")
    if e_exc and not a_exc:
        return "accepts"
    if a_exc and not e_exc:
        return "crash"
    if e_exc and a_exc:
        return "error"
    return "wrong"


def _symptom(kind: str, expected: str, actual: str) -> str:
    if kind == "accepts":
        return f"it {actual} instead of rejecting the input (expected: it {expected})"
    if kind == "crash":
        return f"it {actual} (expected: it {expected})"
    return f"it {actual}, but it should {_should(expected)}"


def _should(expected: str) -> str:
    if expected.startswith("returns "):
        return "return " + expected[len("returns "):]
    if expected.startswith("raises "):
        return "raise " + expected[len("raises "):]
    if expected.startswith("throws "):
        return "throw " + expected[len("throws "):]
    return expected


@dataclass
class _Single:
    inj: bug_ops.Injection
    func_text: str                          # mutated text of the function (for splicing)
    f2p: List[str]
    p2p: List[str]
    example: Tuple[str, str, str, str]      # (expression, expected display, actual display, kind)


class SyntheticBugGenerator:
    """Issue-style bug-fix tasks from the seed library (Python + JavaScript).

    Parameters
    ----------
    seeds_dir: folder with ``functions/`` and / or ``js/`` seed packs (default: bundled).
    languages: subset of ``["python", "javascript"]`` (default: both; JS needs ``node``).
    n_bugs: bugs per task (difficulty knob). With ``n_bugs > 1`` the bugs sit in
        different functions of the same module and the report lists one symptom each.
    operators / exclude_tags: optional bug_ops filters.
    """

    name = "synthetic"

    def __init__(self, seeds_dir: Optional[str] = None, languages: Optional[Sequence[str]] = None,
                 n_bugs: int = 1, operators: Optional[Sequence[str]] = None,
                 exclude_tags: Sequence[str] = ()) -> None:
        langs = list(languages) if languages else ["python", "javascript"]
        langs = [bug_ops.normalise_language(x) for x in langs]
        if "javascript" in langs and not node_available():
            langs = [x for x in langs if x != "javascript"]
        self.languages = sorted(set(langs))
        self.n_bugs = max(1, int(n_bugs))
        self.operators = list(operators) if operators else None
        self.exclude_tags = tuple(exclude_tags)
        self.modules = load_seeds(seeds_dir, self.languages)
        self.chunk = 8  # candidates evaluated per harness call (one node process per chunk for JS)
        self._state: Dict[Tuple[str, str, str, int], Dict[str, Any]] = {}
        self._baseline: Dict[Tuple[str, str], SuiteResult] = {}

    # ---------------------------------------------------------------- entries
    def entries(self) -> List[Tuple[SeedModule, SeedFunction]]:
        out = []
        for m in self.modules:
            if self.n_bugs > 1 and len(m.functions) < self.n_bugs:
                continue
            for f in m.functions.values():
                out.append((m, f))
        return out

    def baseline(self, mod: SeedModule) -> SuiteResult:
        """Original module: every test must pass (a broken seed raises)."""
        key = (mod.language, mod.name)
        if key not in self._baseline:
            res = self._run(mod, [mod.source], [])[0]
            if res.load_error or res.failed or res.runaway:
                raise RuntimeError(f"seed {mod.language}:{mod.name} is broken: "
                                   f"{res.load_error or res.failed or 'runaway'}")
            self._baseline[key] = res
        return self._baseline[key]

    def _run(self, mod: SeedModule, sources: Sequence[str], examples: Sequence[str]) -> List[SuiteResult]:
        if mod.language == "python":
            return [run_python_suite(mod.name, s, mod.tests_source, examples) for s in sources]
        return run_js_suite(mod.name, sources, mod.tests_source, examples)

    # ------------------------------------------------------------- singles
    def _ordered_candidates(self, mod: SeedModule, fn: SeedFunction, seed: int) -> List[bug_ops.Injection]:
        cands = [c for c in bug_ops.candidate_injections(mod.source, function=fn.name, operators=self.operators,
                                                         language=mod.language)
                 if c.tag not in self.exclude_tags]
        rng = random.Random(f"forgebench-synthetic:{seed}:{mod.language}:{mod.name}:{fn.name}")
        by_op: Dict[str, List[bug_ops.Injection]] = {}
        for c in cands:
            by_op.setdefault(c.operator, []).append(c)
        ops = sorted(by_op)
        rng.shuffle(ops)
        for op in ops:
            rng.shuffle(by_op[op])
        order: List[bug_ops.Injection] = []
        depth = 0
        while len(order) < len(cands):  # round-robin over operators: diverse bug families first
            for op in ops:
                if depth < len(by_op[op]):
                    order.append(by_op[op][depth])
            depth += 1
        return order

    def single_at(self, mod: SeedModule, fn: SeedFunction, seed: int, idx: int) -> Optional[_Single]:
        """The ``idx``-th kept single-bug injection of ``fn`` (lazy, evaluated in chunks)."""
        key = (mod.language, mod.name, fn.name, seed)
        st = self._state.get(key)
        if st is None:
            self.baseline(mod)
            span = function_span(mod.language, mod.source, fn.name)
            base_ex = self._run(mod, [mod.source], fn.examples)[0].examples
            st = self._state[key] = {"order": self._ordered_candidates(mod, fn, seed), "pos": 0, "kept": [],
                                     "span": span, "base_ex": base_ex}
        order, kept, span = st["order"], st["kept"], st["span"]
        while len(kept) <= idx and st["pos"] < len(order) and span is not None:
            chunk = order[st["pos"]: st["pos"] + self.chunk]
            st["pos"] += len(chunk)
            results = self._run(mod, [c.source for c in chunk], fn.examples)
            for inj, res in zip(chunk, results):
                if res.load_error or res.runaway or not res.failed:
                    continue  # not caught by any test (or not loadable / runs away)
                example = self._repro(fn.examples, st["base_ex"], res.examples)
                if example is None:
                    continue  # no reproducible failing example: not reportable as an issue
                mspan = function_span(mod.language, inj.source, fn.name)
                if mspan is None or inj.source[:mspan[0]] != mod.source[:span[0]] \
                        or inj.source[mspan[1]:] != mod.source[span[1]:]:
                    continue  # the mutation must stay inside the function (splicing relies on it)
                kept.append(_Single(inj=inj, func_text=inj.source[mspan[0]:mspan[1]], f2p=res.failed,
                                    p2p=res.passed, example=example))
        return kept[idx] if idx < len(kept) else None

    def singles(self, mod: SeedModule, fn: SeedFunction, seed: int) -> List[_Single]:
        """Every kept single-bug injection of ``fn`` (evaluates all candidates)."""
        self.single_at(mod, fn, seed, 10 ** 9)
        return list(self._state[(mod.language, mod.name, fn.name, seed)]["kept"])

    def candidate_count(self, mod: SeedModule, fn: SeedFunction, seed: int) -> int:
        self.single_at(mod, fn, seed, 0)
        return len(self._state[(mod.language, mod.name, fn.name, seed)]["order"])

    @staticmethod
    def _repro(examples: Sequence[str], base: Sequence[Tuple[str, str]],
               mutated: Sequence[Tuple[str, str]]) -> Optional[Tuple[str, str, str, str]]:
        """First example whose behaviour differs (a wrong value beats a crash / wrong error)."""
        best = None
        for expr, (bk, bd), (mk, md) in zip(examples, base, mutated):
            if bk == mk or mk in ("runaway", "load-error") or bk in ("runaway", "load-error"):
                continue
            kind = _classify(bk, mk)
            cand = (expr, bd, md, kind)
            if kind == "wrong":
                return cand
            best = best or cand
        return best

    # ---------------------------------------------------------- task making
    def _combo(self, mod: SeedModule, fn: SeedFunction, rnd: int, seed: int) -> Optional[List[_Single]]:
        first = self.single_at(mod, fn, seed, rnd)
        if first is None:
            return None
        chosen = [first]
        if self.n_bugs == 1:
            return chosen
        rng = random.Random(f"forgebench-synthetic-multi:{seed}:{mod.name}:{fn.name}:{rnd}:{self.n_bugs}")
        others = [f for f in sorted(mod.functions) if f != fn.name]
        rng.shuffle(others)
        for other in others:
            pick = rng.randrange(4)
            s = self.single_at(mod, mod.functions[other], seed, pick) or \
                self.single_at(mod, mod.functions[other], seed, 0)
            if s is not None:
                chosen.append(s)
            if len(chosen) == self.n_bugs:
                return chosen
        return None

    def _splice(self, mod: SeedModule, combo: List[_Single]) -> str:
        spans = []
        for s in combo:
            sp = function_span(mod.language, mod.source, s.inj.function.split(".")[-1])
            spans.append((sp[0], sp[1], s.func_text))
        out = mod.source
        for a, b, text in sorted(spans, reverse=True):
            out = out[:a] + text + out[b:]
        return out

    def _task(self, mod: SeedModule, fn: SeedFunction, combo: List[_Single], seed: int) -> Optional[Task]:
        if len(combo) > 1:
            buggy = self._splice(mod, combo)
            exprs = [s.example[0] for s in combo]
            base, res = self._run(mod, [mod.source, buggy], exprs)
            if res.load_error or res.runaway or not res.failed:
                return None
            repros = []
            # report what the *combined* code does on each bug's own repro example
            for expr, (bk, bd), (mk, md) in zip(exprs, base.examples, res.examples):
                if bk == mk or mk in ("runaway", "load-error"):
                    return None
                repros.append((expr, bd, md, _classify(bk, mk)))
            f2p, p2p = res.failed, res.passed
        else:
            buggy = combo[0].inj.source
            repros = [combo[0].example]
            f2p, p2p = combo[0].f2p, combo[0].p2p
        functions = [mod.functions[s.inj.function.split(".")[-1]] for s in combo]
        return self._build(mod, functions, combo, buggy, repros, f2p, p2p, seed)

    def _build(self, mod: SeedModule, functions: List[SeedFunction], combo: List[_Single], buggy: str,
               repros: List[Tuple[str, str, str, str]], f2p: List[str], p2p: List[str], seed: int) -> Task:
        lang = mod.language
        fence = "python" if lang == "python" else "js"
        primary = functions[0]
        if len(combo) == 1:
            kind = repros[0][3]
            title = _BUG_TITLE[kind].format(fn=primary.name) + f" in {mod.path}"
        else:
            title = f"{len(combo)} bugs reported in {mod.path} ({', '.join(f.name + '()' for f in functions)})"
        lines = [f"## Bug report: {title}", ""]
        ctx = f" ({mod.summary.rstrip('.')})" if mod.summary else ""
        lines.append(f"Users of `{mod.path}`{ctx} report the following problem"
                     f"{'s' if len(combo) > 1 else ''}:")
        lines.append("")
        for k, (expr, expected, actual, kind) in enumerate(repros, 1):
            fname = functions[k - 1].name
            lines.append(f"{k}. `{fname}()`: {_symptom(kind, expected, actual)}.")
            lines.append("")
            lines.append("   Steps to reproduce:")
            lines.append("")
            lines.append(f"   ```{fence}")
            if lang == "python":
                lines.append(f"   >>> from {mod.name} import {fname}")
                lines.append(f"   >>> {expr}")
            else:
                lines.append(f"   const {{ {fname} }} = require('./{mod.name}');")
                lines.append(f"   {expr};")
            lines.append("   ```")
            lines.append("")
            lines.append(f"   - Actual: {actual}")
            lines.append(f"   - Expected: {expected} (as documented)")
            lines.append("")
        lines.append(f"Fix the bug{'s' if len(combo) > 1 else ''} in `{mod.path}` so every function behaves as its "
                     f"documentation says. Do not change any function signature; the module's existing tests and "
                     f"additional hidden tests must pass.")
        prompt = "\n".join(lines).rstrip() + "\n"

        requirements: List[str] = []
        ac_map: Dict[str, List[str]] = {}
        for f in functions:
            requirements += f.requirement_lines(len(requirements) + 1)
        start = 1
        for f in functions:
            ac_map.update(f.ac_to_tests(start))
            start += len(f.requirements)
        bugs = []
        for s in combo:
            i = s.inj
            bugs.append({"operator": i.operator, "tag": i.tag, "file": mod.path, "lineno": i.lineno,
                         "function": i.function, "description": i.description,
                         "original_snippet": i.original_snippet, "mutated_snippet": i.mutated_snippet,
                         "pattern": i.pattern})
        tags = sorted({b["tag"] for b in bugs}) + [mod.domain, lang]
        if len(combo) > 1:
            tags.append("multi-bug")
        task = Task(
            task_id="", kind=TaskKind.BUG_FIX, language=Language(lang), origin=Origin.SYNTHETIC, title=title,
            prompt=prompt, workspace=[FileBlob(mod.path, buggy)],
            reference_solution=[FileBlob(mod.path, mod.source)], tests=mod.tests_spec(),
            tags=list(dict.fromkeys(tags)),
            source={"generator": "synthetic", "seed": seed, "seed_id": primary.qualname, "repo": "forgebench-seeds",
                    "path": mod.repo_path, "license": LICENSE},
            metadata={
                "requirements": requirements,
                "ac_to_tests": ac_map,
                "fail_to_pass": [mod.test_id(t) for t in f2p],
                "pass_to_pass": [mod.test_id(t) for t in p2p],
                "bug": dict((k, bugs[0][k]) for k in ("operator", "tag", "file", "lineno", "function", "description")),
                "bugs": bugs,
                "repro": [{"call": e, "expected": x, "actual": a, "symptom": k} for e, x, a, k in repros],
                "difficulty_knobs": {"n_bugs": len(combo), "operators": [b["operator"] for b in bugs],
                                     "tags": [b["tag"] for b in bugs], "fail_to_pass": len(f2p),
                                     "module_functions": len(mod.functions),
                                     "module_loc": mod.source.count("\n")},
                "entrypoint": primary.name,
                "entrypoints": [f.name for f in functions],
                "domain": mod.domain,
                "files_touched": [mod.path],
                "seed_module": mod.name,
            },
        )
        task.task_id = stable_task_id(task)
        return task

    # ----------------------------------------------------------------- API
    def generate(self, n: int, seed: int = 0) -> List[Task]:
        if n <= 0:
            return []
        entries = self.entries()
        rng = random.Random(f"forgebench-synthetic-order:{seed}:{self.n_bugs}")
        rng.shuffle(entries)
        tasks: List[Task] = []
        seen: set = set()
        exhausted: set = set()
        rnd = 0
        while len(tasks) < n and len(exhausted) < len(entries):
            for mod, fn in entries:
                key = (mod.language, mod.name, fn.name)
                if key in exhausted:
                    continue
                if self.single_at(mod, fn, seed, rnd) is None:
                    exhausted.add(key)
                    continue
                combo = self._combo(mod, fn, rnd, seed)
                task = self._task(mod, fn, combo, seed) if combo else None
                if task is None or task.task_id in seen:
                    continue
                seen.add(task.task_id)
                tasks.append(task)
                if len(tasks) >= n:
                    break
            rnd += 1
        return tasks


synthetic = SyntheticBugGenerator
