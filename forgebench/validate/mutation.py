"""Mutation testing of a task's reference solution against its hidden tests.

``MutationTester(runner).score(task, max_mutants=20) -> (killed, total)`` and
``.surviving(task, max_mutants=20) -> List[Mutant]`` (SPEC section 6).

How it works
------------
1. **Where**: only source files the reference changes (never tests). Lines the
   reference adds/modifies are *patch-local* (tier ``patch``), the rest of a
   changed function is tier ``function``, the rest of the file tier ``file``.
2. **What** (Python, AST-located, byte-exact one-place edits):
   AOR arithmetic op swap, ROR relational op swap (boundary + negation), COR
   ``and``<->``or``, NEG ``not`` removal / condition negation, UOD unary minus
   removal, CRP constant +-1 / 0<->1 / True<->False / string emptied, RV return
   value -> None, SDL statement deletion (-> ``pass``), BCR break<->continue,
   SLC slice-bound changes, FNR ``min``<->``max`` style function swaps.
   JavaScript: the token-level equivalents (see ``jssource.mutation_sites``).
3. **Which**: deterministic sampling seeded from the task code (workspace + reference) - patch-local first,
   operator round-robin for diversity, ~1/4 of the budget kept for file-level
   mutants. Python mutants that do not compile, duplicate another mutant or
   compile to identical bytecode (Trivial Compiler Equivalence) are skipped.
4. **Run**: through ``VariantExecutor`` - in-process pytest harness (one
   sandbox run for all mutants) or one sandbox run per mutant with a bounded
   thread pool. Timeouts (infinite loops) count as kills.
5. **Report**: overall, patch-local, function-local and file-level scores,
   per-operator breakdown, kill matrix (which tests kill which mutant).

Results are cached per (task content, budget), so ``score`` then ``surviving``
costs one evaluation.
"""
from __future__ import annotations

import ast
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from forgebench.models import Task
from forgebench.validate import common, jssource, pysource
from forgebench.validate.executor import Variant, VariantExecutor, VariantResult

__all__ = ["Mutant", "MutationResult", "MutationTester", "python_candidates", "js_candidates"]

TIERS = ("patch", "function", "file")


@dataclass
class Mutant:
    id: str
    path: str
    source: str          # full mutated file content
    operator: str        # AOR, ROR, COR, NEG, UOD, CRP, RV, SDL, BCR, SLC, FNR, ASG, INC, NEGC
    lineno: int
    description: str = ""
    tier: str = "file"   # patch | function | file
    function: Optional[str] = None
    original: str = ""   # replaced snippet
    replacement: str = ""

    def to_dict(self, include_source: bool = False) -> Dict[str, Any]:
        d = {"id": self.id, "path": self.path, "operator": self.operator, "lineno": self.lineno,
             "description": self.description, "tier": self.tier, "function": self.function,
             "original": self.original, "replacement": self.replacement}
        if include_source:
            d["source"] = self.source
        return d


@dataclass
class MutationResult:
    killed: int = 0
    total: int = 0
    mutants: List[Mutant] = field(default_factory=list)
    outcomes: Dict[str, Dict[str, Any]] = field(default_factory=dict)  # id -> {status, killed, tests}
    executor: str = ""
    duration_s: float = 0.0
    error: Optional[str] = None

    @property
    def score(self) -> Optional[float]:
        return (self.killed / self.total) if self.total else None

    def surviving(self) -> List[Mutant]:
        return [m for m in self.mutants if self.outcomes.get(m.id, {}).get("status") == "survived"]

    def _scope(self, tiers: Sequence[str]) -> Dict[str, Any]:
        ms = [m for m in self.mutants if m.tier in tiers and self.outcomes.get(m.id, {}).get("counted")]
        k = sum(1 for m in ms if self.outcomes[m.id]["killed"])
        return {"killed": k, "total": len(ms), "score": round(k / len(ms), 4) if ms else None}

    def summary(self) -> Dict[str, Any]:
        by_op: Dict[str, List[int]] = {}
        for m in self.mutants:
            o = self.outcomes.get(m.id, {})
            if not o.get("counted"):
                continue
            row = by_op.setdefault(m.operator, [0, 0])
            row[1] += 1
            row[0] += 1 if o.get("killed") else 0
        return {
            "killed": self.killed, "total": self.total,
            "score": round(self.score, 4) if self.score is not None else None,
            "patch_local": self._scope(("patch",)),
            "function_local": self._scope(("patch", "function")),
            "file_level": self._scope(TIERS),
            "by_operator": {k: {"killed": v[0], "total": v[1]} for k, v in sorted(by_op.items())},
            "surviving": [dict(m.to_dict(), status="survived") for m in self.surviving()],
            "kill_matrix": {mid: o.get("tests", []) for mid, o in sorted(self.outcomes.items()) if o.get("killed")},
            "statuses": {mid: o.get("status") for mid, o in sorted(self.outcomes.items())},
            "executor": self.executor, "duration_s": round(self.duration_s, 3), "error": self.error,
        }


# ======================================================================= Python

_AOR = {ast.Add: [ast.Sub], ast.Sub: [ast.Add], ast.Mult: [ast.Div], ast.Div: [ast.Mult, ast.FloorDiv],
        ast.FloorDiv: [ast.Div], ast.Mod: [ast.FloorDiv], ast.Pow: [ast.Mult], ast.LShift: [ast.RShift],
        ast.RShift: [ast.LShift], ast.BitAnd: [ast.BitOr], ast.BitOr: [ast.BitAnd], ast.BitXor: [ast.BitOr]}
_ROR = {ast.Lt: [ast.LtE, ast.GtE], ast.LtE: [ast.Lt, ast.Gt], ast.Gt: [ast.GtE, ast.LtE],
        ast.GtE: [ast.Gt, ast.Lt], ast.Eq: [ast.NotEq], ast.NotEq: [ast.Eq], ast.Is: [ast.IsNot],
        ast.IsNot: [ast.Is], ast.In: [ast.NotIn], ast.NotIn: [ast.In]}
_SYM = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.FloorDiv: "//", ast.Mod: "%",
        ast.Pow: "**", ast.LShift: "<<", ast.RShift: ">>", ast.BitAnd: "&", ast.BitOr: "|", ast.BitXor: "^",
        ast.MatMult: "@", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Eq: "==",
        ast.NotEq: "!=", ast.Is: "is", ast.IsNot: "is not", ast.In: "in", ast.NotIn: "not in"}
_FNR_NAMES = {"min": "max", "max": "min", "any": "all", "all": "any"}
_FNR_ATTRS = {"startswith": "endswith", "endswith": "startswith", "lower": "upper", "upper": "lower",
              "floor": "ceil", "ceil": "floor", "lstrip": "rstrip", "rstrip": "lstrip"}
_QUIET_CALLS = {"print", "debug", "info", "warning", "warn", "error", "exception", "critical", "log"}


@dataclass
class _Cand:
    operator: str
    lineno: int
    edits: Tuple[Tuple[int, int, str], ...]
    description: str
    original: str
    replacement: str


def _strip_comments(seg: str) -> str:
    out = []
    for line in seg.split("\n"):
        k = line.find("#")
        out.append(line if k < 0 else line[:k] + " " * (len(line) - k))
    return "\n".join(out)


def _find_op(sm: pysource.SourceMap, start: int, end: int, sym: str) -> Optional[Tuple[int, int]]:
    """Byte span of operator ``sym`` inside [start, end) (only parens / spaces / comments around it)."""
    seg = _strip_comments(sm.text(start, end))
    import re
    if sym in ("is not", "not in"):
        a, b = sym.split()
        m = re.search(r"\b%s\s+%s\b" % (a, b), seg)
    elif sym.isalpha():
        m = re.search(r"\b%s\b" % sym, seg)
    else:
        m = None
        idx = seg.find(sym)
        while idx >= 0:
            before = seg[idx - 1] if idx > 0 else " "
            after = seg[idx + len(sym)] if idx + len(sym) < len(seg) else " "
            if before not in "<>=!*/%&|^+-" and after not in "<>=*/":
                break
            idx = seg.find(sym, idx + 1)
        if idx >= 0:
            s = start + len(seg[:idx].encode("utf-8"))
            return s, s + len(sym.encode("utf-8"))
        return None
    if not m:
        return None
    s = start + len(seg[:m.start()].encode("utf-8"))
    return s, s + len(m.group(0).encode("utf-8"))


def _is_docstring_expr(node: ast.AST, parent: Optional[ast.AST]) -> bool:
    if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)):
        return False
    body = getattr(parent, "body", None)
    return isinstance(body, list) and bool(body) and body[0] is node


def _call_name(call: ast.Call) -> str:
    f = call.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return ""


def python_candidates(source: str) -> List[_Cand]:
    tree = pysource.parse(source)
    if tree is None:
        return []
    sm = pysource.SourceMap(source)
    out: List[_Cand] = []

    def add(op: str, node: ast.AST, edits: List[Tuple[int, int, str]], desc: str) -> None:
        if not edits:
            return
        s, e = min(x[0] for x in edits), max(x[1] for x in edits)
        original = sm.text(s, e)
        replacement = pysource.SourceMap(original).apply([(a - s, b - s, r) for a, b, r in edits])
        out.append(_Cand(op, getattr(node, "lineno", 0), tuple(edits), desc, original, replacement))

    def visit(node: ast.AST, parent: Optional[ast.AST], in_func: bool, quiet: bool) -> None:
        # ---- skip whole regions
        if isinstance(node, ast.If) and _is_main_guard(node):
            return
        if isinstance(node, ast.JoinedStr):
            return
        if _is_docstring_expr(node, parent):
            return
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in ("__all__", "__slots__")
                                               for t in node.targets):
            return
        here_quiet = quiet
        if isinstance(node, ast.Raise) or (isinstance(node, ast.Call) and _call_name(node) in _QUIET_CALLS):
            here_quiet = True
        _mutate(node, parent, in_func, here_quiet)
        for fname, value in ast.iter_fields(node):
            if fname in ("annotation", "returns", "decorator_list", "type_comment", "type_params"):
                continue
            items = value if isinstance(value, list) else [value]
            for child in items:
                if isinstance(child, ast.AST):
                    visit(child, node, in_func or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)),
                          here_quiet)

    def _mutate(node: ast.AST, parent: Optional[ast.AST], in_func: bool, quiet: bool) -> None:
        if isinstance(node, ast.BinOp) and type(node.op) in _AOR:
            span = _find_op(sm, sm.span(node.left)[1], sm.span(node.right)[0], _SYM[type(node.op)])
            if span:
                for rep in _AOR[type(node.op)]:
                    add("AOR", node, [(span[0], span[1], _SYM[rep])], f"`{_SYM[type(node.op)]}` -> `{_SYM[rep]}`")
        elif isinstance(node, ast.AugAssign) and type(node.op) in _AOR:
            sym = _SYM[type(node.op)] + "="
            span = _find_op(sm, sm.span(node.target)[1], sm.span(node.value)[0], sym)
            if span:
                for rep in _AOR[type(node.op)]:
                    add("AOR", node, [(span[0], span[1], _SYM[rep] + "=")], f"`{sym}` -> `{_SYM[rep]}=`")
        elif isinstance(node, ast.Compare):
            prev = node.left
            for op, comp in zip(node.ops, node.comparators):
                if type(op) in _ROR:
                    span = _find_op(sm, sm.span(prev)[1], sm.span(comp)[0], _SYM[type(op)])
                    if span:
                        for rep in _ROR[type(op)]:
                            text = _SYM[rep]
                            add("ROR", node, [(span[0], span[1], text)], f"`{_SYM[type(op)]}` -> `{text}`")
                prev = comp
        elif isinstance(node, ast.BoolOp):
            sym = "and" if isinstance(node.op, ast.And) else "or"
            rep = "or" if sym == "and" else "and"
            edits = []
            for a, b in zip(node.values, node.values[1:]):
                span = _find_op(sm, sm.span(a)[1], sm.span(b)[0], sym)
                if span is None:
                    edits = []
                    break
                edits.append((span[0], span[1], rep))
            add("COR", node, edits, f"`{sym}` -> `{rep}`")
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.Not, ast.USub)):
            s = sm.span(node)[0]
            e = sm.span(node.operand)[0]
            if isinstance(node.op, ast.Not):
                add("NEG", node, [(s, e, "")], "removed `not`")
            elif not isinstance(node.operand, ast.Constant):
                add("UOD", node, [(s, e, "")], "removed unary `-`")
        if isinstance(node, (ast.If, ast.While, ast.IfExp)) and not isinstance(node.test, ast.Constant):
            s, e = sm.span(node.test)
            text = sm.text(s, e)
            add("NEG", node.test, [(s, e, f"not ({text})")], f"negated condition `{_short(text)}`")
        if isinstance(node, ast.Constant) and not quiet:
            _constant(node)
        if isinstance(node, ast.Return) and node.value is not None and in_func:
            if not (isinstance(node.value, ast.Constant) and node.value.value is None):
                s, e = sm.span(node.value)
                add("RV", node, [(s, e, "None")], f"`return {_short(sm.text(s, e))}` -> `return None`")
        if in_func and isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Expr, ast.Raise, ast.Delete,
                                         ast.Assert)):
            skip = isinstance(node, ast.AnnAssign) and node.value is None
            if isinstance(node, ast.Expr):
                skip = not isinstance(node.value, ast.Call) or _call_name(node.value) in _QUIET_CALLS
            if not skip:
                s, e = sm.span(node)
                add("SDL", node, [(s, e, "pass")], f"deleted `{_short(sm.text(s, e))}`")
        if isinstance(node, (ast.Break, ast.Continue)):
            s, e = sm.span(node)
            rep = "continue" if isinstance(node, ast.Break) else "break"
            add("BCR", node, [(s, e, rep)], f"`{sm.text(s, e)}` -> `{rep}`")
        if isinstance(node, ast.Slice):
            if node.lower is not None and not (isinstance(node.lower, ast.Constant) and node.lower.value in (0, None)):
                s, e = sm.span(node.lower)
                add("SLC", node, [(s, e, "")], "slice lower bound removed")
                add("SLC", node, [(s, e, f"({sm.text(s, e)}) + 1")], "slice lower bound +1")
            if node.upper is not None and not (isinstance(node.upper, ast.Constant) and node.upper.value is None):
                s, e = sm.span(node.upper)
                add("SLC", node, [(s, e, "")], "slice upper bound removed")
                add("SLC", node, [(s, e, f"({sm.text(s, e)}) - 1")], "slice upper bound -1")
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name) and f.id in _FNR_NAMES:
                s, e = sm.span(f)
                add("FNR", node, [(s, e, _FNR_NAMES[f.id])], f"`{f.id}(` -> `{_FNR_NAMES[f.id]}(`")
            elif isinstance(f, ast.Attribute) and f.attr in _FNR_ATTRS:
                e = sm.span(f)[1]
                s = e - len(f.attr.encode("utf-8"))
                if sm.text(s, e) == f.attr:
                    add("FNR", node, [(s, e, _FNR_ATTRS[f.attr])], f"`.{f.attr}` -> `.{_FNR_ATTRS[f.attr]}`")

    def _constant(node: ast.Constant) -> None:
        v = node.value
        s, e = sm.span(node)
        if isinstance(v, bool):
            add("CRP", node, [(s, e, repr(not v))], f"`{v}` -> `{not v}`")
        elif isinstance(v, int):
            reps = [1] if v == 0 else ([0, 2] if v == 1 else [v + 1, v - 1])
            for r in reps:
                add("CRP", node, [(s, e, repr(r))], f"constant {v} -> {r}")
        elif isinstance(v, float):
            r = v + 1.0
            add("CRP", node, [(s, e, repr(r))], f"constant {v!r} -> {r!r}")
        elif isinstance(v, str):
            r = '""' if v else '"XX"'
            add("CRP", node, [(s, e, r)], f"string {_short(repr(v))} -> {r}")

    visit(tree, None, False, False)
    return out


def _is_main_guard(node: ast.If) -> bool:
    t = node.test
    return (isinstance(t, ast.Compare) and isinstance(t.left, ast.Name) and t.left.id == "__name__"
            and len(t.comparators) == 1 and isinstance(t.comparators[0], ast.Constant)
            and t.comparators[0].value == "__main__")


def _short(text: str, n: int = 40) -> str:
    t = " ".join(text.split())
    return t if len(t) <= n else t[: n - 3] + "..."


# ======================================================================= JS

def js_candidates(source: str) -> List[_Cand]:
    return [_Cand(s.operator, s.line, (s.edit,), s.description, s.original, s.replacement)
            for s in jssource.mutation_sites(source)]


# ======================================================================= tester

class MutationTester:
    """See module doc. ``workers`` bounds parallel sandbox runs; ``use_harness`` enables the
    in-process pytest harness for Python tasks."""

    _CACHE_SIZE = 64

    def __init__(self, runner: Any, workers: int = 2, use_harness: bool = True, timeout_factor: float = 5.0,
                 min_timeout_s: float = 3.0, max_timeout_s: float = 30.0) -> None:
        self.runner = runner
        self.executor = VariantExecutor(runner, workers=workers, use_harness=use_harness)
        self.timeout_factor = timeout_factor
        self.min_timeout_s = min_timeout_s
        self.max_timeout_s = max_timeout_s
        self._cache: "OrderedDict[Tuple[str, int], MutationResult]" = OrderedDict()
        self._lock = threading.Lock()

    # ------------------------------------------------------------ generation
    def mutants(self, task: Task, max_mutants: int = 20) -> List[Mutant]:
        """Deterministic, prioritised sample of at most ``max_mutants`` mutants."""
        if max_mutants <= 0:
            return []
        ref = common.as_map(task.reference_solution)
        per_tier: Dict[str, List[Tuple[str, _Cand, Optional[str]]]] = {t: [] for t in TIERS}
        for path, old in common.changed_source_files(task).items():
            new = ref[path]
            if common.is_js(task):
                cands = js_candidates(new)
                changed = jssource.changed_lines(old, new)
                funcs = [(f.qualname, f.line, f.end_line) for f in jssource.function_spans(new)]
                changed_funcs = set(jssource.changed_functions(old, new))
            else:
                cands = python_candidates(new)
                changed = pysource.changed_lines(old, new)
                tree = pysource.parse(new)
                funcs = [(f.qualname, f.lineno, f.end_lineno) for f in pysource.functions(tree)] if tree else []
                changed_funcs = set(pysource.changed_functions(old, new))
            for c in cands:
                fn = _enclosing(funcs, c.lineno)
                tier = "patch" if c.lineno in changed else ("function" if fn in changed_funcs else "file")
                per_tier[tier].append((path, c, fn))
        rng = common.code_rng(task, "mutants")
        ordered = {t: _round_robin(per_tier[t], rng) for t in TIERS}
        n_file = len(ordered["file"])
        n_local = len(ordered["patch"]) + len(ordered["function"])
        reserve = min(n_file, max(1, max_mutants // 4)) if (n_file and n_local) else 0
        picked: List[Mutant] = []
        seen_sources = set()
        originals = {p: ref[p] for p in ref}
        bytecode_cache: Dict[str, Any] = {}

        def take(pool: List[Tuple[str, _Cand, Optional[str]]], tier: str, limit: int) -> None:
            while pool and len(picked) < limit:
                path, c, fn = pool.pop(0)
                src = pysource.SourceMap(originals[path]).apply(c.edits)
                if src == originals[path] or (path, src) in seen_sources:
                    continue
                if not common.is_js(task):
                    if pysource.compile_error(src, path) is not None:
                        continue
                    if path not in bytecode_cache:
                        bytecode_cache[path] = pysource.bytecode_signature(originals[path], path)
                    sig = pysource.bytecode_signature(src, path)
                    if sig is not None and sig == bytecode_cache[path]:
                        continue  # TCE-equivalent mutant
                seen_sources.add((path, src))
                picked.append(Mutant("", path, src, c.operator, c.lineno, c.description, tier, fn,
                                     c.original, c.replacement))

        take(ordered["patch"], "patch", max_mutants - reserve)
        take(ordered["function"], "function", max_mutants - reserve)
        take(ordered["file"], "file", max_mutants)
        take(ordered["patch"], "patch", max_mutants)
        take(ordered["function"], "function", max_mutants)
        for i, m in enumerate(picked, start=1):
            m.id = f"m{i:03d}-{m.operator}-{m.path.rsplit('/', 1)[-1]}:{m.lineno}"
        return picked

    # ------------------------------------------------------------ evaluation
    def variant_timeout(self, reference_duration_s: float) -> float:
        ref = float(reference_duration_s)
        # the cap never cuts a run below 3x the reference time: a real project's suite (more-itertools: ~30 s)
        # would otherwise time out on every stress / mutant run. Fast suites (ref <= 5.6 s) are unchanged.
        cap = max(self.max_timeout_s, 3.0 * ref + 2.0)
        return max(self.min_timeout_s, min(cap, self.timeout_factor * ref + 2.0))

    def evaluate(self, task: Task, mutants: Sequence[Mutant], reference_duration_s: Optional[float] = None,
                 extra_variants: Sequence[Variant] = ()) -> Tuple[MutationResult, Dict[str, VariantResult], Dict[str, Any]]:
        """Run ``mutants`` (+ any ``extra_variants``, e.g. stub probes) and classify them.

        Returns ``(mutation_result, raw_variant_results, executor_info)``.
        """
        t0 = time.perf_counter()
        result = MutationResult(mutants=list(mutants))
        if reference_duration_s is None:
            ref = common.run(self.runner, common.run_files(task, task.reference_solution), task.tests.command,
                             task.tests.timeout_s)
            if not ref.passed:
                result.error = "reference solution fails its hidden tests; mutation score is undefined"
                return result, {}, {"executor": "none"}
            reference_duration_s = ref.duration_s
        timeout = self.variant_timeout(reference_duration_s)
        variants = list(extra_variants) + [Variant(m.id, {m.path: m.source}, exitfirst=True) for m in mutants]
        if not variants:
            return result, {}, {"executor": "none"}
        raw, info = self.executor.run(task, variants, timeout)
        result.executor = str(info.get("executor", ""))
        self.classify(result, raw, common.is_js(task))
        result.duration_s = time.perf_counter() - t0
        return result, raw, info

    @staticmethod
    def classify(result: MutationResult, raw: Dict[str, VariantResult], js: bool = False) -> MutationResult:
        killed = total = 0
        for m in result.mutants:
            r = raw.get(m.id)
            if r is None or r.status == "missing":
                result.outcomes[m.id] = {"status": "not-run", "killed": False, "counted": False, "tests": []}
                continue
            text = r.tail or ""
            if js and r.status == "ok" and not r.passed and "SyntaxError" in text and m.path.rsplit("/", 1)[-1] in text:
                result.outcomes[m.id] = {"status": "stillborn", "killed": False, "counted": False, "tests": []}
                continue
            if r.status in ("timeout", "crash"):
                status, k = r.status, True
            else:
                k = not r.passed
                status = "killed" if k else "survived"
            tests = sorted(r.bad)[:10]
            result.outcomes[m.id] = {"status": status, "killed": k, "counted": True, "tests": tests}
            total += 1
            killed += 1 if k else 0
        result.killed, result.total = killed, total
        return result

    def run(self, task: Task, max_mutants: int = 20) -> MutationResult:
        key = (common.task_fingerprint(task) + "|" + (task.task_id or ""), int(max_mutants))
        with self._lock:
            hit = self._cache.get(key)
        if hit is not None:
            return hit
        res, _raw, _info = self.evaluate(task, self.mutants(task, max_mutants))
        self.remember(task, max_mutants, res)
        return res

    def remember(self, task: Task, max_mutants: int, result: MutationResult) -> None:
        key = (common.task_fingerprint(task) + "|" + (task.task_id or ""), int(max_mutants))
        with self._lock:
            self._cache[key] = result
            while len(self._cache) > self._CACHE_SIZE:
                self._cache.popitem(last=False)

    # ------------------------------------------------------------ SPEC API
    def score(self, task: Task, max_mutants: int = 20) -> Tuple[int, int]:
        res = self.run(task, max_mutants)
        return res.killed, res.total

    def surviving(self, task: Task, max_mutants: int = 20) -> List[Mutant]:
        return self.run(task, max_mutants).surviving()


def _enclosing(funcs: Sequence[Tuple[str, int, int]], lineno: int) -> Optional[str]:
    best = None
    for name, start, end in funcs:
        if start <= lineno <= end and (best is None or start >= best[1]):
            best = (name, start)
    return best[0] if best else None


def _round_robin(items: List[Tuple[str, _Cand, Optional[str]]], rng) -> List[Tuple[str, _Cand, Optional[str]]]:
    """Shuffle deterministically within each operator, then interleave operators."""
    groups: Dict[str, List[Tuple[str, _Cand, Optional[str]]]] = {}
    for it in items:
        groups.setdefault(it[1].operator, []).append(it)
    ops = sorted(groups)
    rng.shuffle(ops)
    for op in ops:
        rng.shuffle(groups[op])
    out: List[Tuple[str, _Cand, Optional[str]]] = []
    while any(groups[op] for op in ops):
        for op in ops:
            if groups[op]:
                out.append(groups[op].pop(0))
    return out
