"""Realistic bug-operator library (shared API, owner F2).

Used by the synthetic bug generator (F2), the repo bug generator (F3), the bug-swap
variators (F5) and the heuristic solver (F6). Public API (SPEC section 6)::

    Injection                       frozen dataclass describing one injected bug
    OPERATORS: Dict[str, str]       operator name -> bug family tag
    candidate_injections(source, *, function=None, operators=None) -> List[Injection]
    inject_bug(source, rng, *, function=None, operators=None, exclude_tags=()) -> Optional[Injection]
    inverse_candidates(source) -> List[Tuple[str, str]]   # (description, repaired_source)

Additive, keyword-only extensions: ``language="python" | "javascript"`` on all three
functions and ``function=`` on :func:`inverse_candidates`. ``OPERATOR_INFO`` gives the
tag, the empirical bug pattern and the supported languages of every operator.

How it works
------------
* **Python**: the module is parsed with :mod:`ast`; every operator finds sites in the
  tree and turns them into *text splices* at the exact node / token positions, so
  comments and formatting outside the changed span are preserved and the diff
  against the original is minimal (never a whole-file ``ast.unparse``). Every
  candidate is re-parsed and compiled and must differ structurally from the
  original (``ast.dump``), so no candidate is a syntactic no-op. Only code inside
  functions / methods is mutated (never docstrings, annotations, decorators,
  f-strings or asserts).
* **JavaScript**: a small JS tokenizer (strings, template literals, regex literals,
  comments) drives token-level operators; candidates keep brackets balanced and
  must change the token stream. Bundled JS seeds are syntax-checked with Node in
  the test-suite.

Empirical grounding (operator -> mined bug pattern) - see docs/status/F2.md:
* ManySStuBs4J (Karampatsis & Sutton, MSR 2020, arXiv:1905.13334): 16 "simple stupid
  bug" patterns mined from 63,923 single-statement Java bug fixes.
* TSSB-3M (Richter & Wehrheim, MSR 2022, arXiv:2201.12046): 3M single-statement
  *Python* bug fixes annotated with 20 SStuB patterns; most frequent: Change
  Identifier Used 16%, Change Binary Operand 12%, Same Function More Args 10%,
  Wrong Function Name 9%, Change Attribute Used 7%, Change Numeric Literal 6%,
  More Specific If 5%, Change Boolean Literal 3%, Less Specific If 2%, Change
  Binary Operator 2%, Change Unary Operator 1%, Same Function Swap Args <1%.
* Defects4J / BugsInPy bug classes (missing null/empty checks, missing exception,
  wrong loop bounds) and the classic sufficient mutation operators ROR / AOR / LCR
  (relational / arithmetic / logical-connector replacement).

Everything is deterministic: candidates are ordered by source position, then by
operator, then by generation order; randomness only enters through the caller's
``random.Random`` in :func:`inject_bug`.
"""
from __future__ import annotations

import ast
import bisect
import random
import re
from dataclasses import asdict, dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

__all__ = [
    "Injection",
    "OPERATORS",
    "OPERATOR_INFO",
    "TAGS",
    "candidate_injections",
    "inject_bug",
    "inverse_candidates",
    "normalise_language",
]

TAGS: Tuple[str, ...] = (
    "boundary", "comparison", "arithmetic", "logic", "return", "null-check", "state",
    "string", "indexing", "exception", "loop", "default-arg", "type",
)

# name -> (tag, empirical pattern, languages, summary). Order = tie-break order.
_OPS: Dict[str, Tuple[str, str, str, str]] = {
    # boundary / off-by-one
    "boundary_lt_to_le": ("boundary", "Change Binary Operator (relational, ROR)", "python,javascript",
                          "`<` becomes `<=` (exclusive bound made inclusive)"),
    "boundary_le_to_lt": ("boundary", "Change Binary Operator (relational, ROR)", "python,javascript",
                          "`<=` becomes `<` (inclusive bound made exclusive)"),
    "boundary_gt_to_ge": ("boundary", "Change Binary Operator (relational, ROR)", "python,javascript",
                          "`>` becomes `>=`"),
    "boundary_ge_to_gt": ("boundary", "Change Binary Operator (relational, ROR)", "python,javascript",
                          "`>=` becomes `>`"),
    "constant_off_by_one": ("boundary", "Change Numeric Literal", "python,javascript",
                            "threshold literal in a comparison is off by one"),
    "range_end_off_by_one": ("boundary", "Change Binary Operand (loop bound)", "python",
                             "`range()` end is off by one"),
    "slice_bound_off_by_one": ("boundary", "Change Binary Operand (slice bound)", "python,javascript",
                               "slice / substring bound is off by one"),
    # comparison / ordering
    "comparison_flip": ("comparison", "Change Binary Operator (relational direction)", "python,javascript",
                        "comparison direction flipped (`<` <-> `>`)"),
    "eq_ne_swap": ("comparison", "Change Binary Operator (equality)", "python,javascript",
                   "`==` <-> `!=` (`===` <-> `!==`)"),
    "min_max_swap": ("comparison", "Wrong Function Name", "python,javascript", "`min` <-> `max`"),
    "sorted_reverse_toggle": ("comparison", "Change Keyword Argument Used", "python,javascript",
                              "sort order reversed (`reverse=` toggled / comparator flipped)"),
    "sorted_key_dropped": ("comparison", "Same Function Less Args", "python,javascript",
                           "sort `key=` / comparator dropped"),
    # arithmetic
    "arith_add_sub_swap": ("arithmetic", "Change Binary Operator (AOR)", "python,javascript", "`+` <-> `-`"),
    "arith_mul_div_swap": ("arithmetic", "Change Binary Operator (AOR)", "python,javascript", "`*` <-> `/`"),
    "rounding_swap": ("arithmetic", "Wrong Function Name / Change Attribute Used", "python,javascript",
                      "wrong rounding function or mode (floor/ceil, round/int, ROUND_HALF_UP/EVEN)"),
    "abs_dropped": ("arithmetic", "Add Function Around Expression (missing abs)", "python", "`abs(x)` becomes `x`"),
    # type
    "floor_true_div_swap": ("type", "Change Binary Operator (integer vs true division)", "python,javascript",
                            "`//` <-> `/` (JS: `Math.floor(a / b)` <-> `a / b`)"),
    # logic
    "negate_condition": ("logic", "Change Unary Operator / More Specific If", "python,javascript",
                         "condition inverted (`not` added or dropped)"),
    "and_or_swap": ("logic", "Change Binary Operator (logical connector, LCR)", "python,javascript",
                    "`and` <-> `or` (`&&` <-> `||`)"),
    "drop_condition_clause": ("logic", "Less Specific If", "python", "one clause of a compound condition dropped"),
    "membership_negate": ("logic", "Change Binary Operator (membership)", "python", "`in` <-> `not in`"),
    "bool_literal_flip": ("logic", "Change Boolean Literal", "python,javascript", "`True` <-> `False`"),
    "wrong_variable": ("logic", "Change Identifier Used", "python,javascript",
                       "a variable is replaced by a sibling variable of the same role"),
    "swap_call_args": ("logic", "Same Function Swap Args", "python,javascript",
                       "two positional call arguments swapped"),
    "remove_early_exit": ("logic", "Missing early-exit condition (Less Specific If)", "python,javascript",
                          "an early-return guard is deleted"),
    # null / empty handling
    "remove_none_guard": ("null-check", "Missing null / empty check (Defects4J, BugsInPy)", "python,javascript",
                          "a None / empty-input guard is deleted"),
    "none_check_negate": ("null-check", "Change Binary Operator (identity)", "python", "`is None` <-> `is not None`"),
    # defaults
    "dict_get_default": ("default-arg", "Same Function Less Args / Change Numeric Literal", "python,javascript",
                         "lookup default dropped or changed (`d.get(k, 0)`, `x ?? d`)"),
    "mutable_default_arg": ("default-arg", "Python mutable default argument pitfall", "python",
                            "`p=None` + guard replaced by a shared mutable default"),
    # return values
    "return_none": ("return", "Change Operand (return value)", "python", "returns `None` instead of the value"),
    "return_wrong_variable": ("return", "Change Identifier Used (return value)", "python",
                              "returns the wrong variable"),
    # state
    "accumulator_init": ("state", "Change Numeric Literal (initialiser)", "python,javascript",
                         "accumulator initialised wrongly (0 <-> 1, '' -> ' ', inf -> 0)"),
    "augassign_to_assign": ("state", "Change Binary Operator (compound assignment)", "python,javascript",
                            "`total += x` becomes `total = x` inside a loop"),
    # strings
    "string_method_swap": ("string", "Wrong Function Name (string API)", "python,javascript",
                           "strip/lstrip/rstrip, lower/upper, startswith/endswith, find/rfind ..."),
    "split_whitespace_arg": ("string", "Same Function More Args (str.split)", "python",
                             "`s.split()` becomes `s.split(' ')`"),
    # indexing
    "wrong_index": ("indexing", "Change Numeric Literal (index)", "python,javascript",
                    "wrong element index (0 <-> -1, i <-> i+1)"),
    # loops
    "loop_start_off_by_one": ("loop", "Change Numeric Literal (loop start)", "python,javascript",
                              "loop starts one element too late / early"),
    "loop_step_off_by_one": ("loop", "Change Numeric Literal (loop step)", "python", "loop step off by one"),
    "continue_break_swap": ("loop", "Wrong loop-control keyword", "python,javascript", "`continue` <-> `break`"),
    "return_in_loop": ("loop", "Statement indentation (early return inside loop)", "python",
                       "the `return` after a loop is indented into the loop body"),
    # exceptions
    "raise_removed": ("exception", "Delete Throws Exception / missing validation", "python,javascript",
                      "an `if ...: raise` validation is deleted"),
    "exception_swallowed": ("exception", "Error handling: exception swallowed", "python,javascript",
                            "an except/catch block returns None instead of raising"),
}

OPERATORS: Dict[str, str] = {name: spec[0] for name, spec in _OPS.items()}
OPERATOR_INFO: Dict[str, Dict[str, object]] = {
    name: {"tag": spec[0], "pattern": spec[1], "languages": spec[2].split(","), "summary": spec[3]}
    for name, spec in _OPS.items()
}
_OP_INDEX: Dict[str, int] = {name: i for i, name in enumerate(_OPS)}
_REPAIR_INDEX = len(_OPS)  # repair-only candidates sort after forward operators at the same site


@dataclass(frozen=True)
class Injection:
    """One injected bug. ``source`` is the full mutated module source."""

    source: str
    operator: str
    tag: str
    lineno: int
    function: Optional[str]
    description: str
    original_snippet: str
    mutated_snippet: str
    # additive, optional (keep the SPEC fields above first and in order)
    end_lineno: int = 0
    language: str = "python"
    pattern: str = ""

    def meta(self) -> Dict[str, object]:
        """JSON-friendly description without the (large) mutated source."""
        d = asdict(self)
        d.pop("source", None)
        return d


def normalise_language(language: Optional[str]) -> str:
    lang = (language or "python").strip().lower()
    if lang in ("py", "python", "python3"):
        return "python"
    if lang in ("js", "javascript", "node", "cjs", "mjs"):
        return "javascript"
    raise ValueError(f"unsupported language {language!r} (python | javascript)")


# ----------------------------------------------------------------- shared bits

@dataclass
class _Cand:
    operator: str
    edits: List[Tuple[int, int, str]]          # (start, end, replacement) offsets into the ORIGINAL text
    function: Optional[str]
    description: str
    unit: Tuple[int, int]                      # span used for the snippets
    seq: int = 0
    snippets: Optional[Tuple[str, str]] = None  # explicit (original, mutated) override
    repair: bool = False

    @property
    def start(self) -> int:
        return min(e[0] for e in self.edits)

    @property
    def end(self) -> int:
        return max(e[1] for e in self.edits)


def _apply_edits(text: str, edits: Sequence[Tuple[int, int, str]]) -> str:
    out = text
    for s, e, r in sorted(edits, key=lambda x: (x[0], x[1]), reverse=True):
        out = out[:s] + r + out[e:]
    return out


def _overlapping(edits: Sequence[Tuple[int, int, str]]) -> bool:
    spans = sorted((s, e) for s, e, _ in edits)
    for (s1, e1), (s2, e2) in zip(spans, spans[1:]):
        if s2 < e1:
            return True
    return False


def _split_keepends(text: str) -> List[str]:
    """Split like the Python tokenizer: only \\n, \\r\\n and \\r end a line."""
    out: List[str] = []
    start, i, n = 0, 0, len(text)
    while i < n:
        c = text[i]
        if c == "\n":
            out.append(text[start:i + 1])
            start = i + 1
        elif c == "\r":
            if i + 1 < n and text[i + 1] == "\n":
                i += 1
            out.append(text[start:i + 1])
            start = i + 1
        i += 1
    if start < n:
        out.append(text[start:])
    return out


class _Lines:
    def __init__(self, text: str) -> None:
        self.text = text
        self.lines = _split_keepends(text)
        self.starts = [0]
        for ln in self.lines:
            self.starts.append(self.starts[-1] + len(ln))

    def lineno_of(self, offset: int) -> int:
        return max(1, bisect.bisect_right(self.starts, offset))

    def line_start(self, lineno: int) -> int:
        return self.starts[max(0, min(lineno - 1, len(self.lines)))]

    def line_end(self, lineno: int) -> int:  # offset just past the line terminator
        return self.starts[max(0, min(lineno, len(self.lines)))]

    def line(self, lineno: int) -> str:
        return self.lines[lineno - 1] if 0 < lineno <= len(self.lines) else ""

    def indent_of(self, lineno: int) -> str:
        ln = self.line(lineno)
        return ln[: len(ln) - len(ln.lstrip(" \t"))]


def _finalize(source: str, cands: List[_Cand], verify: Callable[..., bool], lines: _Lines,
              language: str) -> List[Injection]:
    cands = sorted(cands, key=lambda c: (c.start, _OP_INDEX.get(c.operator, _REPAIR_INDEX), c.seq))
    seen: Set[str] = set()
    out: List[Injection] = []
    for c in cands:
        if not c.edits or _overlapping(c.edits):
            continue
        new = _apply_edits(source, c.edits)
        if new == source or new in seen:
            continue
        if not verify(new, c.edits):
            continue
        seen.add(new)
        if c.snippets is not None:
            orig_snip, mut_snip = c.snippets
        else:
            us, ue = c.unit
            orig_snip = source[us:ue]
            inner = [(s - us, e - us, r) for s, e, r in c.edits if us <= s and e <= ue]
            mut_snip = _apply_edits(orig_snip, inner)
        tag = OPERATORS.get(c.operator, "repair")
        out.append(Injection(
            source=new, operator=c.operator, tag=tag,
            lineno=lines.lineno_of(c.start), function=c.function, description=c.description,
            original_snippet=orig_snip, mutated_snippet=mut_snip,
            end_lineno=lines.lineno_of(max(c.start, c.end - 1)), language=language,
            pattern=str(_OPS[c.operator][1]) if c.operator in _OPS else "repair",
        ))
    return out


def _attached_comment_start(lines: _Lines, first_lineno: int, comment_prefix: str) -> int:
    """First line of the comment block glued directly above ``first_lineno`` (same indent)."""
    indent = lines.indent_of(first_lineno)
    ln = first_lineno
    while ln > 1:
        prev = lines.line(ln - 1)
        if prev.strip().startswith(comment_prefix) and lines.indent_of(ln - 1) == indent:
            ln -= 1
        else:
            break
    return ln


# =================================================================== PYTHON

def _is_docstring(stmt: ast.AST) -> bool:
    return (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)
            and isinstance(stmt.value.value, str))


def _int_literal(node: Optional[ast.AST]) -> Optional[int]:
    if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
        return int(node.value)
    if (isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd))
            and isinstance(node.operand, ast.Constant) and isinstance(node.operand.value, int)
            and not isinstance(node.operand.value, bool)):
        return -int(node.operand.value) if isinstance(node.op, ast.USub) else int(node.operand.value)
    return None


def _is_none(node: Optional[ast.AST]) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _is_str_like(node: Optional[ast.AST]) -> bool:
    return (isinstance(node, (ast.JoinedStr, ast.List, ast.Tuple, ast.ListComp))
            or (isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes))))


_ATOMIC = (ast.Name, ast.Constant, ast.Attribute, ast.Subscript, ast.Call, ast.List, ast.Tuple,
           ast.Dict, ast.Set, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.JoinedStr)
_ADDITIVE_SAFE = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.MatMult)


def _needs_parens(node: ast.AST) -> bool:
    """Parenthesise ``node`` text before using it as an operand of `+`/`-`/`*`."""
    if isinstance(node, _ATOMIC):
        return False
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return False
    if isinstance(node, ast.BinOp) and isinstance(node.op, _ADDITIVE_SAFE):
        return False
    return True


def _strip_py_comments(gap: str) -> str:
    return re.sub(r"#[^\r\n]*", lambda m: " " * len(m.group()), gap)


def _find_one(gap: str, pattern: str) -> Optional[Tuple[int, int]]:
    hits = list(re.finditer(pattern, _strip_py_comments(gap)))
    if len(hits) != 1:
        return None
    return hits[0].start(), hits[0].end()


_CMP_TEXT = {ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Eq: "==", ast.NotEq: "!=",
             ast.In: "in", ast.NotIn: "not in", ast.Is: "is", ast.IsNot: "is not"}
_CMP_TOKEN = r"<=|>=|==|!=|<(?![<=])|>(?![>=])|\bnot\s+in\b|\bis\s+not\b|\bin\b|\bis\b"
_CMP_MUTATIONS = {
    ast.Lt: [("boundary_lt_to_le", "<="), ("comparison_flip", ">")],
    ast.LtE: [("boundary_le_to_lt", "<"), ("comparison_flip", ">=")],
    ast.Gt: [("boundary_gt_to_ge", ">="), ("comparison_flip", "<")],
    ast.GtE: [("boundary_ge_to_gt", ">"), ("comparison_flip", "<=")],
    ast.Eq: [("eq_ne_swap", "!=")],
    ast.NotEq: [("eq_ne_swap", "==")],
    ast.In: [("membership_negate", "not in")],
    ast.NotIn: [("membership_negate", "in")],
    ast.Is: [("none_check_negate", "is not")],
    ast.IsNot: [("none_check_negate", "is")],
}
_BIN_TOKEN = {ast.Add: r"\+", ast.Sub: r"-", ast.Mult: r"\*", ast.Div: r"/", ast.FloorDiv: r"//"}
_BIN_TEXT = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.FloorDiv: "//"}
_AUG_TOKEN = {ast.Add: r"\+=", ast.Sub: r"-=", ast.Mult: r"\*=", ast.BitOr: r"\|=", ast.Div: r"/="}
_AUG_TEXT = {ast.Add: "+=", ast.Sub: "-=", ast.Mult: "*=", ast.BitOr: "|=", ast.Div: "/="}

_STR_SWAPS: Dict[str, Tuple[str, ...]] = {
    "strip": ("lstrip", "rstrip"), "lstrip": ("rstrip", "strip"), "rstrip": ("lstrip", "strip"),
    "lower": ("upper",), "upper": ("lower",),
    "startswith": ("endswith",), "endswith": ("startswith",),
    "find": ("rfind",), "rfind": ("find",),
    "partition": ("rpartition",), "rpartition": ("partition",),
    "title": ("capitalize",), "capitalize": ("title",),
    "ljust": ("rjust",), "rjust": ("ljust",),
    "removeprefix": ("removesuffix",), "removesuffix": ("removeprefix",),
}
_ROUND_SWAP = {
    "ROUND_HALF_UP": "ROUND_HALF_EVEN", "ROUND_HALF_EVEN": "ROUND_HALF_UP", "ROUND_HALF_DOWN": "ROUND_HALF_UP",
    "ROUND_UP": "ROUND_DOWN", "ROUND_DOWN": "ROUND_UP", "ROUND_CEILING": "ROUND_FLOOR",
    "ROUND_FLOOR": "ROUND_CEILING",
}
_SWAP_ARGS_BUILTINS = {"range", "divmod", "pow"}
_SWAP_ARGS_MATH = {"atan2", "log", "pow", "copysign", "fmod", "ldexp", "comb", "perm"}
_SORT_FUNCS = {"sorted"}
_KEY_FUNCS = {"sorted", "min", "max"}
_INF_TEXT = re.compile(r"""^-?\s*(float\(\s*['"][-+]?inf(inity)?['"]\s*\)|math\.inf)$""", re.I)


@dataclass
class _Scope:
    params: List[str]
    first_bind: Dict[str, int]
    siblings: Dict[str, Set[str]]
    range_vars: Set[str]
    str_like: Set[str]


class _PyAnalysis:
    def __init__(self, source: str) -> None:
        self.source = source
        self.tree = ast.parse(source)
        self.dump = ast.dump(self.tree)
        self.L = _Lines(source)
        self.parent: Dict[int, Optional[ast.AST]] = {}
        self.func: Dict[int, Optional[str]] = {}
        self.fnode: Dict[int, Optional[ast.AST]] = {}
        self.loop: Dict[int, Optional[ast.AST]] = {}
        self.skipped: Set[int] = set()
        self.order: List[ast.AST] = []
        self._visit(self.tree, None, "", None, None, None, False)
        self.module_defs: Set[str] = set()
        self.imported: Set[str] = set()
        for st in self.tree.body:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.module_defs.add(st.name)
            elif isinstance(st, ast.ImportFrom):
                self.imported.update(a.asname or a.name for a in st.names)
            elif isinstance(st, ast.Import):
                self.imported.update((a.asname or a.name).split(".")[0] for a in st.names)
        self.method_names: Set[str] = {
            n.name for n in ast.walk(self.tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        self._scopes: Dict[int, _Scope] = {}

    # ---- traversal with context
    def _visit(self, node: ast.AST, parent: Optional[ast.AST], prefix: str, qual: Optional[str],
               fnode: Optional[ast.AST], loop: Optional[ast.AST], skip: bool) -> None:
        skip = skip or isinstance(node, (ast.JoinedStr, ast.Assert))
        nid = id(node)
        self.parent[nid] = parent
        self.func[nid] = qual
        self.fnode[nid] = fnode
        self.loop[nid] = loop
        if skip:
            self.skipped.add(nid)
        self.order.append(node)
        visit = self._visit
        if isinstance(node, ast.Module):
            for i, st in enumerate(node.body):
                visit(st, node, prefix, None, None, None, skip or (i == 0 and _is_docstring(st)))
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            q = f"{prefix}.{node.name}" if prefix else node.name
            for d in node.decorator_list:
                visit(d, node, prefix, qual, fnode, loop, True)
            visit(node.args, node, prefix, qual, fnode, loop, True)
            if node.returns is not None:
                visit(node.returns, node, prefix, qual, fnode, loop, True)
            for i, st in enumerate(node.body):
                visit(st, node, q, q, node, None, skip or (i == 0 and _is_docstring(st)))
            return
        if isinstance(node, ast.ClassDef):
            q = f"{prefix}.{node.name}" if prefix else node.name
            for sub in list(node.decorator_list) + list(node.bases) + list(node.keywords):
                visit(sub, node, prefix, qual, fnode, loop, True)
            for i, st in enumerate(node.body):
                visit(st, node, q, qual, fnode, loop, skip or (i == 0 and _is_docstring(st)))
            return
        if isinstance(node, (ast.For, ast.AsyncFor)):
            visit(node.target, node, prefix, qual, fnode, loop, skip)
            visit(node.iter, node, prefix, qual, fnode, loop, skip)
            for st in node.body:
                visit(st, node, prefix, qual, fnode, node, skip)
            for st in node.orelse:
                visit(st, node, prefix, qual, fnode, loop, skip)
            return
        if isinstance(node, ast.While):
            visit(node.test, node, prefix, qual, fnode, loop, skip)
            for st in node.body:
                visit(st, node, prefix, qual, fnode, node, skip)
            for st in node.orelse:
                visit(st, node, prefix, qual, fnode, loop, skip)
            return
        if isinstance(node, ast.Lambda):
            visit(node.args, node, prefix, qual, fnode, loop, True)
            visit(node.body, node, prefix, qual, fnode, None, skip)
            return
        if isinstance(node, ast.AnnAssign):
            visit(node.target, node, prefix, qual, fnode, loop, skip)
            visit(node.annotation, node, prefix, qual, fnode, loop, True)
            if node.value is not None:
                visit(node.value, node, prefix, qual, fnode, loop, skip)
            return
        child_skip = skip or isinstance(node, (ast.arguments, ast.arg))
        for child in ast.iter_child_nodes(node):
            visit(child, node, prefix, qual, fnode, loop, child_skip)

    # ---- positions
    def off(self, lineno: int, col: int) -> int:
        line = self.L.line(lineno)
        if not line.isascii():
            col = len(line.encode("utf-8")[:col].decode("utf-8", errors="ignore"))
        return self.L.line_start(lineno) + col

    def span(self, node: ast.AST) -> Tuple[int, int]:
        return (self.off(node.lineno, node.col_offset),
                self.off(node.end_lineno or node.lineno, node.end_col_offset or 0))

    def text(self, node: ast.AST) -> str:
        s, e = self.span(node)
        return self.source[s:e]

    def outer_span(self, node: ast.AST) -> Tuple[int, int]:
        """Span including grouping parentheses (only call where parens must be grouping)."""
        s, e = self.span(node)
        src = self.source
        while True:
            i = s - 1
            while i >= 0 and src[i] in " \t\r\n\\":
                i -= 1
            j = e
            while j < len(src) and src[j] in " \t\r\n\\":
                j += 1
            if i >= 0 and j < len(src) and src[i] == "(" and src[j] == ")":
                s, e = i, j + 1
            else:
                return s, e

    def stmt_lines(self, node: ast.AST) -> Optional[Tuple[int, int]]:
        """Whole-line span of a statement (None if it shares a line with other code)."""
        s, e = self.span(node)
        ls = self.L.line_start(node.lineno)
        le = self.L.line_end(node.end_lineno or node.lineno)
        before = self.source[ls:s]
        after = self.source[e:le]
        if before.strip() or (after.strip() and not after.strip().startswith("#")):
            return None
        return ls, le

    def block_of(self, node: ast.AST) -> Optional[List[ast.AST]]:
        parent = self.parent.get(id(node))
        if parent is None:
            return None
        for name in ("body", "orelse", "finalbody"):
            lst = getattr(parent, name, None)
            if isinstance(lst, list) and any(x is node for x in lst):
                return lst
        if isinstance(parent, ast.Try) or hasattr(parent, "handlers"):
            for h in getattr(parent, "handlers", []):
                if any(x is node for x in h.body):
                    return h.body
        return None

    def ancestors(self, node: ast.AST) -> Iterable[ast.AST]:
        p = self.parent.get(id(node))
        while p is not None:
            yield p
            p = self.parent.get(id(p))

    # ---- scopes
    def _own_nodes(self, fnode: ast.AST) -> Iterable[ast.AST]:
        stack = list(reversed(fnode.body))
        while stack:
            n = stack.pop()
            yield n
            for child in reversed(list(ast.iter_child_nodes(n))):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda,
                                      ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                    continue
                stack.append(child)

    def scope(self, fnode: ast.AST) -> _Scope:
        key = id(fnode)
        if key in self._scopes:
            return self._scopes[key]
        a = fnode.args
        all_args = list(a.posonlyargs) + list(a.args) + list(a.kwonlyargs)
        params = [x.arg for x in all_args]
        if a.vararg:
            params.append(a.vararg.arg)
        if a.kwarg:
            params.append(a.kwarg.arg)
        first_bind: Dict[str, int] = {p: fnode.lineno for p in params}
        siblings: Dict[str, Set[str]] = {}
        range_vars: Set[str] = set()
        str_like: Set[str] = set()

        def link(names: Iterable[str]) -> None:
            names = [n for n in dict.fromkeys(names) if n not in ("self", "cls")]
            for x in names:
                for y in names:
                    if x != y:
                        siblings.setdefault(x, set()).add(y)

        by_ann: Dict[str, List[str]] = {}
        for arg in all_args:
            if arg.annotation is not None:
                by_ann.setdefault(ast.dump(arg.annotation), []).append(arg.arg)
        for group in by_ann.values():
            if len(group) > 1:
                link(group)
        for n in self._own_nodes(fnode):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                first_bind[n.id] = min(first_bind.get(n.id, n.lineno), n.lineno)
            elif isinstance(n, ast.ExceptHandler) and n.name:
                first_bind[n.name] = min(first_bind.get(n.name, n.lineno), n.lineno)
            if isinstance(n, ast.BinOp) and isinstance(n.left, ast.Name) and isinstance(n.right, ast.Name):
                link([n.left.id, n.right.id])
            elif isinstance(n, ast.Compare):
                names = [x.id for x in [n.left] + list(n.comparators) if isinstance(x, ast.Name)]
                if len(set(names)) > 1:
                    link(names)
            elif isinstance(n, ast.Tuple) and isinstance(n.ctx, ast.Store):
                link([e.id for e in n.elts if isinstance(e, ast.Name)])
            elif isinstance(n, ast.Call):
                names = [x.id for x in n.args if isinstance(x, ast.Name)]
                if len(set(names)) > 1:
                    link(names)
            if (isinstance(n, (ast.For, ast.AsyncFor)) and isinstance(n.target, ast.Name)
                    and isinstance(n.iter, ast.Call) and isinstance(n.iter.func, ast.Name)
                    and n.iter.func.id == "range"):
                range_vars.add(n.target.id)
            if (isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
                    and _is_str_like(n.value)):
                str_like.add(n.targets[0].id)
        sc = _Scope(params, first_bind, siblings, range_vars, str_like)
        self._scopes[key] = sc
        return sc


class _PyGen:
    """Collects candidate edits for every operator over one analysed module."""

    def __init__(self, an: _PyAnalysis, ops: Optional[Set[str]], repair: bool) -> None:
        self.an = an
        self.ops = ops
        self.repair = repair
        self.out: List[_Cand] = []
        self._seq = 0

    # ---- helpers
    def want(self, op: str) -> bool:
        return self.ops is None or op in self.ops

    def add(self, op: str, node: ast.AST, edits: List[Tuple[int, int, str]], desc: str,
            unit: Optional[Tuple[int, int]] = None, snippets: Optional[Tuple[str, str]] = None,
            repair: bool = False) -> None:
        if not repair and not self.want(op):
            return
        fn = self.an.func.get(id(node))
        if fn is None:
            return
        self._seq += 1
        self.out.append(_Cand(op, edits, fn, desc, unit or self.an.span(node), self._seq, snippets, repair))

    def fn(self, node: ast.AST) -> str:
        return self.an.func.get(id(node)) or "?"

    def live(self, node: ast.AST) -> bool:
        return id(node) not in self.an.skipped and self.an.func.get(id(node)) is not None

    def in_loop(self, node: ast.AST) -> bool:
        return self.an.loop.get(id(node)) is not None

    def off_by_one_texts(self, node: ast.AST, allow_negative: bool = True) -> List[str]:
        v = _int_literal(node)
        if v is not None:
            out = [str(v + 1)]
            if allow_negative or v - 1 >= 0:
                out.append(str(v - 1))
            return out
        if (isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub))
                and _int_literal(node.right) == 1):
            return [self.an.text(node.left)]
        t = self.an.text(node)
        if _needs_parens(node):
            t = f"({t})"
        return [f"{t} + 1", f"{t} - 1"]

    def remove_stmt_edit(self, stmt: ast.AST) -> Optional[Tuple[int, int, str]]:
        """Delete a statement (plus its attached comment) or replace it by ``pass``."""
        span = self.an.stmt_lines(stmt)
        block = self.an.block_of(stmt)
        if span is None or block is None:
            return None
        ls, le = span
        first = _attached_comment_start(self.an.L, stmt.lineno, "#")
        if len(block) == 1:
            return (ls, le, f"{self.an.L.indent_of(stmt.lineno)}pass\n")
        return (self.an.L.line_start(first), le, "")

    # ---- main loop
    def run(self) -> List[_Cand]:
        for node in self.an.order:
            if not self.live(node):
                continue
            try:
                self.dispatch(node)
            except (ValueError, IndexError, KeyError, AttributeError, TypeError):
                continue  # one malformed site never breaks the whole module
        return self.out

    def dispatch(self, node: ast.AST) -> None:
        if isinstance(node, ast.Compare):
            self.compare(node)
        elif isinstance(node, ast.BinOp):
            self.binop(node)
        elif isinstance(node, ast.AugAssign):
            self.augassign(node)
        elif isinstance(node, ast.BoolOp):
            self.boolop(node)
        elif isinstance(node, ast.Constant):
            self.constant(node)
        elif isinstance(node, ast.Call):
            self.call(node)
        elif isinstance(node, ast.Subscript):
            self.subscript(node)
        elif isinstance(node, ast.Name):
            self.name(node)
        elif isinstance(node, ast.Attribute):
            self.attribute(node)
        if isinstance(node, (ast.If, ast.While, ast.IfExp)):
            self.condition(node)
        if isinstance(node, ast.If):
            self.guard(node)
        if isinstance(node, ast.Return):
            self.return_(node)
        if isinstance(node, (ast.Continue, ast.Break)):
            self.loop_control(node)
        if isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
            self.loop_stmt(node)
        if isinstance(node, ast.Assign):
            self.assign(node)
        if isinstance(node, ast.ExceptHandler):
            self.handler(node)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            pass  # signature-level operators are driven from the function body (see guard())

    # ---- comparisons
    def compare(self, node: ast.Compare) -> None:
        an = self.an
        operands = [node.left] + list(node.comparators)
        for i, op in enumerate(node.ops):
            muts = _CMP_MUTATIONS.get(type(op))
            if not muts:
                continue
            ls_, le_ = an.span(operands[i])
            rs_, _ = an.span(operands[i + 1])
            found = _find_one(an.source[le_:rs_], _CMP_TOKEN)
            if not found:
                continue
            ts, te = le_ + found[0], le_ + found[1]
            old = _CMP_TEXT[type(op)]
            for opname, new in muts:
                if opname == "none_check_negate" and not any(_is_none(x) for x in operands[i:i + 2]):
                    opname = "membership_negate" if False else "none_check_negate"
                self.add(opname, node, [(ts, te, new)], f"changed `{old}` to `{new}` in `{self.fn(node)}`")
        # threshold literals
        if self.want("constant_off_by_one") and not any(isinstance(o, (ast.In, ast.NotIn, ast.Is, ast.IsNot))
                                                         for o in node.ops):
            for operand in operands:
                v = _int_literal(operand)
                if v is None:
                    continue
                s, e = an.span(operand)
                for nv in ([v + 1, v - 1] if v != 0 else [v + 1]):
                    self.add("constant_off_by_one", node, [(s, e, str(nv))],
                             f"changed the threshold `{v}` to `{nv}` in `{self.fn(node)}`")

    # ---- arithmetic
    def binop(self, node: ast.BinOp) -> None:
        an = self.an
        op = type(node.op)
        if op not in _BIN_TOKEN:
            return
        if any(_is_str_like(x) for x in (node.left, node.right)):
            return
        _, le_ = an.span(node.left)
        rs_, _ = an.span(node.right)
        gap = an.source[le_:rs_]
        pattern = {ast.Mult: r"\*(?!\*)", ast.Div: r"(?<!/)/(?!/)"}.get(op, _BIN_TOKEN[op])
        found = _find_one(gap, pattern)
        if not found:
            return
        ts, te = le_ + found[0], le_ + found[1]
        old = _BIN_TEXT[op]
        lit = {_int_literal(node.left), _int_literal(node.right)}
        fn = self.fn(node)
        if op in (ast.Add, ast.Sub) and 0 not in lit:
            new = "-" if op is ast.Add else "+"
            self.add("arith_add_sub_swap", node, [(ts, te, new)], f"changed `{old}` to `{new}` in `{fn}`")
        if op in (ast.Mult, ast.Div) and 1 not in lit:
            new = "/" if op is ast.Mult else "*"
            self.add("arith_mul_div_swap", node, [(ts, te, new)], f"changed `{old}` to `{new}` in `{fn}`")
        if op in (ast.FloorDiv, ast.Div) and 1 not in lit:
            new = "/" if op is ast.FloorDiv else "//"
            self.add("floor_true_div_swap", node, [(ts, te, new)],
                     f"changed `{old}` to `{new}` (integer vs true division) in `{fn}`")

    def augassign(self, node: ast.AugAssign) -> None:
        an = self.an
        op = type(node.op)
        if op not in _AUG_TOKEN:
            return
        _, le_ = an.span(node.target)
        rs_, _ = an.span(node.value)
        found = _find_one(an.source[le_:rs_], _AUG_TOKEN[op])
        if not found:
            return
        ts, te = le_ + found[0], le_ + found[1]
        fn = self.fn(node)
        fnode = an.fnode.get(id(node))
        str_target = False
        if isinstance(node.target, ast.Name) and fnode is not None:
            str_target = node.target.id in an.scope(fnode).str_like
        if op in (ast.Add, ast.Sub) and not str_target and not _is_str_like(node.value):
            new = "-=" if op is ast.Add else "+="
            if _int_literal(node.value) != 0:
                self.add("arith_add_sub_swap", node, [(ts, te, new)],
                         f"changed `{_AUG_TEXT[op]}` to `{new}` in `{fn}`")
        if isinstance(node.target, ast.Name) and self.in_loop(node) and op in (ast.Add, ast.Sub, ast.Mult, ast.BitOr):
            self.add("augassign_to_assign", node, [(ts, te, "=")],
                     f"`{node.target.id} {_AUG_TEXT[op]} ...` became `{node.target.id} = ...` (accumulator "
                     f"overwritten) in `{fn}`")
        # while-loop increments: loop step off by one
        loop = an.loop.get(id(node))
        k = _int_literal(node.value)
        if (isinstance(loop, ast.While) and isinstance(node.target, ast.Name) and op in (ast.Add, ast.Sub)
                and k is not None and k > 0
                and any(isinstance(x, ast.Name) and x.id == node.target.id for x in ast.walk(loop.test))):
            vs, ve = an.span(node.value)
            for nk in ([k + 1, k - 1] if k > 1 else [k + 1]):
                self.add("loop_step_off_by_one", node, [(vs, ve, str(nk))],
                         f"changed the loop step from `{k}` to `{nk}` in `{fn}`")

    # ---- boolean logic
    def boolop(self, node: ast.BoolOp) -> None:
        an = self.an
        word = "and" if isinstance(node.op, ast.And) else "or"
        new = "or" if word == "and" else "and"
        edits = []
        spans = [an.outer_span(v) for v in node.values]
        for (_, e1), (s2, _) in zip(spans, spans[1:]):
            found = _find_one(an.source[e1:s2], rf"\b{word}\b")
            if not found:
                return
            edits.append((e1 + found[0], e1 + found[1], new))
        fn = self.fn(node)
        self.add("and_or_swap", node, edits, f"changed `{word}` to `{new}` in `{fn}`")
        parent = an.parent.get(id(node))
        is_test = isinstance(parent, (ast.If, ast.While, ast.IfExp)) and parent.test is node
        if is_test and len(node.values) >= 2:
            s, e = an.span(node)
            keep_head = an.source[spans[0][0]:spans[-2][1]]
            keep_tail = an.source[spans[1][0]:spans[-1][1]]
            dropped_last = an.source[spans[-1][0]:spans[-1][1]]
            dropped_first = an.source[spans[0][0]:spans[0][1]]
            self.add("drop_condition_clause", node, [(s, e, keep_head)],
                     f"dropped `{word} {dropped_last}` from a condition in `{fn}`")
            self.add("drop_condition_clause", node, [(s, e, keep_tail)],
                     f"dropped `{dropped_first} {word}` from a condition in `{fn}`")

    def condition(self, node: ast.AST) -> None:
        if not self.want("negate_condition"):
            return
        an = self.an
        test = node.test
        if id(test) in an.skipped:
            return
        if isinstance(node, ast.While) and isinstance(test, ast.Constant):
            return
        fn = self.fn(node)
        s, e = an.span(test)
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            os_, oe_ = an.outer_span(test.operand)
            inner = an.source[os_:oe_]
            self.add("negate_condition", node, [(s, e, inner)], f"dropped the `not` from `{an.text(test)}` in `{fn}`",
                     unit=(s, e))
            return
        if isinstance(test, (ast.Compare, ast.Constant)):
            return  # comparisons are covered by the relational operators
        t = an.text(test)
        new = f"not {t}" if isinstance(test, (ast.Name, ast.Attribute, ast.Call, ast.Subscript)) else f"not ({t})"
        self.add("negate_condition", node, [(s, e, new)], f"inverted the condition `{t}` in `{fn}`", unit=(s, e))

    def constant(self, node: ast.Constant) -> None:
        if not isinstance(node.value, bool):
            return
        parent = self.an.parent.get(id(node))
        if isinstance(parent, ast.keyword) and parent.arg == "reverse":
            return
        if isinstance(parent, ast.While) and parent.test is node:
            return
        s, e = self.an.span(node)
        new = "False" if node.value else "True"
        self.add("bool_literal_flip", node, [(s, e, new)], f"changed `{node.value}` to `{new}` in `{self.fn(node)}`")

    # ---- calls
    def call(self, node: ast.Call) -> None:
        an = self.an
        f = node.func
        fn = self.fn(node)
        fname = f.id if isinstance(f, ast.Name) else None
        attr = f.attr if isinstance(f, ast.Attribute) else None
        nargs, kws = node.args, {k.arg: k for k in node.keywords if k.arg}
        if fname == "range" and 1 <= len(nargs) <= 3 and not node.keywords:
            self.range_call(node)
        if fname in ("min", "max"):
            s, e = an.span(f)
            new = "max" if fname == "min" else "min"
            self.add("min_max_swap", node, [(s, e, new)], f"called `{new}()` instead of `{fname}()` in `{fn}`")
        if fname == "abs" and len(nargs) == 1 and not node.keywords:
            s, e = an.span(node)
            arg = nargs[0]
            t = an.text(arg)
            self.add("abs_dropped", node, [(s, e, f"({t})" if _needs_parens(arg) else t)],
                     f"dropped the `abs()` around `{t}` in `{fn}`")
        if fname == "round" and len(nargs) == 1 and not node.keywords:
            s, e = an.span(f)
            self.add("rounding_swap", node, [(s, e, "int")], f"truncated with `int()` instead of `round()` in `{fn}`")
        if attr in ("floor", "ceil") and isinstance(f.value, ast.Name) and f.value.id == "math":
            new = "ceil" if attr == "floor" else "floor"
            _, e = an.span(f)
            self.add("rounding_swap", node, [(e - len(attr), e, new)],
                     f"called `math.{new}` instead of `math.{attr}` in `{fn}`")
        if fname in ("floor", "ceil"):
            new = "ceil" if fname == "floor" else "floor"
            if new in an.imported:
                s, e = an.span(f)
                self.add("rounding_swap", node, [(s, e, new)], f"called `{new}` instead of `{fname}` in `{fn}`")
        if attr in _STR_SWAPS:
            _, e = an.span(f)
            for new in _STR_SWAPS[attr]:
                self.add("string_method_swap", node, [(e - len(attr), e, new)],
                         f"called `.{new}()` instead of `.{attr}()` in `{fn}`")
        if attr in ("split", "rsplit") and (len(nargs) == 2 or "maxsplit" in kws):
            _, e = an.span(f)
            new = "rsplit" if attr == "split" else "split"
            self.add("string_method_swap", node, [(e - len(attr), e, new)],
                     f"called `.{new}()` instead of `.{attr}()` in `{fn}`")
        if attr == "split" and not nargs and not node.keywords:
            _, fe = an.span(f)
            _, ce = an.span(node)
            self.add("split_whitespace_arg", node, [(fe, ce, '(" ")')],
                     f"`.split()` became `.split(\" \")` in `{fn}`")
        if attr == "get" and len(nargs) == 2 and not node.keywords:
            _, a0e = an.span(nargs[0])
            d0, d1 = an.span(nargs[1])
            self.add("dict_get_default", node, [(a0e, d1, "")],
                     f"dropped the default `{an.text(nargs[1])}` of `.get()` in `{fn}`")
            v = _int_literal(nargs[1])
            if v is not None:
                nv = 1 if v == 0 else 0
                self.add("dict_get_default", node, [(d0, d1, str(nv))],
                         f"changed the `.get()` default from `{v}` to `{nv}` in `{fn}`")
        is_sort = fname in _SORT_FUNCS or attr == "sort"
        if is_sort:
            self.sort_reverse(node, kws)
        if (fname in _KEY_FUNCS or attr == "sort") and "key" in kws:
            edit = self.drop_keyword(node, kws["key"])
            if edit:
                self.add("sorted_key_dropped", node, [edit],
                         f"dropped `key={an.text(kws['key'].value)}` from `{an.text(f)}()` in `{fn}`")
        self.swap_args(node)

    def range_call(self, node: ast.Call) -> None:
        an = self.an
        fn = self.fn(node)
        args = node.args
        if any(isinstance(a, ast.Starred) for a in args):
            return
        end = args[0] if len(args) == 1 else args[1]
        s, e = an.span(end)
        old = an.text(end)
        for new in self.off_by_one_texts(end, allow_negative=False):
            self.add("range_end_off_by_one", node, [(s, e, new)],
                     f"changed the `range()` end from `{old}` to `{new}` in `{fn}`")
        if len(args) == 1:
            self.add("loop_start_off_by_one", node, [(s, s, "1, ")],
                     f"made `range({old})` start at 1 instead of 0 in `{fn}`")
        else:
            st = args[0]
            ss, se = an.span(st)
            for new in self.off_by_one_texts(st, allow_negative=False):
                self.add("loop_start_off_by_one", node, [(ss, se, new)],
                         f"changed the `range()` start from `{an.text(st)}` to `{new}` in `{fn}`")
        if len(args) == 3:
            k = _int_literal(args[2])
            if k is not None and k != 0:
                ks, ke = an.span(args[2])
                for nk in (k + 1, k - 1):
                    if nk != 0:
                        self.add("loop_step_off_by_one", node, [(ks, ke, str(nk))],
                                 f"changed the `range()` step from `{k}` to `{nk}` in `{fn}`")

    def drop_keyword(self, node: ast.Call, kw: ast.keyword) -> Optional[Tuple[int, int, str]]:
        an = self.an
        elems = sorted(list(node.args) + list(node.keywords), key=lambda x: (x.lineno, x.col_offset))
        idx = next(i for i, x in enumerate(elems) if x is kw)
        ks, ke = an.span(kw)
        if idx > 0:
            _, pe = an.span(elems[idx - 1])
            return (pe, ke, "")
        if idx + 1 < len(elems):
            ns, _ = an.span(elems[idx + 1])
            return (ks, ns, "")
        return (ks, ke, "")

    def sort_reverse(self, node: ast.Call, kws: Dict[str, ast.keyword]) -> None:
        an = self.an
        fn = self.fn(node)
        label = an.text(node.func)
        if "reverse" in kws:
            kw = kws["reverse"]
            val = kw.value
            if isinstance(val, ast.Constant) and val.value is True:
                edit = self.drop_keyword(node, kw)
                if edit:
                    self.add("sorted_reverse_toggle", node, [edit], f"dropped `reverse=True` from `{label}()` in `{fn}`")
            elif isinstance(val, ast.Constant) and val.value is False:
                vs, ve = an.span(val)
                self.add("sorted_reverse_toggle", node, [(vs, ve, "True")],
                         f"changed `reverse=False` to `reverse=True` in `{label}()` in `{fn}`")
            else:
                vs, ve = an.span(val)
                t = an.text(val)
                self.add("sorted_reverse_toggle", node, [(vs, ve, f"not {t}" if isinstance(val, ast.Name) else f"not ({t})")],
                         f"inverted `reverse={t}` in `{label}()` in `{fn}`")
            return
        elems = list(node.args) + list(node.keywords)
        if elems:
            last = max(elems, key=lambda x: (x.end_lineno, x.end_col_offset))
            _, le = an.span(last)
            self.add("sorted_reverse_toggle", node, [(le, le, ", reverse=True")],
                     f"added `reverse=True` to `{label}()` in `{fn}`")
        else:
            _, fe = an.span(node.func)
            _, ce = an.span(node)
            inner = an.source[fe:ce]
            if inner.replace(" ", "") == "()":
                self.add("sorted_reverse_toggle", node, [(fe, ce, "(reverse=True)")],
                         f"added `reverse=True` to `{label}()` in `{fn}`")

    def swap_args(self, node: ast.Call) -> None:
        if not self.want("swap_call_args") or len(node.args) < 2:
            return
        an = self.an
        a0, a1 = node.args[0], node.args[1]
        simple = (ast.Name, ast.Attribute, ast.Constant, ast.Subscript, ast.UnaryOp)
        if not (isinstance(a0, simple) and isinstance(a1, simple)):
            return
        f = node.func
        ok = False
        if isinstance(f, ast.Name):
            ok = f.id in an.module_defs or f.id in _SWAP_ARGS_BUILTINS
        elif isinstance(f, ast.Attribute):
            if isinstance(f.value, ast.Name) and f.value.id in ("self", "cls") and f.attr in an.method_names:
                ok = True
            elif isinstance(f.value, ast.Name) and f.value.id == "math" and f.attr in _SWAP_ARGS_MATH:
                ok = True
        if not ok:
            return
        t0, t1 = an.text(a0), an.text(a1)
        if t0 == t1:
            return
        s0, e0 = an.span(a0)
        s1, e1 = an.span(a1)
        self.add("swap_call_args", node, [(s0, e0, t1), (s1, e1, t0)],
                 f"swapped the arguments `{t0}` and `{t1}` of `{an.text(f)}()` in `{self.fn(node)}`")

    # ---- indexing / slicing
    def subscript(self, node: ast.Subscript) -> None:
        an = self.an
        fn = self.fn(node)
        sl = node.slice
        if isinstance(sl, ast.Slice):
            for which, bound in (("start", sl.lower), ("end", sl.upper)):
                if bound is None:
                    continue
                v = _int_literal(bound)
                bs, be = an.span(bound)
                if v is not None:
                    news = [nv for nv in (v + 1, v - 1) if (nv != 0 or v > 0) and (v < 0 or nv >= 0)]
                    news = [str(nv) for nv in news]
                else:
                    news = self.off_by_one_texts(bound)
                for new in news:
                    self.add("slice_bound_off_by_one", node, [(bs, be, new)],
                             f"changed the slice {which} `{an.text(bound)}` to `{new}` in `{fn}`")
            return
        v = _int_literal(sl)
        ss, se = an.span(sl)
        if v is not None:
            if v == 0:
                news = [-1, 1]
            elif v == -1:
                news = [0, -2]
            elif v > 0:
                news = [v - 1, v + 1]
            else:
                news = [v + 1, v - 1]
            for nv in news:
                self.add("wrong_index", node, [(ss, se, str(nv))], f"changed index `[{v}]` to `[{nv}]` in `{fn}`")
            return
        fnode = an.fnode.get(id(node))
        if isinstance(sl, ast.Name) and fnode is not None and sl.id in an.scope(fnode).range_vars:
            for new in (f"{sl.id} + 1", f"{sl.id} - 1"):
                self.add("wrong_index", node, [(ss, se, new)], f"changed index `[{sl.id}]` to `[{new}]` in `{fn}`")

    # ---- names
    def name(self, node: ast.Name) -> None:
        if not isinstance(node.ctx, ast.Load):
            return
        an = self.an
        if node.id in _ROUND_SWAP:
            new = _ROUND_SWAP[node.id]
            if new in an.imported:
                s, e = an.span(node)
                self.add("rounding_swap", node, [(s, e, new)], f"used `{new}` instead of `{node.id}` in `{self.fn(node)}`")
        if not self.want("wrong_variable"):
            return
        fnode = an.fnode.get(id(node))
        if fnode is None or node.id in ("self", "cls"):
            return
        parent = an.parent.get(id(node))
        if isinstance(parent, ast.Call) and parent.func is node:
            return
        sc = an.scope(fnode)
        sibs = sorted(sc.siblings.get(node.id, ()))
        if not sibs or node.id not in sc.first_bind:
            return
        others: Set[str] = set()
        if isinstance(parent, ast.BinOp):
            others = {x.id for x in (parent.left, parent.right) if isinstance(x, ast.Name)}
        elif isinstance(parent, ast.Compare):
            others = {x.id for x in [parent.left] + list(parent.comparators) if isinstance(x, ast.Name)}
        count = sum(1 for c in self.out if c.operator == "wrong_variable" and c.function == self.fn(node))
        if count >= 16:
            return
        s, e = an.span(node)
        made = 0
        for v in sibs:
            if v in others or sc.first_bind.get(v, 10 ** 9) > node.lineno:
                continue
            self.add("wrong_variable", node, [(s, e, v)], f"used `{v}` instead of `{node.id}` in `{self.fn(node)}`")
            made += 1
            if made >= 2:
                break

    def attribute(self, node: ast.Attribute) -> None:
        if node.attr in _ROUND_SWAP and isinstance(node.ctx, ast.Load):
            new = _ROUND_SWAP[node.attr]
            _, e = self.an.span(node)
            self.add("rounding_swap", node, [(e - len(node.attr), e, new)],
                     f"used `{new}` instead of `{node.attr}` in `{self.fn(node)}`")

    # ---- statements
    def guard(self, node: ast.If) -> None:
        an = self.an
        parent = an.parent.get(id(node))
        if isinstance(parent, ast.If) and any(x is node for x in parent.orelse):
            return  # `elif` arm
        if node.orelse or len(node.body) != 1:
            return
        body = node.body[0]
        fn = self.fn(node)
        test_text = an.text(node.test)
        if isinstance(body, (ast.Return, ast.Continue)):
            op = "remove_none_guard" if _is_empty_guard(node.test) else "remove_early_exit"
            edit = self.remove_stmt_edit(node)
            if edit:
                self.add(op, node, [edit], f"removed the `if {test_text}:` guard in `{fn}`",
                         snippets=(an.text(node), ""))
        elif isinstance(body, ast.Raise):
            edit = self.remove_stmt_edit(node)
            if edit:
                self.add("raise_removed", node, [edit], f"removed the `if {test_text}: raise ...` check in `{fn}`",
                         snippets=(an.text(node), ""))
        # mutable default argument: `def f(x, acc=None): if acc is None: acc = []`
        if (isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)) and isinstance(body, ast.Assign)
                and isinstance(node.test, ast.Compare) and len(node.test.ops) == 1
                and isinstance(node.test.ops[0], ast.Is) and _is_none(node.test.comparators[0])
                and isinstance(node.test.left, ast.Name) and len(body.targets) == 1
                and isinstance(body.targets[0], ast.Name) and body.targets[0].id == node.test.left.id
                and _is_empty_container(body.value)):
            pname = node.test.left.id
            default = _param_default(parent, pname)
            edit = self.remove_stmt_edit(node)
            if default is not None and _is_none(default) and edit:
                ds, de = an.span(default)
                lit = an.text(body.value)
                self.add("mutable_default_arg", node, [(ds, de, lit), edit],
                         f"made `{pname}` default to a shared mutable `{lit}` in `{fn}`",
                         snippets=(f"{pname}=None", f"{pname}={lit}"))

    def return_(self, node: ast.Return) -> None:
        an = self.an
        fnode = an.fnode.get(id(node))
        if fnode is None or node.value is None or _is_none(node.value):
            return
        if any(isinstance(x, (ast.Yield, ast.YieldFrom)) for x in self.an._own_nodes(fnode)):
            return
        fn = self.fn(node)
        vs, ve = an.span(node.value)
        vt = an.text(node.value)
        self.add("return_none", node, [(vs, ve, "None")], f"`{fn}` returns `None` instead of `{vt}` here")
        if isinstance(node.value, ast.Name):
            sc = an.scope(fnode)
            alts = [p for p in sc.params if p not in ("self", "cls")]
            alts += sorted((n for n, ln in sc.first_bind.items() if n not in alts and ln < node.lineno),
                           key=lambda n: (sc.first_bind[n], n))
            made = 0
            for alt in alts:
                if alt == node.value.id:
                    continue
                self.add("return_wrong_variable", node, [(vs, ve, alt)],
                         f"`{fn}` returns `{alt}` instead of `{vt}`")
                made += 1
                if made >= 2:
                    break

    def loop_control(self, node: ast.AST) -> None:
        loop = self.an.loop.get(id(node))
        if loop is None:
            return
        s, e = self.an.span(node)
        if isinstance(node, ast.Continue):
            self.add("continue_break_swap", node, [(s, e, "break")], f"`continue` became `break` in `{self.fn(node)}`")
        else:
            if isinstance(loop, ast.While) and isinstance(loop.test, ast.Constant):
                return
            self.add("continue_break_swap", node, [(s, e, "continue")], f"`break` became `continue` in `{self.fn(node)}`")

    def loop_stmt(self, node: ast.AST) -> None:
        """`return` right after a loop gets indented into the loop body."""
        an = self.an
        block = an.block_of(node)
        if block is None:
            return
        idx = next((i for i, x in enumerate(block) if x is node), None)
        if idx is None or idx + 1 >= len(block):
            return
        ret = block[idx + 1]
        if not isinstance(ret, ast.Return) or not node.body:
            return
        if node.body[0].lineno == node.lineno:
            return  # one-line loop
        span = an.stmt_lines(ret)
        if span is None:
            return
        body_indent = an.L.indent_of(node.body[0].lineno)
        ret_indent = an.L.indent_of(ret.lineno)
        if len(body_indent) <= len(ret_indent):
            return
        text = an.source[span[0]:span[1]]
        moved = "".join(body_indent + ln[len(ret_indent):] if ln.startswith(ret_indent) else ln
                        for ln in _split_keepends(text))
        if not moved.endswith(("\n", "\r")):
            moved += "\n"
        insert_at = an.L.line_end(node.body[-1].end_lineno)
        edits = [(span[0], span[1], "")] if insert_at != span[0] else []
        if insert_at == span[0]:
            edits = [(span[0], span[1], moved)]
        else:
            edits.append((insert_at, insert_at, moved))
        self.add("return_in_loop", ret, edits, f"indented `{an.text(ret)}` into the loop body in `{self.fn(ret)}`",
                 snippets=(text.rstrip("\r\n"), moved.rstrip("\r\n")))

    def assign(self, node: ast.Assign) -> None:
        an = self.an
        if len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name):
            return
        fnode = an.fnode.get(id(node))
        if fnode is None or an.loop.get(id(node)) is not None:
            return
        target = node.targets[0].id
        if not _updated_in_loop(an, fnode, target, node.lineno):
            return
        val = node.value
        vs, ve = an.span(val)
        vt = an.text(val)
        new: Optional[str] = None
        if isinstance(val, ast.Constant) and not isinstance(val.value, bool):
            if isinstance(val.value, int):
                new = {0: "1", 1: "0"}.get(val.value)
            elif isinstance(val.value, float):
                new = {0.0: "1.0", 1.0: "0.0"}.get(val.value)
            elif val.value == "":
                q = vt[0] if vt[:1] in ("'", '"') else '"'
                new = f"{q} {q}"
        elif _INF_TEXT.match(vt.replace(" ", "")):
            new = "0"
        if new is not None:
            self.add("accumulator_init", node, [(vs, ve, new)],
                     f"initialised `{target}` to `{new}` instead of `{vt}` in `{self.fn(node)}`")

    def handler(self, node: ast.ExceptHandler) -> None:
        if not node.body or not isinstance(node.body[-1], ast.Raise):
            return
        stmt = node.body[-1]
        s, e = self.an.span(stmt)
        self.add("exception_swallowed", stmt, [(s, e, "return None")],
                 f"the `except` block in `{self.fn(stmt)}` returns None instead of raising",
                 snippets=(self.an.text(stmt), "return None"))

    # ---- repair-only candidates (inverse_candidates)
    def repairs(self) -> None:
        an = self.an
        for node in an.order:
            # a top-level `def` is not itself "inside" a function, so `live()` is False
            # for it: the mutable-default repair must be offered before that filter
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and id(node) not in an.skipped:
                try:
                    self._repair_mutable_default(node)
                except (ValueError, IndexError, KeyError, AttributeError, TypeError):
                    pass
            if not self.live(node):
                continue
            try:
                self._repair_node(node)
            except (ValueError, IndexError, KeyError, AttributeError, TypeError):
                continue

    def _repair_node(self, node: ast.AST) -> None:
        an = self.an
        fn = self.fn(node)
        if isinstance(node, (ast.For, ast.AsyncFor, ast.While)) and len(node.body) >= 2 \
                and isinstance(node.body[-1], ast.Return):
            ret = node.body[-1]
            span = an.stmt_lines(ret)
            if span is not None:
                loop_indent = an.L.indent_of(node.lineno)
                ret_indent = an.L.indent_of(ret.lineno)
                text = an.source[span[0]:span[1]]
                moved = "".join(loop_indent + ln[len(ret_indent):] if ln.startswith(ret_indent) else ln
                                for ln in _split_keepends(text))
                if not moved.endswith(("\n", "\r")):
                    moved += "\n"
                end_line = (node.orelse[-1].end_lineno if node.orelse else node.end_lineno) or node.lineno
                insert_at = an.L.line_end(end_line)
                if insert_at == span[1]:
                    edits = [(span[0], span[1], moved)]
                else:
                    edits = [(span[0], span[1], ""), (insert_at, insert_at, moved)]
                self.add("repair_return_out_of_loop", ret, edits,
                         f"move `{an.text(ret)}` out of the loop in `{fn}`", repair=True)
        if isinstance(node, ast.ExceptHandler) and len(node.body) == 1:
            st = node.body[0]
            if isinstance(st, ast.Pass) or (isinstance(st, ast.Return) and (st.value is None or _is_none(st.value))):
                s, e = an.span(st)
                self.add("repair_reraise", st, [(s, e, "raise")], f"re-raise in the `except` block of `{fn}`",
                         repair=True)
        if isinstance(node, ast.Return) and (node.value is None or _is_none(node.value)):
            fnode = an.fnode.get(id(node))
            if fnode is not None:
                sc = an.scope(fnode)
                names = sorted((n for n, ln in sc.first_bind.items() if ln < node.lineno and n not in ("self", "cls")),
                               key=lambda n: (-sc.first_bind[n], n))[:3]
                s, e = an.span(node)
                for n in names:
                    self.add("repair_return_local", node, [(s, e, f"return {n}")], f"return `{n}` in `{fn}`",
                             repair=True)
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            loop = an.loop.get(id(node))
            fnode = an.fnode.get(id(node))
            t = node.targets[0].id
            if loop is not None and fnode is not None:
                sc = an.scope(fnode)
                refs_self = any(isinstance(x, ast.Name) and x.id == t for x in ast.walk(node.value))
                if sc.first_bind.get(t, 10 ** 9) < loop.lineno and not refs_self:
                    _, te = an.span(node.targets[0])
                    vs, _ = an.span(node.value)
                    found = _find_one(an.source[te:vs], r"(?<![=!<>])=(?!=)")
                    if found:
                        self.add("repair_assign_to_augassign", node, [(te + found[0], te + found[1], "+=")],
                                 f"accumulate with `{t} += ...` in `{fn}`", repair=True)
        if isinstance(node, ast.Call):
            f = node.func
            if (isinstance(f, ast.Attribute) and f.attr == "split" and len(node.args) == 1
                    and isinstance(node.args[0], ast.Constant) and node.args[0].value == " "):
                _, fe = an.span(f)
                _, ce = an.span(node)
                self.add("repair_split_default", node, [(fe, ce, "()")], f"use `.split()` in `{fn}`", repair=True)
            if (isinstance(f, ast.Name) and f.id == "int" and len(node.args) == 1 and not node.keywords
                    and not (isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str))):
                s, e = an.span(f)
                self.add("repair_int_to_round", node, [(s, e, "round")], f"round instead of truncating in `{fn}`",
                         repair=True)
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            fnode = an.fnode.get(id(node))
            if (fnode is not None and an.loop.get(id(node)) is None
                    and _updated_in_loop(an, fnode, node.targets[0].id, node.lineno)):
                vs, ve = an.span(node.value)
                v = node.value
                if isinstance(v, ast.Constant) and isinstance(v.value, (int, float)) and not isinstance(v.value, bool):
                    for new in ('float("-inf")', 'float("inf")'):
                        self.add("repair_accumulator_inf", node, [(vs, ve, new)],
                                 f"initialise `{node.targets[0].id}` to `{new}` in `{fn}`", repair=True)
                if isinstance(v, ast.Constant) and v.value == " ":
                    self.add("repair_accumulator_inf", node, [(vs, ve, '""')],
                             f"initialise `{node.targets[0].id}` to an empty string in `{fn}`", repair=True)

    def _repair_mutable_default(self, fnode: ast.AST) -> None:
        an = self.an
        a = fnode.args
        pos = list(a.posonlyargs) + list(a.args)
        pairs = list(zip(pos[len(pos) - len(a.defaults):], a.defaults))
        pairs += [(arg, d) for arg, d in zip(a.kwonlyargs, a.kw_defaults) if d is not None]
        body = fnode.body
        first = 1 if body and _is_docstring(body[0]) and len(body) > 1 else 0
        if not body or body[first].lineno == fnode.lineno:
            return
        indent = an.L.indent_of(body[first].lineno)
        unit = indent[len(an.L.indent_of(fnode.lineno)):] or "    "
        insert_at = an.L.line_start(_attached_comment_start(an.L, body[first].lineno, "#"))
        for arg, d in pairs:
            if not _is_empty_container(d):
                continue
            ds, de = an.span(d)
            lit = an.text(d)
            guard = f"{indent}if {arg.arg} is None:\n{indent}{unit}{arg.arg} = {lit}\n"
            self._seq += 1
            self.out.append(_Cand("repair_mutable_default", [(ds, de, "None"), (insert_at, insert_at, guard)],
                                  self.fn(body[first]), f"use `{arg.arg}=None` + a fresh `{lit}` in `{fnode.name}`",
                                  (ds, de), self._seq, None, True))


def _is_empty_container(node: Optional[ast.AST]) -> bool:
    if isinstance(node, (ast.List, ast.Set)) and not node.elts:
        return True
    if isinstance(node, ast.Dict) and not node.keys:
        return True
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in ("list", "dict", "set") and not node.args and not node.keywords)


def _param_default(fnode: ast.AST, pname: str) -> Optional[ast.AST]:
    a = fnode.args
    pos = list(a.posonlyargs) + list(a.args)
    for arg, d in zip(pos[len(pos) - len(a.defaults):], a.defaults):
        if arg.arg == pname:
            return d
    for arg, d in zip(a.kwonlyargs, a.kw_defaults):
        if arg.arg == pname:
            return d
    return None


def _is_empty_guard(test: ast.AST) -> bool:
    """`x is None`, `not x`, `x == ""`, `len(x) == 0`, `x == 0` ... (possibly or-ed)."""
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        return isinstance(test.operand, (ast.Name, ast.Attribute, ast.Subscript, ast.Call))
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or):
        return any(_is_empty_guard(v) for v in test.values)
    if isinstance(test, ast.Compare) and len(test.ops) == 1:
        op, left, right = test.ops[0], test.left, test.comparators[0]
        if isinstance(op, (ast.Is, ast.Eq)) and (_is_none(right) or _is_none(left)):
            return True
        if isinstance(op, ast.Eq) and isinstance(right, ast.Constant) and right.value in ("", 0) \
                and not isinstance(right.value, bool):
            return True
        if isinstance(op, ast.Eq) and isinstance(right, (ast.List, ast.Dict, ast.Tuple)) and not getattr(
                right, "elts", getattr(right, "keys", [1])):
            return True
        if (isinstance(left, ast.Call) and isinstance(left.func, ast.Name) and left.func.id == "len"
                and isinstance(op, (ast.Eq, ast.Lt, ast.LtE)) and _int_literal(right) in (0, 1)):
            return True
    return False


def _updated_in_loop(an: _PyAnalysis, fnode: ast.AST, name: str, after_line: int) -> bool:
    for n in an._own_nodes(fnode):
        if getattr(n, "lineno", 0) <= after_line:
            continue
        if an.loop.get(id(n)) is None:
            continue
        if isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Name) and n.target.id == name:
            return True
        if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in n.targets):
            return True
    return False


def _py_parse_ok(text: str) -> Optional[ast.AST]:
    try:
        tree = ast.parse(text)
        compile(tree, "<forgebench-mutant>", "exec", dont_inherit=True)
    except (SyntaxError, ValueError, TypeError, MemoryError, RecursionError):
        return None
    return tree


def _py_verifier(an: _PyAnalysis) -> Callable[..., bool]:
    """Candidate check: parses + compiles and differs structurally from the original.

    Fast path: when every edit falls inside ONE top-level statement (always true
    for mutations inside functions / methods), only that statement is re-parsed
    and compared, instead of the whole module (re-parsing and dumping a 400-line
    module for each of ~300 candidates dominated the runtime). Because the
    statement starts at column 0 and is complete on its own, it parses
    identically in isolation and inside the module.
    """
    regions: List[Tuple[int, int]] = []
    for st in an.tree.body:
        first = min([st.lineno] + [d.lineno for d in getattr(st, "decorator_list", [])])
        regions.append((an.L.line_start(first), an.L.line_end(st.end_lineno or st.lineno)))
    region_dump: Dict[int, Optional[str]] = {}

    def verify(new: str, edits: Optional[Sequence[Tuple[int, int, str]]] = None) -> bool:
        if edits:
            lo, hi = min(e[0] for e in edits), max(e[1] for e in edits)
            for k, (a, b) in enumerate(regions):
                if a <= lo and hi <= b:
                    delta = sum(len(r) - (e - s) for s, e, r in edits)
                    tree = _py_parse_ok(new[a:b + delta])
                    if tree is None:
                        return False
                    if k not in region_dump:
                        orig = _py_parse_ok(an.source[a:b])
                        region_dump[k] = ast.dump(orig) if orig is not None else None
                    if region_dump[k] is not None:
                        return ast.dump(tree) != region_dump[k]
                    break
        tree = _py_parse_ok(new)
        return tree is not None and ast.dump(tree) != an.dump
    return verify


def _py_injections(source: str, function: Optional[str], ops: Optional[Set[str]], repair: bool) -> List[Injection]:
    try:
        an = _PyAnalysis(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    gen = _PyGen(an, ops, repair)
    try:
        gen.run()
        if repair:
            gen.repairs()
    except RecursionError:
        return []
    cands = gen.out
    if function:
        cands = [c for c in cands if _fn_match(c.function, function)]
    return _finalize(source, cands, _py_verifier(an), an.L, "python")


def _fn_match(qual: Optional[str], wanted: str) -> bool:
    if qual is None:
        return False
    return qual == wanted or qual.rsplit(".", 1)[-1] == wanted or qual.startswith(wanted + ".")


# =============================================================== JAVASCRIPT

@dataclass(frozen=True)
class _Tok:
    kind: str   # ws | comment | str | tmpl | regex | num | ident | punct
    text: str
    start: int
    end: int


_JS_PUNCT = sorted([
    ">>>=", "===", "!==", "**=", "...", "<<=", ">>=", ">>>", "&&=", "||=", "??=",
    "=>", "==", "!=", "<=", ">=", "&&", "||", "??", "?.", "++", "--", "+=", "-=", "*=", "/=", "%=",
    "&=", "|=", "^=", "**", "<<", ">>",
], key=len, reverse=True)
# alternation order == longest first, so the first alternative that matches wins (as before)
_JS_PUNCT_RE = re.compile("|".join(re.escape(p) for p in _JS_PUNCT))
_JS_NUM_RE = re.compile(r"0[xX][0-9a-fA-F_]+n?|0[bB][01_]+n?|0[oO][0-7_]+n?|"
                        r"(?:\d[\d_]*\.?[\d_]*|\.\d[\d_]*)(?:[eE][+-]?\d+)?n?")
_JS_IDENT_RE = re.compile(r"[A-Za-z_$ -￿][\w$ -￿]*")
_JS_REGEX_PREV_KW = {"return", "typeof", "instanceof", "in", "of", "new", "delete", "void", "throw", "case",
                     "do", "else", "yield", "await"}
_JS_KEYWORDS = {"return", "typeof", "instanceof", "in", "of", "new", "delete", "void", "throw", "case", "do",
                "else", "yield", "await", "if", "for", "while", "let", "const", "var", "function", "class",
                "extends", "static", "async", "get", "set", "break", "continue", "switch", "default", "try",
                "catch", "finally", "import", "export", "this", "super", "null", "undefined", "true", "false"}


def _js_scan_string(src: str, i: int) -> int:
    q = src[i]
    j = i + 1
    n = len(src)
    while j < n:
        c = src[j]
        if c == "\\":
            j += 2
            continue
        if c == q or c == "\n":
            return j + 1
        j += 1
    return n


def _js_scan_template(src: str, i: int) -> int:
    j = i + 1
    n = len(src)
    while j < n:
        c = src[j]
        if c == "\\":
            j += 2
            continue
        if c == "`":
            return j + 1
        if src.startswith("${", j):
            j = _js_scan_braced(src, j + 2)
            continue
        j += 1
    return n


def _js_scan_braced(src: str, j: int) -> int:
    depth = 0
    n = len(src)
    while j < n:
        c = src[j]
        if c in "'\"":
            j = _js_scan_string(src, j)
            continue
        if c == "`":
            j = _js_scan_template(src, j)
            continue
        if src.startswith("//", j):
            k = src.find("\n", j)
            j = n if k < 0 else k
            continue
        if src.startswith("/*", j):
            k = src.find("*/", j + 2)
            j = n if k < 0 else k + 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            if depth == 0:
                return j + 1
            depth -= 1
        j += 1
    return n


def _js_scan_regex(src: str, i: int) -> int:
    j = i + 1
    n = len(src)
    in_class = False
    while j < n:
        c = src[j]
        if c == "\\":
            j += 2
            continue
        if c == "\n":
            return j
        if in_class:
            if c == "]":
                in_class = False
        elif c == "[":
            in_class = True
        elif c == "/":
            j += 1
            while j < n and (src[j].isalnum() or src[j] == "_"):
                j += 1
            return j
        j += 1
    return n


def _js_regex_allowed(prev: Optional[_Tok]) -> bool:
    if prev is None:
        return True
    if prev.kind in ("num", "str", "tmpl", "regex"):
        return False
    if prev.kind == "ident":
        return prev.text in _JS_REGEX_PREV_KW
    return prev.text not in (")", "]", "}", "++", "--")


def _js_tokenize(src: str) -> List[_Tok]:
    toks: List[_Tok] = []
    i, n = 0, len(src)
    prev: Optional[_Tok] = None
    while i < n:
        c = src[i]
        if c in " \t\r\n\f\v ﻿  ":
            j = i + 1
            while j < n and src[j] in " \t\r\n\f\v ﻿  ":
                j += 1
            toks.append(_Tok("ws", src[i:j], i, j))
            i = j
            continue
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            toks.append(_Tok("comment", src[i:j], i, j))
            i = j
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            toks.append(_Tok("comment", src[i:j], i, j))
            i = j
            continue
        if c in "'\"":
            j = _js_scan_string(src, i)
            tok = _Tok("str", src[i:j], i, j)
        elif c == "`":
            j = _js_scan_template(src, i)
            tok = _Tok("tmpl", src[i:j], i, j)
        elif c.isdigit() or (c == "." and i + 1 < n and src[i + 1].isdigit()):
            m = _JS_NUM_RE.match(src, i)
            j = m.end() if m and m.end() > i else i + 1
            tok = _Tok("num", src[i:j], i, j)
        elif c.isalpha() or c in "_$" or ord(c) > 127:
            m = _JS_IDENT_RE.match(src, i)
            j = m.end() if m else i + 1
            tok = _Tok("ident", src[i:j], i, j)
        elif c == "/" and _js_regex_allowed(prev):
            j = _js_scan_regex(src, i)
            tok = _Tok("regex", src[i:j], i, j)
        else:
            m = _JS_PUNCT_RE.match(src, i)
            p = m.group() if m else c
            j = i + len(p)
            tok = _Tok("punct", p, i, j)
        toks.append(tok)
        prev = tok
        i = j
    return toks


def _js_match(sig: List[_Tok]) -> Dict[int, int]:
    pairs = {"(": ")", "[": "]", "{": "}"}
    stack: List[int] = []
    match: Dict[int, int] = {}
    for i, t in enumerate(sig):
        if t.kind != "punct":
            continue
        if t.text in pairs:
            stack.append(i)
        elif t.text in (")", "]", "}"):
            if not stack or pairs[sig[stack[-1]].text] != t.text:
                raise ValueError("unbalanced brackets")
            j = stack.pop()
            match[i], match[j] = j, i
    if stack:
        raise ValueError("unbalanced brackets")
    return match


class _JsAnalysis:
    def __init__(self, source: str) -> None:
        self.source = source
        self.toks = _js_tokenize(source)
        self.sig = [t for t in self.toks if t.kind not in ("ws", "comment")]
        self.match = _js_match(self.sig)
        self.L = _Lines(source)
        self.funcs: List[Tuple[str, List[str], int, int]] = []   # qual, params, open idx, close idx
        self.func_at: List[Optional[str]] = [None] * len(self.sig)
        self.loop_bodies: List[Tuple[int, int, int]] = []           # (keyword idx, open, close)
        self.module_funcs: Set[str] = set()
        self._find_functions()
        self._find_loops()

    def t(self, i: int) -> Optional[_Tok]:
        return self.sig[i] if 0 <= i < len(self.sig) else None

    def is_(self, i: int, text: str) -> bool:
        tok = self.t(i)
        return tok is not None and tok.text == text and tok.kind in ("punct", "ident")

    def params(self, open_i: int, close_i: int) -> List[str]:
        out = []
        depth = 0
        for k in range(open_i + 1, close_i):
            tok = self.sig[k]
            if tok.text in ("(", "[", "{"):
                depth += 1
            elif tok.text in (")", "]", "}"):
                depth -= 1
            elif depth == 0 and tok.kind == "ident":
                prev = self.sig[k - 1].text
                nxt = self.sig[k + 1].text
                if prev in ("(", ",", "...") and nxt in (",", ")", "="):
                    out.append(tok.text)
        return out

    def _record(self, qual: str, params: List[str], open_i: int, close_i: int, top: bool) -> None:
        self.funcs.append((qual, params, open_i, close_i))
        if top:
            self.module_funcs.add(qual.split(".")[0])

    def _find_functions(self) -> None:
        sig = self.sig
        depth_at = [0] * len(sig)
        d = 0
        for i, tok in enumerate(sig):
            if tok.text in ("}",) and tok.kind == "punct":
                d -= 1
            depth_at[i] = d
            if tok.text == "{" and tok.kind == "punct":
                d += 1
        for i, tok in enumerate(sig):
            if tok.kind != "ident":
                continue
            if tok.text == "function":
                j = i + 1
                name = None
                if self.t(j) is not None and self.t(j).kind == "ident" and self.is_(j + 1, "("):
                    name = self.sig[j].text
                    j += 1
                if not self.is_(j, "("):
                    continue
                close = self.match.get(j)
                if close is None or not self.is_(close + 1, "{"):
                    continue
                if name is None and self.is_(i - 1, "=") and self.t(i - 2) and self.sig[i - 2].kind == "ident":
                    name = self.sig[i - 2].text
                if name is None and self.is_(i - 1, ":") and self.t(i - 2) and self.sig[i - 2].kind == "ident":
                    name = self.sig[i - 2].text
                if name is None:
                    continue
                self._record(name, self.params(j, close), close + 1, self.match[close + 1], depth_at[i] == 0)
            elif tok.text in ("const", "let", "var") and self.t(i + 1) and self.sig[i + 1].kind == "ident" \
                    and self.is_(i + 2, "="):
                name = self.sig[i + 1].text
                j = i + 3
                if self.is_(j, "async"):
                    j += 1
                if self.is_(j, "("):
                    close = self.match.get(j)
                    if close is None or not self.is_(close + 1, "=>"):
                        continue
                    params = self.params(j, close)
                    body = close + 2
                elif self.t(j) and self.sig[j].kind == "ident" and self.is_(j + 1, "=>"):
                    params = [self.sig[j].text]
                    body = j + 2
                else:
                    continue
                if self.is_(body, "{"):
                    self._record(name, params, body, self.match[body], depth_at[i] == 0)
                else:  # concise arrow body: up to the `;` (or newline-free end) at depth 0
                    k = body
                    depth = 0
                    while k < len(sig):
                        x = sig[k]
                        if x.text in ("(", "[", "{"):
                            depth += 1
                        elif x.text in (")", "]", "}"):
                            if depth == 0:
                                break
                            depth -= 1
                        elif x.text in (";", ",") and depth == 0:
                            break
                        k += 1
                    self._record(name, params, body - 1, k, depth_at[i] == 0)
            elif tok.text == "class" and self.t(i + 1) and self.sig[i + 1].kind == "ident":
                cname = self.sig[i + 1].text
                j = i + 2
                while j < len(sig) and not self.is_(j, "{"):
                    j += 1
                if j >= len(sig):
                    continue
                cclose = self.match[j]
                if depth_at[i] == 0:
                    self.module_funcs.add(cname)
                k = j + 1
                while k < cclose:
                    x = sig[k]
                    if x.kind == "ident" and self.is_(k + 1, "(") and x.text not in _JS_KEYWORDS | {"constructor"} \
                            or (x.text == "constructor" and self.is_(k + 1, "(")):
                        close = self.match.get(k + 1)
                        if close is not None and self.is_(close + 1, "{"):
                            self.funcs.append((f"{cname}.{x.text}", self.params(k + 1, close), close + 1,
                                               self.match[close + 1]))
                            k = self.match[close + 1] + 1
                            continue
                    if x.text in ("(", "[", "{") and x.kind == "punct":
                        k = self.match[k] + 1
                        continue
                    k += 1
        for qual, _params, open_i, close_i in sorted(self.funcs, key=lambda f: f[2]):
            for k in range(open_i + 1, close_i):
                self.func_at[k] = qual

    def _find_loops(self) -> None:
        sig = self.sig
        for i, tok in enumerate(sig):
            if tok.kind != "ident":
                continue
            if tok.text in ("for", "while") and self.is_(i + 1, "("):
                close = self.match.get(i + 1)
                if close is not None and self.is_(close + 1, "{"):
                    self.loop_bodies.append((i, close + 1, self.match[close + 1]))
            elif tok.text == "do" and self.is_(i + 1, "{"):
                self.loop_bodies.append((i, i + 1, self.match[i + 1]))

    def in_loop(self, i: int) -> bool:
        return any(o < i < c for _, o, c in self.loop_bodies)

    def func_params(self, qual: Optional[str]) -> List[str]:
        for q, params, _o, _c in self.funcs:
            if q == qual:
                return params
        return []

    def func_range(self, qual: Optional[str]) -> Tuple[int, int]:
        for q, _p, o, c in self.funcs:
            if q == qual:
                return o, c
        return 0, -1


_JS_CMP = {"<": [("boundary_lt_to_le", "<="), ("comparison_flip", ">")],
           "<=": [("boundary_le_to_lt", "<"), ("comparison_flip", ">=")],
           ">": [("boundary_gt_to_ge", ">="), ("comparison_flip", "<")],
           ">=": [("boundary_ge_to_gt", ">"), ("comparison_flip", "<=")],
           "===": [("eq_ne_swap", "!==")], "!==": [("eq_ne_swap", "===")],
           "==": [("eq_ne_swap", "!=")], "!=": [("eq_ne_swap", "==")]}
_JS_STR_SWAPS = {"toLowerCase": ("toUpperCase",), "toUpperCase": ("toLowerCase",),
                 "startsWith": ("endsWith",), "endsWith": ("startsWith",),
                 "trim": ("trimStart", "trimEnd"), "trimStart": ("trimEnd",), "trimEnd": ("trimStart",),
                 "indexOf": ("lastIndexOf",), "lastIndexOf": ("indexOf",),
                 "padStart": ("padEnd",), "padEnd": ("padStart",)}
_JS_COMPARISON_PUNCT = {"<", "<=", ">", ">=", "===", "!==", "==", "!="}


class _JsGen:
    def __init__(self, an: _JsAnalysis, ops: Optional[Set[str]], repair: bool) -> None:
        self.an = an
        self.ops = ops
        self.repair = repair
        self.out: List[_Cand] = []
        self._seq = 0

    def want(self, op: str) -> bool:
        return self.ops is None or op in self.ops

    def add(self, op: str, i: int, edits: List[Tuple[int, int, str]], desc: str,
            unit: Optional[Tuple[int, int]] = None, snippets: Optional[Tuple[str, str]] = None,
            repair: bool = False) -> None:
        if not repair and not self.want(op):
            return
        fn = self.an.func_at[i] if 0 <= i < len(self.an.func_at) else None
        if fn is None:
            return
        self._seq += 1
        if unit is None:
            unit = (min(e[0] for e in edits), max(e[1] for e in edits))
        self.out.append(_Cand(op, edits, fn, desc, unit, self._seq, snippets, repair))

    def binary(self, i: int) -> bool:
        prev = self.an.t(i - 1)
        if prev is None:
            return False
        if prev.kind in ("num", "str", "tmpl", "regex"):
            return True
        if prev.kind == "ident":
            return prev.text not in _JS_KEYWORDS or prev.text in ("this", "null", "undefined", "true", "false")
        return prev.text in (")", "]")

    def operand_end(self, k: int) -> int:
        """Index of the last token of the operand starting at ``k`` (depth-aware)."""
        sig = self.an.sig
        depth = 0
        last = k
        while k < len(sig):
            x = sig[k]
            if x.kind == "punct" and x.text in ("(", "[", "{"):
                depth += 1
            elif x.kind == "punct" and x.text in (")", "]", "}"):
                if depth == 0:
                    break
                depth -= 1
            elif depth == 0 and x.kind == "punct" and x.text in (",", ";", "?", ":", "||", "&&", "??",
                                                                  "===", "!==", "==", "!=", "<", ">",
                                                                  "<=", ">=", "+", "-", "*", "/", "%"):
                break
            last = k
            k += 1
        return last

    def span_tokens(self, a: int, b: int) -> Tuple[int, int]:
        return self.an.sig[a].start, self.an.sig[b].end

    def text_tokens(self, a: int, b: int) -> str:
        s, e = self.span_tokens(a, b)
        return self.an.source[s:e]

    def statement_end(self, k: int) -> int:
        """Index of the `;` (or last token) ending the statement that starts at ``k``."""
        sig = self.an.sig
        depth = 0
        while k < len(sig):
            x = sig[k]
            if x.kind == "punct" and x.text in ("(", "[", "{"):
                depth += 1
            elif x.kind == "punct" and x.text in (")", "]", "}"):
                if depth == 0:
                    return k - 1
                depth -= 1
            elif depth == 0 and x.text == ";" and x.kind == "punct":
                return k
            k += 1
        return len(sig) - 1

    def delete_statement(self, a: int, b: int) -> Tuple[int, int, str]:
        an = self.an
        s, e = self.span_tokens(a, b)
        ls = an.source.rfind("\n", 0, s) + 1
        le = an.source.find("\n", e)
        le = len(an.source) if le < 0 else le + 1
        if an.source[ls:s].strip() == "" and an.source[e:le].strip() == "":
            first = _attached_comment_start(an.L, an.L.lineno_of(ls), "//")
            return (an.L.line_start(first), le, "")
        return (s, e, "")

    def run(self) -> List[_Cand]:
        an = self.an
        sig = an.sig
        for i, tok in enumerate(sig):
            if an.func_at[i] is None:
                continue
            try:
                self.dispatch(i, tok)
            except (ValueError, IndexError, KeyError, AttributeError, TypeError):
                continue
        self.wrong_variables()
        return self.out

    def dispatch(self, i: int, tok: _Tok) -> None:
        an = self.an
        sig = an.sig
        fn = an.func_at[i]
        if tok.kind == "punct":
            if tok.text in _JS_CMP:
                for op, new in _JS_CMP[tok.text]:
                    self.add(op, i, [(tok.start, tok.end, new)], f"changed `{tok.text}` to `{new}` in `{fn}`")
            elif tok.text in ("+", "-") and self.binary(i):
                prev, nxt = an.t(i - 1), an.t(i + 1)
                if (prev and prev.kind in ("str", "tmpl")) or (nxt and nxt.kind in ("str", "tmpl")):
                    return
                if nxt and nxt.kind == "num" and nxt.text == "0":
                    return
                new = "-" if tok.text == "+" else "+"
                self.add("arith_add_sub_swap", i, [(tok.start, tok.end, new)], f"changed `{tok.text}` to `{new}` in `{fn}`")
            elif tok.text in ("+=", "-="):
                nxt = an.t(i + 1)
                tgt = an.t(i - 1)
                if (nxt and nxt.kind in ("str", "tmpl")) or (tgt and self.string_var(tgt.text, i)):
                    pass
                else:
                    new = "-=" if tok.text == "+=" else "+="
                    self.add("arith_add_sub_swap", i, [(tok.start, tok.end, new)],
                             f"changed `{tok.text}` to `{new}` in `{fn}`")
                if tgt and tgt.kind == "ident" and an.in_loop(i):
                    self.add("augassign_to_assign", i, [(tok.start, tok.end, "=")],
                             f"`{tgt.text} {tok.text} ...` became `{tgt.text} = ...` in `{fn}`")
            elif tok.text == "*=" and an.in_loop(i):
                tgt = an.t(i - 1)
                if tgt and tgt.kind == "ident":
                    self.add("augassign_to_assign", i, [(tok.start, tok.end, "=")],
                             f"`{tgt.text} *= ...` became `{tgt.text} = ...` in `{fn}`")
            elif tok.text in ("*", "/") and self.binary(i):
                nxt = an.t(i + 1)
                if nxt and nxt.kind == "num" and nxt.text == "1":
                    return
                new = "/" if tok.text == "*" else "*"
                self.add("arith_mul_div_swap", i, [(tok.start, tok.end, new)], f"changed `{tok.text}` to `{new}` in `{fn}`")
            elif tok.text in ("&&", "||"):
                new = "||" if tok.text == "&&" else "&&"
                self.add("and_or_swap", i, [(tok.start, tok.end, new)], f"changed `{tok.text}` to `{new}` in `{fn}`")
            elif tok.text == "??":
                end = self.operand_end(i + 1)
                prev = an.t(i - 1)
                if prev is None:
                    return
                s = prev.end
                e = sig[end].end
                self.add("dict_get_default", i, [(s, e, "")],
                         f"dropped the `?? {self.text_tokens(i + 1, end)}` default in `{fn}`")
            elif tok.text == "[" and an.t(i - 1) and (an.sig[i - 1].kind == "ident" and an.sig[i - 1].text not in _JS_KEYWORDS
                                                     or an.sig[i - 1].text in (")", "]")):
                num = an.t(i + 1)
                if num and num.kind == "num" and num.text.isdigit() and an.is_(i + 2, "]"):
                    v = int(num.text)
                    for nv in ([1] if v == 0 else [v - 1, v + 1]):
                        self.add("wrong_index", i, [(num.start, num.end, str(nv))],
                                 f"changed index `[{v}]` to `[{nv}]` in `{fn}`")
            elif tok.text == ".":
                self.member(i)
        elif tok.kind == "ident":
            self.keyword(i, tok)
        elif tok.kind == "num" and tok.text.isdigit():
            prev, nxt = an.t(i - 1), an.t(i + 1)
            if (prev and prev.kind == "punct" and prev.text in _JS_COMPARISON_PUNCT) or \
                    (nxt and nxt.kind == "punct" and nxt.text in _JS_COMPARISON_PUNCT):
                v = int(tok.text)
                for nv in ([v + 1, v - 1] if v > 0 else [v + 1]):
                    self.add("constant_off_by_one", i, [(tok.start, tok.end, str(nv))],
                             f"changed the threshold `{v}` to `{nv}` in `{fn}`")

    def string_var(self, name: str, before: int) -> bool:
        an = self.an
        sig = an.sig
        o, _c = an.func_range(an.func_at[before])
        for k in range(o, before):
            if sig[k].text == name and an.is_(k + 1, "=") and an.t(k + 2) and sig[k + 2].kind in ("str", "tmpl"):
                return True
        return False

    def member(self, i: int) -> None:
        an = self.an
        sig = an.sig
        fn = an.func_at[i]
        name = an.t(i + 1)
        if name is None or name.kind != "ident" or not an.is_(i + 2, "("):
            return
        recv = an.t(i - 1)
        close = an.match.get(i + 2)
        if close is None:
            return
        if name.text in _JS_STR_SWAPS:
            for new in _JS_STR_SWAPS[name.text]:
                self.add("string_method_swap", i, [(name.start, name.end, new)],
                         f"called `.{new}()` instead of `.{name.text}()` in `{fn}`")
        if recv is not None and recv.text == "Math":
            m = name.text
            if m in ("min", "max"):
                new = "max" if m == "min" else "min"
                self.add("min_max_swap", i, [(name.start, name.end, new)], f"called `Math.{new}` instead of `Math.{m}` in `{fn}`")
            if m in ("floor", "ceil"):
                new = "ceil" if m == "floor" else "floor"
                self.add("rounding_swap", i, [(name.start, name.end, new)],
                         f"called `Math.{new}` instead of `Math.{m}` in `{fn}`")
            if m == "round":
                self.add("rounding_swap", i, [(name.start, name.end, "trunc")],
                         f"called `Math.trunc` instead of `Math.round` in `{fn}`")
            if m in ("floor", "trunc"):
                depth = 0
                has_div = False
                for k in range(i + 3, close):
                    x = sig[k]
                    if x.text in ("(", "[", "{") and x.kind == "punct":
                        depth += 1
                    elif x.text in (")", "]", "}") and x.kind == "punct":
                        depth -= 1
                    elif depth == 0 and x.text == "/" and x.kind == "punct":
                        has_div = True
                if has_div:
                    self.add("floor_true_div_swap", i, [(recv.start, sig[i + 2].start, "")],
                             f"dropped `Math.{m}` around a division in `{fn}`",
                             unit=(recv.start, sig[close].end))
            return
        if name.text in ("sort", "toSorted"):
            if close > i + 3:
                self.add("sorted_key_dropped", i, [(sig[i + 2].end, sig[close].start, "")],
                         f"dropped the comparator of `.{name.text}()` in `{fn}`", unit=(name.start, sig[close].end))
                k = i + 3
                if an.is_(k, "function"):
                    k += 1
                if an.is_(k, "(") and an.t(k + 1) and sig[k + 1].kind == "ident" and an.is_(k + 2, ",") \
                        and an.t(k + 3) and sig[k + 3].kind == "ident" and an.is_(k + 4, ")"):
                    a, b = sig[k + 1], sig[k + 3]
                    if a.text != b.text:
                        self.add("sorted_reverse_toggle", i, [(a.start, a.end, b.text), (b.start, b.end, a.text)],
                                 f"swapped the comparator parameters of `.{name.text}()` (reversed order) in `{fn}`",
                                 unit=(sig[k].start, sig[k + 4].end))
            return
        if name.text in ("slice", "substring"):
            args = self.split_args(i + 2, close)
            if not args:
                return
            a, b = args[-1]
            old = self.text_tokens(a, b)
            s, e = self.span_tokens(a, b)
            if a == b and sig[a].kind == "num" and sig[a].text.isdigit():
                v = int(sig[a].text)
                news = [str(v + 1)] + ([str(v - 1)] if v > 0 else [])
            elif b - a == 2 and sig[a + 1].text in ("+", "-") and sig[b].text == "1":
                news = [self.text_tokens(a, a)]
            elif a + 1 == b and sig[a].text == "-" and sig[b].kind == "num" and sig[b].text.isdigit():
                v = int(sig[b].text)
                news = [f"-{v + 1}"] + ([f"-{v - 1}"] if v > 1 else [])
            else:
                news = [f"{old} + 1", f"{old} - 1"]
            for new in news:
                self.add("slice_bound_off_by_one", i, [(s, e, new)],
                         f"changed the `.{name.text}()` bound `{old}` to `{new}` in `{fn}`")
            return
        if name.text == "at":
            args = self.split_args(i + 2, close)
            if len(args) == 1:
                a, b = args[0]
                s, e = self.span_tokens(a, b)
                old = self.text_tokens(a, b)
                if old == "0":
                    self.add("wrong_index", i, [(s, e, "-1")], f"changed `.at(0)` to `.at(-1)` in `{fn}`")
                elif old.replace(" ", "") == "-1":
                    self.add("wrong_index", i, [(s, e, "0")], f"changed `.at(-1)` to `.at(0)` in `{fn}`")

    def split_args(self, open_i: int, close_i: int) -> List[Tuple[int, int]]:
        sig = self.an.sig
        out = []
        start = open_i + 1
        depth = 0
        for k in range(open_i + 1, close_i):
            x = sig[k]
            if x.kind == "punct" and x.text in ("(", "[", "{"):
                depth += 1
            elif x.kind == "punct" and x.text in (")", "]", "}"):
                depth -= 1
            elif depth == 0 and x.text == "," and x.kind == "punct":
                if k > start:
                    out.append((start, k - 1))
                start = k + 1
        if close_i > start:
            out.append((start, close_i - 1))
        return out

    def keyword(self, i: int, tok: _Tok) -> None:
        an = self.an
        sig = an.sig
        fn = an.func_at[i]
        text = tok.text
        if text in ("true", "false"):
            if an.is_(i - 1, "(") and an.is_(i - 2, "while"):
                return
            new = "false" if text == "true" else "true"
            self.add("bool_literal_flip", i, [(tok.start, tok.end, new)], f"changed `{text}` to `{new}` in `{fn}`")
        elif text in ("continue", "break"):
            if text == "break":
                if "switch" in an.source:
                    return
                for kw, o, c in an.loop_bodies:
                    if o < i < c and an.is_(kw, "while") and an.is_(kw + 2, "true"):
                        return
            if not an.in_loop(i):
                return
            new = "break" if text == "continue" else "continue"
            self.add("continue_break_swap", i, [(tok.start, tok.end, new)], f"`{text}` became `{new}` in `{fn}`")
        elif text == "if" and an.is_(i + 1, "("):
            self.if_statement(i)
        elif text == "for" and an.is_(i + 1, "("):
            k = i + 2
            if an.t(k) and sig[k].text in ("let", "var"):
                k += 1
            if an.t(k) and sig[k].kind == "ident" and an.is_(k + 1, "=") and an.t(k + 2) \
                    and sig[k + 2].kind == "num" and sig[k + 2].text.isdigit():
                num = sig[k + 2]
                v = int(num.text)
                for nv in ([v + 1, v - 1] if v > 0 else [v + 1]):
                    self.add("loop_start_off_by_one", i, [(num.start, num.end, str(nv))],
                             f"changed the loop start from `{v}` to `{nv}` in `{fn}`")
        elif text in ("let", "var") and an.t(i + 1) and sig[i + 1].kind == "ident" and an.is_(i + 2, "="):
            name = sig[i + 1].text
            k = i + 3
            neg = an.is_(k, "-")
            vtok = an.t(k + 1 if neg else k)
            if vtok is None or not (an.is_(k + (2 if neg else 1), ";")):
                return
            if not self.updated_in_loop(name, i):
                return
            new = None
            if vtok.kind == "num" and vtok.text in ("0", "1") and not neg:
                new = "1" if vtok.text == "0" else "0"
            elif vtok.kind == "str" and len(vtok.text) == 2:
                new = vtok.text[0] + " " + vtok.text[0]
            elif vtok.kind == "ident" and vtok.text == "Infinity":
                new = "0"
            if new is not None:
                s = sig[k].start
                e = vtok.end
                self.add("accumulator_init", i, [(s, e, new)],
                         f"initialised `{name}` to `{new}` instead of `{an.source[s:e]}` in `{fn}`")
        elif text == "catch":
            k = i + 1
            if an.is_(k, "("):
                k = an.match[k] + 1
            if an.is_(k, "{"):
                close = an.match[k]
                if an.is_(k + 1, "throw"):
                    end = self.statement_end(k + 1)
                    if end == close - 1:
                        s, e = self.span_tokens(k + 1, end)
                        self.add("exception_swallowed", i, [(s, e, "return null;")],
                                 f"the `catch` block in `{fn}` returns null instead of throwing",
                                 snippets=(an.source[s:e], "return null;"))
        elif text in an.module_funcs and an.is_(i + 1, "(") and not an.is_(i - 1, "function") \
                and not an.is_(i - 1, "."):
            close = an.match.get(i + 1)
            if close is None:
                return
            args = self.split_args(i + 1, close)
            if len(args) >= 2 and args[0][0] == args[0][1] and args[1][0] == args[1][1]:
                a, b = sig[args[0][0]], sig[args[1][0]]
                if a.kind in ("ident", "num", "str") and b.kind in ("ident", "num", "str") and a.text != b.text:
                    self.add("swap_call_args", i, [(a.start, a.end, b.text), (b.start, b.end, a.text)],
                             f"swapped the arguments `{a.text}` and `{b.text}` of `{text}()` in `{fn}`")

    def updated_in_loop(self, name: str, after: int) -> bool:
        an = self.an
        sig = an.sig
        _o, c = an.func_range(an.func_at[after])
        for k in range(after + 3, min(c, len(sig))):
            if sig[k].text == name and sig[k].kind == "ident" and an.in_loop(k) and not an.is_(k - 1, "."):
                nxt = an.t(k + 1)
                if nxt and nxt.text in ("+=", "-=", "*=", "=", "++", "--"):
                    return True
        return False

    def if_statement(self, i: int) -> None:
        an = self.an
        sig = an.sig
        fn = an.func_at[i]
        close = an.match.get(i + 1)
        if close is None:
            return
        cond_a, cond_b = i + 2, close - 1
        if cond_b < cond_a:
            return
        cond = self.text_tokens(cond_a, cond_b)
        # negate_condition
        depth = 0
        top_cmp = False
        for k in range(cond_a, close):
            x = sig[k]
            if x.kind == "punct" and x.text in ("(", "[", "{"):
                depth += 1
            elif x.kind == "punct" and x.text in (")", "]", "}"):
                depth -= 1
            elif depth == 0 and x.kind == "punct" and x.text in _JS_COMPARISON_PUNCT | {"&&", "||", "??"}:
                top_cmp = True
        if not top_cmp:
            if an.is_(cond_a, "!") and cond_b > cond_a:
                self.add("negate_condition", i, [(sig[cond_a].start, sig[cond_a].end, "")],
                         f"dropped the `!` from `{cond}` in `{fn}`", unit=self.span_tokens(cond_a, cond_b))
            else:
                s, e = self.span_tokens(cond_a, cond_b)
                self.add("negate_condition", i, [(s, s, "!("), (e, e, ")")],
                         f"inverted the condition `{cond}` in `{fn}`", unit=(s, e))
        # guards: `if (...) return ...;` / `if (...) { return ...; }` without else
        k = close + 1
        if an.is_(k, "{"):
            bclose = an.match[k]
            first = k + 1
            if first >= bclose:
                return
            end = self.statement_end(first)
            if end != bclose - 1:
                return
            stmt_end = bclose
        else:
            first = k
            end = self.statement_end(first)
            stmt_end = end
        if an.is_(stmt_end + 1, "else"):
            return
        head = an.t(first)
        if head is None or head.text not in ("return", "throw", "continue"):
            return
        edit = self.delete_statement(i, stmt_end)
        snip = (self.text_tokens(i, stmt_end), "")
        if head.text == "throw":
            self.add("raise_removed", i, [edit], f"removed the `if ({cond}) throw ...` check in `{fn}`", snippets=snip)
            return
        nullish = ("null" in cond or "undefined" in cond or cond.startswith("!") or ".length" in cond)
        op = "remove_none_guard" if nullish else "remove_early_exit"
        self.add(op, i, [edit], f"removed the `if ({cond})` guard in `{fn}`", snippets=snip)

    def wrong_variables(self) -> None:
        if not self.want("wrong_variable") and not self.want("swap_call_args"):
            return
        an = self.an
        sig = an.sig
        arith = {"+", "-", "*", "/", "%", "<", "<=", ">", ">=", "===", "!==", "==", "!="}
        for qual, params, o, c in an.funcs:
            if len(params) < 2:
                continue
            sib: Dict[str, Set[str]] = {}
            for k in range(o + 1, c - 1):
                if sig[k].kind == "punct" and sig[k].text in arith:
                    a, b = sig[k - 1], sig[k + 1]
                    if a.kind == "ident" and b.kind == "ident" and a.text in params and b.text in params \
                            and a.text != b.text:
                        sib.setdefault(a.text, set()).add(b.text)
                        sib.setdefault(b.text, set()).add(a.text)
            made = 0
            for k in range(o + 1, c):
                x = sig[k]
                if x.kind != "ident" or x.text not in sib or an.func_at[k] != qual:
                    continue
                if an.is_(k - 1, ".") or an.is_(k + 1, ":") or an.is_(k + 1, "=") or an.is_(k + 1, "=>"):
                    continue
                if an.t(k - 1) and sig[k - 1].text in ("let", "const", "var", "function"):
                    continue
                neighbours = {sig[k - 2].text if k >= 2 else "", sig[k + 2].text if k + 2 < len(sig) else ""}
                for v in sorted(sib[x.text]):
                    if v in neighbours:
                        continue
                    self.add("wrong_variable", k, [(x.start, x.end, v)], f"used `{v}` instead of `{x.text}` in `{qual}`")
                    made += 1
                    break
                if made >= 8:
                    break

    def repairs(self) -> None:
        an = self.an
        sig = an.sig
        for i, tok in enumerate(sig):
            if an.func_at[i] is None:
                continue
            if tok.text == "." and an.is_(i + 1, "sort") and an.is_(i + 2, "(") and an.match.get(i + 2) == i + 3:
                self.add("repair_sort_numeric", i, [(sig[i + 2].end, sig[i + 2].end, "(a, b) => a - b")],
                         f"sort numerically in `{an.func_at[i]}`", repair=True)
            fn = an.func_at[i]
            # inverse of string_method_swap's one-way `trim` -> `trimStart` / `trimEnd`
            if tok.text in ("trimStart", "trimEnd") and an.is_(i - 1, ".") and an.is_(i + 1, "("):
                self.add("repair_trim", i, [(tok.start, tok.end, "trim")],
                         f"called `.trim()` instead of `.{tok.text}()` in `{fn}`", repair=True)
            # inverse of rounding_swap's one-way `Math.round` -> `Math.trunc`
            if tok.text == "trunc" and an.is_(i - 1, ".") and an.is_(i - 2, "Math") and an.is_(i + 1, "("):
                self.add("repair_round", i, [(tok.start, tok.end, "round")],
                         f"called `Math.round` instead of `Math.trunc` in `{fn}`", repair=True)
            # inverse of augassign_to_assign: `acc = ...` inside a loop -> `acc += ...`
            if tok.kind == "punct" and tok.text == "=" and an.in_loop(i):
                tgt = an.t(i - 1)
                before = an.t(i - 2)
                if tgt is not None and tgt.kind == "ident" and not (before is not None and before.text in
                                                                    ("let", "const", "var", ".")):
                    self.add("repair_augassign", i, [(tok.start, tok.end, "+=")],
                             f"`{tgt.text} = ...` should accumulate (`{tgt.text} += ...`) in `{fn}`", repair=True)
            # inverse of floor_true_div_swap (JS): `(a / b)` -> `Math.floor(a / b)`
            if tok.kind == "punct" and tok.text == "(":
                prev = an.t(i - 1)
                close = an.match.get(i)
                if close is None or (prev is not None and ((prev.kind == "ident" and prev.text not in _JS_KEYWORDS)
                                                           or prev.kind in ("num", "str")
                                                           or prev.text in (")", "]"))):
                    continue
                depth, has_div = 0, False
                for k in range(i + 1, close):
                    x = sig[k]
                    if x.kind == "punct" and x.text in ("(", "[", "{"):
                        depth += 1
                    elif x.kind == "punct" and x.text in (")", "]", "}"):
                        depth -= 1
                    elif depth == 0 and x.kind == "punct" and x.text == "/":
                        has_div = True
                if has_div:
                    self.add("repair_floor_div", i, [(tok.start, tok.start, "Math.floor")],
                             f"wrapped the division in `Math.floor` (integer division) in `{fn}`", repair=True)


def _js_verifier(an: _JsAnalysis) -> Callable[..., bool]:
    base = [(t.kind, t.text) for t in an.sig]

    def verify(new: str, edits: Optional[Sequence[Tuple[int, int, str]]] = None) -> bool:
        try:
            toks = [t for t in _js_tokenize(new) if t.kind not in ("ws", "comment")]
            _js_match(toks)
        except (ValueError, IndexError, KeyError):
            return False
        return [(t.kind, t.text) for t in toks] != base
    return verify


def _js_injections(source: str, function: Optional[str], ops: Optional[Set[str]], repair: bool) -> List[Injection]:
    try:
        an = _JsAnalysis(source)
    except (ValueError, IndexError, KeyError):
        return []
    gen = _JsGen(an, ops, repair)
    gen.run()
    if repair:
        gen.repairs()
    cands = gen.out
    if function:
        cands = [c for c in cands if _fn_match(c.function, function)]
    return _finalize(source, cands, _js_verifier(an), an.L, "javascript")


# ================================================================= PUBLIC API

def _check_ops(operators: Optional[Sequence[str]]) -> Optional[Set[str]]:
    if operators is None:
        return None
    if isinstance(operators, str):
        operators = [operators]
    ops = set(operators)
    unknown = sorted(ops - set(OPERATORS))
    if unknown:
        raise ValueError(f"unknown bug operator(s): {unknown}; known: {sorted(OPERATORS)}")
    return ops


def candidate_injections(source: str, *, function: Optional[str] = None,
                         operators: Optional[Sequence[str]] = None,
                         language: str = "python") -> List[Injection]:
    """Every single-site bug this library can inject into ``source``.

    Deterministic order (source position, then operator, then generation order);
    duplicates (same mutated source) are removed. ``function`` restricts to one
    function / method (bare name or ``Class.method``). Returns ``[]`` for sources
    that do not parse.
    """
    ops = _check_ops(operators)
    lang = normalise_language(language)
    if lang == "javascript":
        return _js_injections(source, function, ops, repair=False)
    return _py_injections(source, function, ops, repair=False)


def inject_bug(source: str, rng: random.Random, *, function: Optional[str] = None,
               operators: Optional[Sequence[str]] = None, exclude_tags: Sequence[str] = (),
               language: str = "python") -> Optional[Injection]:
    """Pick one realistic bug with ``rng``: first an operator (uniform over the
    operators that have a site, so frequent syntax does not dominate), then a site.
    Returns ``None`` when nothing applies."""
    excluded = set(exclude_tags)
    cands = [c for c in candidate_injections(source, function=function, operators=operators, language=language)
             if c.tag not in excluded]
    if not cands:
        return None
    names = sorted({c.operator for c in cands}, key=lambda n: _OP_INDEX[n])
    op = rng.choice(names)
    pool = [c for c in cands if c.operator == op]
    return rng.choice(pool)


def inverse_candidates(source: str, *, function: Optional[str] = None,
                       language: str = "python") -> List[Tuple[str, str]]:
    """Plausible one-edit repairs of a buggy ``source`` as ``(description, repaired_source)``.

    Every forward operator is (close to) self-inverse, so the single-edit
    neighbourhood of a buggy file contains the original for the invertible
    operators; repair-only rewrites cover the non-symmetric ones (return moved
    out of a loop, mutable default fixed, re-raise, ``x = ...`` -> ``x += ...``,
    ``split(' ')`` -> ``split()``, ``int()`` -> ``round()``, accumulator set to
    +/-inf). Order: source position, then operator. Callers (F6 HeuristicSolver)
    can rank them, e.g. by executing the repro from the task prompt.
    """
    lang = normalise_language(language)
    if lang == "javascript":
        injs = _js_injections(source, function, None, repair=True)
    else:
        injs = _py_injections(source, function, None, repair=True)
    out: List[Tuple[str, str]] = []
    for inj in injs:
        out.append((f"possible fix: {inj.description} (line {inj.lineno})", inj.source))
    return out
