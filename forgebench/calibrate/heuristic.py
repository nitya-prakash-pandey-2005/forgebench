"""HeuristicSolver: an offline, pattern-based program-repair baseline.

It sees exactly what a model sees (task title, prompt, acceptance criteria and the
workspace) and never reads the hidden tests or the reference solution.

1. **Localise.** Rank workspace source files by how strongly the task text points at
   them (``prompting.rank_files``).
2. **Generate.** Undo-one-edit repair candidates per file from
   ``forgebench.generators.bug_ops.inverse_candidates`` (owner F2) plus the marked
   fallback generator in ``_inverse.py`` (always used for JavaScript).
3. **Rank** with visible cues only: the enclosing function / identifiers / numbers
   named in the task, bug-family keywords ("inclusive", "sum", "case", "empty" ...),
   the direction of a boundary change (towards inclusive vs exclusive), and whether
   the repaired line literally matches an expression written in the task text or in a
   docstring (the spec).
4. **Self-check** (Python): run the top candidates in the sandbox against the
   reproducible examples the task itself shows (doctests, ``assert`` lines,
   "``f(x)`` should return ``y``", "Expected: ..." blocks, docstring doctests). Only
   used when the examples are discriminative (the untouched workspace fails one).
   This mirrors reproduction-test based patch selection in Agentless (Xia et al.
   2024, arXiv:2407.01489).

Feature / refactor tasks get no patch: the heuristic is a repair baseline, so its
pass rate separates "pattern-repairable" from "needs reasoning" tasks.
"""
from __future__ import annotations

import ast
import json
import posixpath
import re
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from forgebench.models import FileBlob, Task

from . import _compat
from ._inverse import inverse_candidates as fallback_inverse_candidates
from .base import NO_PATCH, BaseSolver, SolveOutcome
from .parsing import defined_names
from .prompting import prompt_identifiers, rank_files

# ------------------------------------------------------------------ candidate sources


def bug_ops_inverse():
    """``bug_ops.inverse_candidates`` if F2's module is importable, else ``None``."""
    try:
        from forgebench.generators.bug_ops import inverse_candidates  # type: ignore[attr-defined]
        return inverse_candidates
    except Exception:  # noqa: BLE001 - missing or mid-edit sibling module
        return None


@dataclass
class RepairCandidate:
    path: str
    description: str
    source: str
    origin: str                 # "bug_ops" | "fallback"
    lineno: int = 0
    old_line: str = ""
    new_line: str = ""
    old_tok: str = ""
    new_tok: str = ""
    function: Optional[str] = None
    tag: str = "other"
    score: float = 0.0
    reasons: Tuple[str, ...] = ()
    order: int = 0


def _first_diff(a: str, b: str) -> Tuple[int, str, str]:
    al, bl = a.split("\n"), b.split("\n")
    i = 0
    while i < min(len(al), len(bl)) and al[i] == bl[i]:
        i += 1
    ja, jb = len(al), len(bl)
    while ja > i and jb > i and al[ja - 1] == bl[jb - 1]:
        ja -= 1
        jb -= 1
    return i + 1, "\n".join(al[i:ja]), "\n".join(bl[i:jb])


_TOK = re.compile(r"[A-Za-z_$][\w$]*|\d+(?:\.\d+)?|===|!==|==|!=|<=|>=|//=?|\*\*=?|&&|\|\||\+\+|--|->|=>|"
                  r"[-+*/%]=?|\S")


def _join_tokens(seg: Sequence[str]) -> str:
    if len(seg) == 2 and seg[0] in ("-", "+") and re.fullmatch(r"\d+(?:\.\d+)?", seg[1]):
        return seg[0] + seg[1] if seg[0] == "-" else f"{seg[0]} {seg[1]}"
    return " ".join(seg)


def _token_diff(old: str, new: str) -> Tuple[str, str, List[str], int, int]:
    """Token-level change between two lines: (old_tok, new_tok, old_tokens, start, end)."""
    a = [m.group(0) for m in _TOK.finditer(old)]
    b = [m.group(0) for m in _TOK.finditer(new)]
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    j = 0
    while j < min(len(a), len(b)) - i and a[len(a) - 1 - j] == b[len(b) - 1 - j]:
        j += 1
    return _join_tokens(a[i:len(a) - j]), _join_tokens(b[i:len(b) - j]), a, i, len(a) - j


def _py_functions(source: str) -> List[Tuple[int, int, str, str]]:
    """(start, end, name, docstring) for every function, innermost resolution by span."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    out = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append((node.lineno, node.end_lineno or node.lineno, node.name, ast.get_docstring(node) or ""))
    return out


def _js_functions(source: str) -> List[Tuple[int, int, str, str]]:
    out = []
    lines = source.split("\n")
    pat = re.compile(r"(?:function\s+([A-Za-z_$][\w$]*)|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?"
                     r"(?:function|\())")
    starts = []
    for i, line in enumerate(lines, start=1):
        m = pat.search(line)
        if m:
            starts.append((i, m.group(1) or m.group(2)))
    for k, (ln, name) in enumerate(starts):
        end = starts[k + 1][0] - 1 if k + 1 < len(starts) else len(lines)
        out.append((ln, end, name, ""))
    return out


def _enclosing(funcs: Sequence[Tuple[int, int, str, str]], lineno: int) -> Optional[str]:
    best = None
    for start, end, name, _doc in funcs:
        if start <= lineno <= end and (best is None or start >= best[0]):
            best = (start, name)
    return best[1] if best else None


_CMP = {"<", "<=", ">", ">="}
_EQ = {"==", "!=", "===", "!=="}
_ARITH = {"+", "-", "*", "/", "//", "%", "+=", "-=", "*=", "/=", "//=", "++", "--"}
_LOGIC = {"and", "or", "&&", "||", "not", "!", "any", "all", "some", "every"}
_STRING = {"lower", "upper", "startswith", "endswith", "lstrip", "rstrip", "strip", "toLowerCase",
           "toUpperCase", "startsWith", "endsWith"}


def classify(old_tok: str, new_tok: str, line: str) -> str:
    pair = {old_tok, new_tok}
    if pair <= _CMP:
        same_dir = {old_tok.rstrip("="), new_tok.rstrip("=")}
        return "boundary" if len(same_dir) == 1 else "comparison"
    if pair & _EQ and pair <= (_EQ | {""}):
        return "comparison"
    if "not" in (old_tok + " " + new_tok).split() and ("is" in line.split() or " is " in line):
        return "null-check" if "None" in line or "null" in line else "comparison"
    if pair & {"in", "not in", "not"} and " in " in line:
        return "logic"
    if pair & _LOGIC or old_tok in ("not", "!") or new_tok in ("not", "!"):
        return "logic"
    if pair & {"True", "False", "true", "false"}:
        return "return" if line.strip().startswith("return") else "logic"
    if pair & {"min", "max"}:
        return "comparison"
    if pair & _STRING:
        return "string"
    if pair & {"break", "continue"}:
        return "loop"
    if re.fullmatch(r"-?\d+", old_tok or "x") and re.fullmatch(r"-?\d+", new_tok or "x"):
        if "[" in line or "range(" in line or "len(" in line or ".length" in line:
            return "indexing"
        if any(op in line for op in ("<", ">")):
            return "boundary"
        return "arithmetic"
    if pair & _ARITH or re.fullmatch(r"[-+]\s*1", old_tok or "") or re.fullmatch(r"[-+]\s*1", new_tok or ""):
        return "arithmetic"
    return "other"


CUES: Dict[str, Tuple[str, ...]] = {
    "boundary": ("inclusive", "exclusive", "boundary", "bound", "bounds", "edge case", "off-by-one", "off by one",
                 "equal to", "at least", "at most", "or equal", "including", "excluding", "endpoint", "limit",
                 "threshold", "<=", ">=", "minimum", "maximum", "too few", "one too", "under-count",
                 "over-count", "undercount", "overcount", "index 0", "at index", "never finds", "misses",
                 "first element", "last element", "empty range"),
    "comparison": ("compare", "comparison", "greater", "less than", "larger", "smaller", "equal", "same",
                   "different", "sort", "order", "descending", "ascending", "largest", "smallest", "wrong direction"),
    "arithmetic": ("sum", "total", "difference", "subtract", "add", "plus", "minus", "multiply", "product",
                   "divide", "average", "mean", "negative", "sign", "double", "half", "percent", "discount",
                   "price", "tax", "count", "increment", "decrement", "rounding", "remainder", "modulo"),
    "logic": ("both", "either", "neither", "all of", "any of", "condition", "boolean", "only if", "unless",
              "whenever", "and also", "or"),
    "return": ("returns true", "returns false", "return value", "always returns", "wrong value",
               "returns the opposite", "true", "false"),
    "null-check": ("none", "null", "missing", "optional", "undefined", "absent", "empty"),
    "string": ("case", "uppercase", "lowercase", "capital", "whitespace", "strip", "prefix", "suffix",
               "starts with", "ends with", "trim", "letters", "characters"),
    "indexing": ("index", "first", "last", "position", "slice", "element at", "offset", "skips the first",
                 "skips the last", "zero", "0"),
    "loop": ("loop", "stops early", "iteration", "iterate", "skips", "every", "each", "until", "never finds"),
}
TAG_PRIOR = {"boundary": 1.2, "comparison": 1.0, "arithmetic": 0.9, "indexing": 0.8, "logic": 0.8,
             "return": 0.7, "null-check": 0.7, "string": 0.6, "loop": 0.5, "other": 0.3}
INCLUSIVE_CUES = ("inclusive", "at most", "at least", "or equal", "including", "equal to", "<=", ">=",
                  "includes", "under-count", "undercount", "never finds", "misses")
EXCLUSIVE_CUES = ("exclusive", "strictly", "excluding", "not including", "over-count", "overcount")


def _norm_expr(line: str) -> str:
    s = line.strip()
    s = re.sub(r"^(if|elif|while|return|assert|else if)\b", "", s).strip()
    s = s.rstrip(":;{").strip()
    s = re.sub(r"^\((.*)\)$", r"\1", s)
    return re.sub(r"\s+", "", s)


def score_candidates(task: Task, cands: List[RepairCandidate], spec_text: str, file_rank: Dict[str, int]) -> None:
    text = f"{task.title}\n{task.prompt}\n" + "\n".join(str(r) for r in task.metadata.get("requirements") or [])
    low = text.lower()
    idents = set(prompt_identifiers(text))
    numbers = set(re.findall(r"(?<![\w.])-?\d+(?![\w.])", text))
    spec_norm = re.sub(r"\s+", "", spec_text)
    inclusive = any(c in low for c in INCLUSIVE_CUES)
    exclusive = any(c in low for c in EXCLUSIVE_CUES)
    for c in cands:
        score, why = TAG_PRIOR.get(c.tag, 0.3), [f"prior:{c.tag}"]
        hits = sum(1 for cue in CUES.get(c.tag, ()) if re.search(r"(?<![a-z])" + re.escape(cue) + r"(?![a-z])", low))
        if hits:
            score += min(hits, 3) * 1.0
            why.append(f"cues:{hits}")
        if c.function and c.function in idents:
            score += 5
            why.append("function named")
        rank = file_rank.get(c.path)
        if rank is not None and rank < 2:
            score += 3 if rank == 0 else 1.5
        if c.tag == "boundary" and c.old_tok in _CMP and c.new_tok in _CMP:
            towards_inclusive = c.new_tok.endswith("=") and not c.old_tok.endswith("=")
            if inclusive and towards_inclusive:
                score += 3
                why.append("towards inclusive")
            elif exclusive and not towards_inclusive:
                score += 3
                why.append("towards exclusive")
        _o, _n, toks, start, end = _token_diff(c.old_line, c.new_line)
        window = toks[max(0, start - 2):start] + toks[start:end] + toks[end:end + 2]
        near = {t for t in window if re.fullmatch(r"[A-Za-z_]\w*", t)} & idents
        if near:
            score += min(4, 2 * len(near))
            why.append("near " + ",".join(sorted(near)[:3]))
        near_nums = {t for t in window if re.fullmatch(r"\d+", t)} & {n.lstrip("-") for n in numbers}
        if near_nums:
            score += 2
            why.append("number named")
        new_expr, old_expr = _norm_expr(c.new_line), _norm_expr(c.old_line)
        if len(new_expr) >= 5 and new_expr in spec_norm and old_expr not in spec_norm:
            score += 6
            why.append("matches spec text")
        elif len(old_expr) >= 5 and old_expr in spec_norm and new_expr not in spec_norm:
            score += 2
            why.append("line quoted in task")
        c.score = round(score, 4)
        c.reasons = tuple(why)


# ------------------------------------------------------------------ visible examples

@dataclass
class Example:
    expr: str
    expected: Optional[str]
    kind: str                 # eq | raises | truthy
    setup: str = ""
    origin: str = ""


def _is_expr_with_call(src: str) -> bool:
    try:
        tree = ast.parse(src.strip(), mode="eval")
    except (SyntaxError, ValueError):
        return False
    return any(isinstance(n, ast.Call) for n in ast.walk(tree))


def _valid_literalish(src: str) -> bool:
    try:
        ast.parse(src.strip(), mode="eval")
        return True
    except (SyntaxError, ValueError):
        return False


def _doctest_examples(text: str, origin: str) -> List[Example]:
    out: List[Example] = []
    lines = text.split("\n")
    setup: List[str] = []
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        if not s.startswith(">>>"):
            if not s:
                setup = []          # a blank line ends a doctest session
            i += 1
            continue
        src = [s[3:].lstrip()]
        i += 1
        while i < len(lines) and lines[i].strip().startswith("..."):
            src.append(lines[i].strip()[3:].lstrip())
            i += 1
        expected: List[str] = []
        while i < len(lines) and lines[i].strip() and not lines[i].strip().startswith(">>>") \
                and not lines[i].strip().startswith("```"):
            expected.append(lines[i].strip())
            i += 1
        code = "\n".join(src)
        if not _is_expr_with_call(code):
            if _valid_statement(code):
                setup.append(code)
            continue
        if expected and expected[0].startswith("Traceback"):
            exc = re.match(r"([A-Za-z_][\w.]*)", expected[-1])
            if exc:
                out.append(Example(code, exc.group(1).split(".")[-1], "raises", "\n".join(setup), origin))
            continue
        if expected and _valid_literalish(" ".join(expected)):
            out.append(Example(code, " ".join(expected), "eq", "\n".join(setup), origin))
    return out


def _valid_statement(src: str) -> bool:
    try:
        ast.parse(src)
        return True
    except (SyntaxError, ValueError):
        return False


_SHOULD = re.compile(
    r"`(?P<call>[A-Za-z_][\w.]*\([^`\n]*\))`(?P<mid>[^`\n]{0,120}?)"
    r"\b(?:should|must|is expected to|ought to|expected to)\s+(?:return|be|give|equal|produce|evaluate to|yield)"
    r"\s+`(?P<exp>[^`\n]+)`", re.I)
_RAISES = re.compile(
    r"`(?P<call>[A-Za-z_][\w.]*\([^`\n]*\))`[^`\n]{0,120}?\b(?:should|must)\s+raise\s+`?(?P<exc>[A-Za-z_]\w*)`?", re.I)
_EXPECTED_AFTER = re.compile(
    r"`(?P<call>[A-Za-z_][\w.]*\([^`\n]*\))`[^`\n]{0,160}?\bexpected(?:\s+(?:result|output|value))?\s*"
    r"(?:is|was|:|=|to be|of)?\s*`(?P<exp>[^`\n]+)`", re.I)
_ARROW = re.compile(r"`(?P<call>[A-Za-z_][\w.]*\([^`\n]*\))\s*(?:==|->|=>|→)\s*(?P<exp>[^`\n]+)`")
_COMMENT_EXP = re.compile(r"^(?P<code>[^#\n]+?)\s*#\s*(?:expected|expect|should be|should return|want(?:ed)?|->|=>|==)"
                          r"\s*:?\s*(?P<exp>.+?)\s*$", re.I)
_EXPECTED_LINE = re.compile(r"^\s*(?:[-*]\s*)?\**expected(?:\s+(?:result|output|value|behaviou?r))?\**\s*[:=]\s*`?"
                            r"(?P<exp>[^`\n]+?)`?\s*$", re.I | re.M)


def extract_examples(text: str, origin: str = "prompt", max_examples: int = 12) -> List[Example]:
    """Reproducible input/output examples written in ``text`` (Python syntax)."""
    out: List[Example] = []
    out.extend(_doctest_examples(text, origin + "-doctest"))
    blocks = re.findall(r"```[^\n]*\n(.*?)```", text, re.S)
    last_call: Optional[str] = None
    for blk in blocks:
        for line in blk.split("\n"):
            s = line.strip()
            m = re.match(r"assert\s+(.+?)(?:\s*,\s*['\"f].*)?$", s)
            if m:
                expr = m.group(1)
                try:
                    node = ast.parse(expr, mode="eval").body
                except (SyntaxError, ValueError):
                    continue
                if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], ast.Eq):
                    left, right = ast.unparse(node.left), ast.unparse(node.comparators[0])
                    if _is_expr_with_call(left):
                        out.append(Example(left, right, "eq", "", origin + "-assert"))
                    elif _is_expr_with_call(right):
                        out.append(Example(right, left, "eq", "", origin + "-assert"))
                elif _is_expr_with_call(expr):
                    out.append(Example(expr, None, "truthy", "", origin + "-assert"))
                continue
            m = _COMMENT_EXP.match(s)
            if m:
                code = re.sub(r"^print\((.*)\)$", r"\1", m.group("code").strip())
                if _is_expr_with_call(code) and _valid_literalish(m.group("exp")):
                    out.append(Example(code, m.group("exp").strip(), "eq", "", origin + "-comment"))
                    continue
            code = re.sub(r"^print\((.*)\)$", r"\1", s)
            if code and _is_expr_with_call(code):
                last_call = code
    for m in _SHOULD.finditer(text):
        if _is_expr_with_call(m.group("call")) and _valid_literalish(m.group("exp")):
            out.append(Example(m.group("call"), m.group("exp").strip(), "eq", "", origin + "-prose"))
    for m in _RAISES.finditer(text):
        if _is_expr_with_call(m.group("call")):
            out.append(Example(m.group("call"), m.group("exc"), "raises", "", origin + "-prose"))
    for m in _EXPECTED_AFTER.finditer(text):
        if _is_expr_with_call(m.group("call")) and _valid_literalish(m.group("exp")):
            out.append(Example(m.group("call"), m.group("exp").strip(), "eq", "", origin + "-prose"))
    for m in _ARROW.finditer(text):
        if _is_expr_with_call(m.group("call")) and _valid_literalish(m.group("exp")):
            out.append(Example(m.group("call"), m.group("exp").strip(), "eq", "", origin + "-prose"))
    if last_call:
        for m in _EXPECTED_LINE.finditer(text):
            exp = m.group("exp").strip().rstrip(".")
            if _valid_literalish(exp):
                out.append(Example(last_call, exp, "eq", "", origin + "-expected-line"))
    seen: Set[Tuple[str, str, str, str]] = set()
    uniq: List[Example] = []
    for ex in out:
        key = (ex.setup, ex.expr, ex.expected or "", ex.kind)
        if key not in seen:
            seen.add(key)
            uniq.append(ex)
    return uniq[:max_examples]


# ------------------------------------------------------------------ sandboxed self-check

_CHILD = r'''
import ast, importlib, json, math, os, sys
cand, ex_path = sys.argv[1], sys.argv[2]
sys.path.insert(0, os.path.abspath(cand))
os.chdir(cand)
with open(ex_path, encoding="utf-8") as fh:
    data = json.load(fh)
def same(a, b):
    if isinstance(a, float) or isinstance(b, float):
        try:
            return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-9)
        except (TypeError, ValueError):
            return False
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return type(a) == type(b) and len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b
out = []
for ex in data["examples"]:
    ns = {}
    try:
        for mod in ex["modules"]:
            m = importlib.import_module(mod)
            ns.update({k: getattr(m, k) for k in dir(m) if not k.startswith("__")})
        if ex["setup"]:
            exec(ex["setup"], ns)
        if ex["kind"] == "raises":
            try:
                eval(ex["expr"], ns)
                out.append(False)
            except Exception as e:
                out.append(ex["expected"] in [c.__name__ for c in type(e).__mro__])
            continue
        val = eval(ex["expr"], ns)
        if ex["kind"] == "truthy":
            out.append(bool(val))
            continue
        try:
            exp = ast.literal_eval(ex["expected"])
        except Exception:
            exp = eval(ex["expected"], ns)
        out.append(bool(same(val, exp)))
    except BaseException:
        out.append(False)
print(json.dumps(out))
'''

_DRIVER = r'''
import json, os, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "_fb_examples.json"), encoding="utf-8") as fh:
    meta = json.load(fh)
child = open(os.path.join(here, "_fb_child.py"), encoding="utf-8").read()
res = {}
for cid in meta["candidates"]:
    try:
        p = subprocess.run([sys.executable, "-c", child, os.path.join(here, cid), os.path.join(here, "_fb_examples.json")],
                           capture_output=True, text=True, timeout=meta["per_candidate_timeout"])
        line = (p.stdout or "").strip().splitlines()[-1:] or ["null"]
        res[cid] = json.loads(line[0])
    except Exception:
        res[cid] = None
print("FBSELFCHECK " + json.dumps(res))
'''


def _module_of(path: str) -> Optional[str]:
    if not path.endswith(".py"):
        return None
    mod = path[:-3].replace("/", ".")
    if mod.endswith(".__init__"):
        mod = mod[: -len(".__init__")]
    return mod or None


def _names_in(src: str) -> Set[str]:
    try:
        tree = ast.parse(src)
    except (SyntaxError, ValueError):
        return set(re.findall(r"[A-Za-z_]\w*", src))
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | \
        {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}


# ------------------------------------------------------------------ the solver

class HeuristicSolver(BaseSolver):
    """Offline pattern-based repair baseline (see module docstring)."""

    name = "heuristic"
    control = False
    stochastic = False

    def __init__(self, runner: Any = None, self_check: bool = True, max_files: int = 4, max_candidates: int = 800,
                 max_checked: int = 16, per_candidate_timeout_s: float = 6.0, use_bug_ops: bool = True,
                 name: str = "heuristic", **_ignored: Any) -> None:
        self._runner = runner
        self.self_check = self_check
        self.max_files = max_files
        self.max_candidates = max_candidates
        self.max_checked = max_checked
        self.per_candidate_timeout_s = per_candidate_timeout_s
        self.use_bug_ops = use_bug_ops
        self.name = name

    @property
    def runner(self) -> Any:
        if self._runner is None:
            self._runner = _compat.default_runner()
        return self._runner

    # -- candidates ---------------------------------------------------------
    def candidates(self, task: Task) -> Tuple[List[RepairCandidate], Dict[str, Any]]:
        lang = getattr(task.language, "value", task.language)
        ranked = [p for _s, p, _r in rank_files(task)]
        contents = {b.path.replace("\\", "/"): (b.path, b.content) for b in task.workspace}
        exts = (".py",) if lang == "python" else (".js", ".mjs", ".cjs")
        files = [p for p in ranked if p.endswith(exts) and not _compat.is_test_path(p)][: self.max_files]
        ops = bug_ops_inverse() if (self.use_bug_ops and lang == "python") else None
        info = {"files": files, "generator": "bug_ops+fallback" if ops else "fallback"}
        out: List[RepairCandidate] = []
        for path in files:
            orig_path, src = contents[path]
            funcs = _py_functions(src) if lang == "python" else _js_functions(src)
            pool: List[Tuple[str, str, str]] = []
            if ops is not None:
                try:
                    pool.extend((d, s, "bug_ops") for d, s in ops(src))
                except Exception as exc:  # noqa: BLE001 - never let a sibling bug kill the baseline
                    info.setdefault("errors", []).append(f"bug_ops.inverse_candidates: {type(exc).__name__}: {exc}")
            pool.extend((d, s, "fallback") for d, s in fallback_inverse_candidates(src, lang))
            seen = set()
            for desc, new_src, origin in pool:
                if new_src in seen or new_src == src:
                    continue
                seen.add(new_src)
                lineno, old_line, new_line = _first_diff(src, new_src)
                old_tok, new_tok, _toks, _a, _b = _token_diff(old_line, new_line)
                out.append(RepairCandidate(
                    path=orig_path, description=desc, source=new_src, origin=origin, lineno=lineno,
                    old_line=old_line, new_line=new_line, old_tok=old_tok, new_tok=new_tok,
                    function=_enclosing(funcs, lineno), tag=classify(old_tok, new_tok, old_line), order=len(out)))
                if len(out) >= self.max_candidates:
                    break
        return out, info

    def _spec_text(self, task: Task, paths: Sequence[str]) -> str:
        parts = [task.title, task.prompt] + [str(r) for r in task.metadata.get("requirements") or []]
        for b in task.workspace:
            if b.path.replace("\\", "/") in paths and b.path.endswith(".py"):
                parts.extend(doc for _s, _e, _n, doc in _py_functions(b.content) if doc)
                try:
                    mod_doc = ast.get_docstring(ast.parse(b.content))
                except (SyntaxError, ValueError):
                    mod_doc = None
                if mod_doc:
                    parts.append(mod_doc)
        return "\n".join(parts)

    # -- self-check -----------------------------------------------------------
    def _examples(self, task: Task, spec_paths: Sequence[str]) -> List[Example]:
        exs = extract_examples(f"{task.title}\n\n{task.prompt}", "prompt")
        for b in task.workspace:
            if b.path.replace("\\", "/") in spec_paths and b.path.endswith(".py"):
                for _s, _e, _n, doc in _py_functions(b.content):
                    exs.extend(e for e in _doctest_examples(doc, "docstring-doctest"))
        seen, out = set(), []
        for e in exs:
            k = (e.setup, e.expr, e.expected, e.kind)
            if k not in seen:
                seen.add(k)
                out.append(e)
        return out[:16]

    def _run_self_check(self, task: Task, examples: List[Example],
                        chosen: List[RepairCandidate]) -> Optional[Dict[str, Optional[List[bool]]]]:
        sources = [b for b in task.workspace if b.path.endswith(".py") and not _compat.is_test_path(b.path)]
        defs: Dict[str, Set[str]] = {}
        for b in sources:
            mod = _module_of(b.path.replace("\\", "/"))
            if mod:
                defs[mod] = set(defined_names(b.content, "python"))
        payload = []
        for ex in examples:
            used = _names_in(ex.expr + "\n" + ex.setup)
            mods = sorted(m for m, names in defs.items() if names & used)
            if not mods and not ex.setup:
                continue
            payload.append({**asdict(ex), "modules": mods})
        if not payload:
            return None
        files: List[FileBlob] = []
        cids = ["orig"] + [f"c{i}" for i in range(len(chosen))]
        for cid, cand in zip(cids, [None] + list(chosen)):
            for b in sources:
                content = cand.source if (cand is not None and b.path == cand.path) else b.content
                files.append(FileBlob(posixpath.join(cid, b.path.replace("\\", "/")), content))
        meta = {"candidates": cids, "per_candidate_timeout": self.per_candidate_timeout_s, "examples": payload}
        files += [FileBlob("_fb_examples.json", json.dumps(meta)), FileBlob("_fb_child.py", _CHILD),
                  FileBlob("_fb_selfcheck.py", _DRIVER)]
        timeout = int(10 + (self.per_candidate_timeout_s + 1) * len(cids))
        try:
            rr = self.runner.run(files, ["python", "_fb_selfcheck.py"], timeout)
        except Exception:  # noqa: BLE001
            return None
        for line in reversed((rr.stdout or "").splitlines()):
            if line.startswith("FBSELFCHECK "):
                try:
                    return json.loads(line[len("FBSELFCHECK "):])
                except ValueError:
                    return None
        return None

    # -- main ------------------------------------------------------------------
    def attempt(self, task: Task, sample_idx: int = 0) -> SolveOutcome:
        kind = getattr(task.kind, "value", task.kind)
        if kind != "bug_fix":
            return SolveOutcome([], error=f"heuristic solver only repairs bug_fix tasks (got {kind})",
                                error_kind=NO_PATCH, meta={"reason": "unsupported kind"})
        cands, info = self.candidates(task)
        if not cands:
            return SolveOutcome([], error="no repair candidates", error_kind=NO_PATCH, meta=info)
        file_rank = {}
        for i, p in enumerate(info["files"]):
            file_rank[contents_path(task, p)] = i
        spec = self._spec_text(task, info["files"])
        score_candidates(task, cands, spec, file_rank)
        cands.sort(key=lambda c: (-c.score, c.order))
        meta: Dict[str, Any] = dict(info, n_candidates=len(cands), self_check="off")
        best = cands[0]
        lang = getattr(task.language, "value", task.language)
        if self.self_check and lang == "python":
            examples = self._examples(task, info["files"])
            meta["examples"] = len(examples)
            if examples:
                top = cands[: self.max_checked]
                results = self._run_self_check(task, examples, top)
                if results is None:
                    meta["self_check"] = "unavailable"
                else:
                    orig = results.get("orig")
                    discriminative = isinstance(orig, list) and not all(orig)
                    meta["self_check"] = "discriminative" if discriminative else "not-discriminative"
                    if discriminative:
                        def passes(i: int) -> int:
                            r = results.get(f"c{i}")
                            return sum(1 for x in r if x) if isinstance(r, list) else -1
                        full = [i for i, _c in enumerate(top) if passes(i) == len(orig)]
                        if full:
                            best = top[full[0]]
                            meta["self_check"] = "pass"
                        else:
                            i_best = max(range(len(top)), key=lambda i: (passes(i), -i))
                            if passes(i_best) > sum(1 for x in orig if x):
                                best = top[i_best]
                                meta["self_check"] = "partial"
                        meta["checked"] = len(top)
            else:
                meta["self_check"] = "no-examples"
        meta.update(chosen=best.description, chosen_tag=best.tag, chosen_score=best.score,
                    chosen_reasons=list(best.reasons), chosen_origin=best.origin, chosen_path=best.path,
                    runner_up=[f"{c.description} ({c.score})" for c in cands[1:4]])
        return SolveOutcome([FileBlob(best.path, best.source)], meta=meta)


def contents_path(task: Task, normalised: str) -> str:
    for b in task.workspace:
        if b.path.replace("\\", "/") == normalised:
            return b.path
    return normalised
