"""Shared helpers for ForgeBench variators (owner F5).

Everything here is stdlib-only and deterministic:

* task copying and file-role views (workspace / reference / hidden tests),
* stable seeding (never Python's randomised ``hash()``),
* prose-safe identifier and number replacement for prompts, docstrings and comments,
* UTF-8 byte-offset <-> character-offset conversion for ``ast`` positions,
* text-preserving edits (``apply_edits``) so variants keep comments and formatting,
* change localisation (which file / line / function differs between workspace and reference),
* variant finalisation helpers used by every variator.
"""
from __future__ import annotations

import ast
import builtins
import copy
import difflib
import hashlib
import keyword
import posixpath
import random
import re
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from ..models import FileBlob, Language, Task, TaskKind

# --------------------------------------------------------------------------- constants

TEST_DIRS = {"tests", "test", "__tests__", "spec"}
BUILTIN_NAMES: Set[str] = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__builtins__", "__spec__",
                                                  "__loader__", "__package__", "__path__", "__all__"}
KEYWORDS: Set[str] = set(keyword.kwlist) | set(getattr(keyword, "softkwlist", []))
STDLIB_MODULES: Set[str] = set(getattr(sys, "stdlib_module_names", ())) | {
    "test", "tests", "typing", "dataclasses", "statistics", "string", "random", "math", "json", "re", "os", "sys",
    "time", "types", "abc", "array", "calendar", "collections", "copy", "csv", "decimal", "enum", "fractions",
    "functools", "heapq", "inspect", "io", "itertools", "logging", "numbers", "operator", "pathlib", "pprint",
    "queue", "secrets", "select", "shutil", "signal", "socket", "struct", "textwrap", "threading", "token",
    "tokenize", "uuid", "warnings", "weakref", "zipfile", "pytest", "conftest", "setup",
}

# Metadata keys that describe a *specific* task instance and must not leak into a variant.
STALE_METADATA_KEYS = ("validation", "calibration", "calibration_error", "golden", "certificate", "review",
                       "variation", "robustness", "contamination", "llm_cache_keys")
# Keys whose test ids stay valid only when the hidden tests are untouched.
TEST_ID_KEYS = ("fail_to_pass", "pass_to_pass")

# English words that are also common identifier names. In prose they are replaced only in a code-like
# context (inside backticks, next to an operator / bracket / digit), never as plain words.
RISKY_PROSE_WORDS: Set[str] = {
    "a", "an", "i", "it", "is", "in", "on", "at", "to", "of", "or", "and", "as", "be", "by", "do", "if", "no", "so",
    "up", "we", "us", "me", "my", "he", "she", "they", "them", "his", "her", "its", "our", "you", "your", "all",
    "any", "one", "two", "not", "but", "for", "from", "with", "this", "that", "these", "those", "there", "then",
    "than", "into", "onto", "out", "over", "under", "only", "also", "each", "every", "both", "either", "same",
    "such", "very", "can", "will", "may", "must", "should", "would", "could", "get", "set", "put", "new", "old",
    "list", "item", "items", "value", "values", "key", "keys", "data", "text", "name", "names", "number",
    "numbers", "count", "total", "sum", "result", "results", "start", "end", "stop", "step", "size", "length",
    "left", "right", "low", "high", "min", "max", "first", "last", "next", "word", "words", "line", "lines",
    "string", "char", "path", "file", "files", "time", "date", "day", "days", "year", "years", "price", "prices",
    "amount", "rate", "code", "codes", "order", "orders", "cart", "user", "users", "target", "index", "default",
    "sep", "other", "base", "limit", "values", "message", "error", "level", "mode", "kind", "type", "state",
    "point", "points", "score", "scores", "width", "height", "depth", "row", "rows", "col", "column", "columns",
    "money", "cost", "tax", "fee", "discount", "quantity", "stock", "product", "products", "email", "label",
}


# --------------------------------------------------------------------------- seeding


def stable_int(*parts: Any) -> int:
    """Deterministic 63-bit integer from arbitrary parts (process-independent)."""
    h = hashlib.sha1("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()
    return int(h[:15], 16)


def make_rng(*parts: Any) -> random.Random:
    """A ``random.Random`` seeded from ``parts`` via sha1 (independent of PYTHONHASHSEED)."""
    return random.Random(stable_int(*parts))


def content_hash(task: Task) -> str:
    """sha1 of what a solver sees and is graded on (prompt, files, tests) - ignores ids/metadata."""
    def blobs(bs: Iterable[FileBlob]) -> List[List[str]]:
        return sorted([[norm_path(b.path), b.content] for b in bs])
    payload = repr((task.prompt, blobs(task.workspace), blobs(task.reference_solution),
                    blobs(task.tests.files), list(task.tests.command), getattr(task.language, "value", task.language)))
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- paths / roles


def norm_path(path: str) -> str:
    p = str(path).replace("\\", "/").strip()
    while p.startswith("./"):
        p = p[2:]
    return posixpath.normpath(p) if p else p


def is_test_path(path: str) -> bool:
    """True for test files / test helpers (pytest + node:test naming conventions)."""
    p = norm_path(path)
    base = posixpath.basename(p)
    if base == "conftest.py":
        return True
    if base.startswith("test_") or base.endswith("_test.py") or base.startswith("test-") or base == "test.py":
        return True
    if re.search(r"\.(test|spec)\.[cm]?[jt]s$", base) or re.search(r"[-_]test\.[cm]?js$", base):
        return True
    parts = p.split("/")[:-1]
    return any(part in TEST_DIRS for part in parts)


def is_py(path: str) -> bool:
    return norm_path(path).endswith(".py")


def is_js(path: str) -> bool:
    return bool(re.search(r"\.[cm]?js$", norm_path(path)))


def module_name(path: str) -> str:
    """``pkg/sub/mod.py`` -> ``pkg.sub.mod``; ``pkg/__init__.py`` -> ``pkg``."""
    p = norm_path(path)
    if p.endswith(".py"):
        p = p[:-3]
    parts = [x for x in p.split("/") if x]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def blob_map(blobs: Iterable[FileBlob]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for b in blobs:
        out[norm_path(b.path)] = b.content
    return out


def to_blobs(mapping: Mapping[str, str]) -> List[FileBlob]:
    return [FileBlob(path=p, content=c) for p, c in mapping.items()]


@dataclass
class TaskFiles:
    """Mutable, path-normalised view of a task's files."""

    workspace: Dict[str, str]
    reference: Dict[str, str]
    tests: Dict[str, str]

    @staticmethod
    def of(task: Task) -> "TaskFiles":
        return TaskFiles(blob_map(task.workspace), blob_map(task.reference_solution), blob_map(task.tests.files))

    def solved(self) -> Dict[str, str]:
        out = dict(self.workspace)
        out.update(self.reference)
        return out

    def copy(self) -> "TaskFiles":
        return TaskFiles(dict(self.workspace), dict(self.reference), dict(self.tests))

    def all_paths(self) -> List[str]:
        return sorted(set(self.workspace) | set(self.reference) | set(self.tests))

    def versions(self, path: str) -> List[Tuple[str, str]]:
        """``[(role, content)]`` for every stored version of ``path`` (workspace, reference, tests)."""
        out = []
        for role, mapping in (("workspace", self.workspace), ("reference", self.reference), ("tests", self.tests)):
            if path in mapping:
                out.append((role, mapping[path]))
        return out

    def set_version(self, role: str, path: str, content: str) -> None:
        getattr(self, role)[path] = content

    def runnable(self, solved: bool = True) -> Dict[str, str]:
        """Files for a test run: (solved or original state) + hidden tests."""
        base = self.solved() if solved else dict(self.workspace)
        base.update(self.tests)
        return base


def minimal_reference(workspace: Mapping[str, str], solved: Mapping[str, str]) -> Dict[str, str]:
    """Reference patch = files of ``solved`` that are new or differ from ``workspace``."""
    return {p: c for p, c in solved.items() if workspace.get(p) != c}


def task_language(task: Task) -> str:
    return getattr(task.language, "value", str(task.language))


def task_kind(task: Task) -> str:
    return getattr(task.kind, "value", str(task.kind))


def source_paths(files: TaskFiles, lang: str = "python") -> List[str]:
    """Non-test source files of the given language (workspace + reference), sorted."""
    pred = is_py if lang == "python" else is_js
    return sorted(p for p in set(files.workspace) | set(files.reference) if pred(p) and not is_test_path(p))


def test_paths(files: TaskFiles, lang: str = "python") -> List[str]:
    """Hidden test files + test files living in the workspace (visible tests), sorted."""
    pred = is_py if lang == "python" else is_js
    out = set(p for p in files.tests if pred(p))
    out |= set(p for p in files.workspace if pred(p) and is_test_path(p))
    return sorted(out)


def changed_paths(files: TaskFiles) -> List[str]:
    return sorted(p for p, c in files.reference.items() if files.workspace.get(p) != c)


# --------------------------------------------------------------------------- task copy / finalise


def clone_task(task: Task) -> Task:
    """Deep, independent copy of a task (through the JSON contract)."""
    return Task.from_dict(copy.deepcopy(task.to_dict()))


def rebuild_task(parent: Task, files: TaskFiles, *, prompt: Optional[str] = None, title: Optional[str] = None,
                 keep_test_ids: bool = True) -> Task:
    """A copy of ``parent`` with new files (+ optional prompt/title); stale metadata stripped."""
    child = clone_task(parent)
    child.workspace = to_blobs(files.workspace)
    child.reference_solution = to_blobs(files.reference)
    child.tests.files = to_blobs(files.tests)
    if prompt is not None:
        child.prompt = prompt
    if title is not None:
        child.title = title
    for key in STALE_METADATA_KEYS:
        child.metadata.pop(key, None)
    if not keep_test_ids:
        for key in TEST_ID_KEYS:
            child.metadata.pop(key, None)
    child.metadata["files_touched"] = sorted(files.reference)
    return child


# --------------------------------------------------------------------------- ast helpers


def parse_py(source: str) -> Optional[ast.Module]:
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError):
        return None


def char_col(line: str, byte_col: int) -> int:
    """Convert an ``ast`` UTF-8 byte column into a character column of ``line``."""
    if line.isascii():
        return byte_col
    return len(line.encode("utf-8")[:byte_col].decode("utf-8", errors="ignore"))


def line_offsets(text: str) -> List[int]:
    """Character offset of the start of every line (1-based line numbers -> index line-1)."""
    offs = [0]
    for i, ch in enumerate(text):
        if ch == "\n":
            offs.append(i + 1)
    return offs


class Locator:
    """Maps ``(lineno, byte_col)`` from ``ast`` to absolute character offsets in ``text``."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.lines = text.splitlines(keepends=True)
        self.offs = line_offsets(text)

    def abs(self, lineno: int, byte_col: int) -> int:
        line = self.lines[lineno - 1] if 0 < lineno <= len(self.lines) else ""
        return self.offs[lineno - 1] + char_col(line, byte_col)

    def node_span(self, node: ast.AST) -> Tuple[int, int]:
        return (self.abs(node.lineno, node.col_offset), self.abs(node.end_lineno, node.end_col_offset))

    def segment(self, node: ast.AST) -> str:
        a, b = self.node_span(node)
        return self.text[a:b]


@dataclass(order=True)
class Edit:
    start: int                 # absolute character offset (inclusive)
    end: int                   # absolute character offset (exclusive)
    new: str = field(compare=False)
    old: str = field(default="", compare=False)


class EditConflict(ValueError):
    """Two edits overlap or an edit does not match the expected old text."""


def apply_edits(text: str, edits: Sequence[Edit]) -> str:
    """Apply non-overlapping edits (checked against ``old`` when given)."""
    uniq: Dict[Tuple[int, int], Edit] = {}
    for e in edits:
        prev = uniq.get((e.start, e.end))
        if prev is not None and prev.new != e.new:
            raise EditConflict(f"conflicting edits at {e.start}:{e.end}: {prev.new!r} vs {e.new!r}")
        uniq[(e.start, e.end)] = e
    ordered = sorted(uniq.values())
    out: List[str] = []
    pos = 0
    for e in ordered:
        if e.start < pos:
            raise EditConflict(f"overlapping edit at {e.start}")
        if e.old and text[e.start:e.end] != e.old:
            raise EditConflict(f"edit expects {e.old!r} at {e.start}, found {text[e.start:e.end]!r}")
        out.append(text[pos:e.start])
        out.append(e.new)
        pos = e.end
    out.append(text[pos:])
    return "".join(out)


def docstring_node(node: ast.AST) -> Optional[ast.Constant]:
    """The docstring ``Constant`` of a module / class / function, if any."""
    body = getattr(node, "body", None)
    if not body or not isinstance(body, list):
        return None
    first = body[0]
    if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
        return first.value
    return None


def docstring_nodes(tree: ast.Module) -> List[ast.Constant]:
    out = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            d = docstring_node(node)
            if d is not None:
                out.append(d)
    return out


def enclosing_function(tree: ast.Module, lineno: int) -> Optional[str]:
    """Qualified name of the innermost function containing ``lineno``."""
    best: Optional[Tuple[int, str]] = None

    def visit(node: ast.AST, prefix: str) -> None:
        nonlocal best
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                q = f"{prefix}{child.name}"
                start = min([child.lineno] + [d.lineno for d in child.decorator_list])
                if start <= lineno <= (child.end_lineno or child.lineno):
                    if not isinstance(child, ast.ClassDef):
                        span = (child.end_lineno or child.lineno) - start
                        if best is None or span <= best[0]:
                            best = (span, q)
                    visit(child, q + ".")
            else:
                visit(child, prefix)

    visit(tree, "")
    return best[1] if best else None


def changed_lines(old: str, new: str) -> List[int]:
    """1-based line numbers of ``new`` that differ from ``old`` (difflib opcodes)."""
    a, b = old.splitlines(), new.splitlines()
    out: List[int] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if j2 > j1:
            out.extend(range(j1 + 1, j2 + 1))
        else:
            out.append(min(j1 + 1, max(len(b), 1)))
    return sorted(set(out))


def locate_change(files: TaskFiles) -> Optional[Dict[str, Any]]:
    """First differing (file, lineno, function) between workspace and reference (reference side)."""
    for path in changed_paths(files):
        ws = files.workspace.get(path, "")
        ref = files.reference[path]
        lines = changed_lines(ws, ref)
        if not lines:
            continue
        fn = None
        if is_py(path):
            tree = parse_py(ref)
            if tree is not None:
                fn = enclosing_function(tree, lines[0])
        return {"file": path, "lineno": lines[0], "function": fn, "lines": lines}
    return None


def refresh_bug_location(meta: Dict[str, Any], files: TaskFiles) -> None:
    """Update ``metadata.bug`` file / lineno / function after a code transformation."""
    bug = meta.get("bug")
    if not isinstance(bug, dict):
        return
    loc = locate_change(files)
    if not loc:
        return
    bug["file"] = loc["file"]
    bug["lineno"] = loc["lineno"]
    if loc.get("function"):
        bug["function"] = loc["function"].split(".")[-1] if "." in loc["function"] else loc["function"]


# --------------------------------------------------------------------------- prose replacement

_CODE_SPAN_RE = re.compile(r"(```.*?```|`[^`\n]+`)", re.S)
_OPERATORISH = set("+-*/%<>=()[]{},:.!&|^~0123456789'\"")


def split_code_spans(text: str) -> List[Tuple[bool, str]]:
    """Split markdown-ish text into ``[(is_code, chunk)]`` (backtick spans and fenced blocks are code)."""
    out: List[Tuple[bool, str]] = []
    pos = 0
    for m in _CODE_SPAN_RE.finditer(text):
        if m.start() > pos:
            out.append((False, text[pos:m.start()]))
        out.append((True, m.group(0)))
        pos = m.end()
    if pos < len(text):
        out.append((False, text[pos:]))
    return out


def _ident_pattern(names: Iterable[str]) -> Optional[re.Pattern]:
    names = sorted({n for n in names if n}, key=lambda s: (-len(s), s))
    if not names:
        return None
    return re.compile(r"(?<![\w\\])(" + "|".join(re.escape(n) for n in names) + r")(?![\w])")


def _codeish_context(text: str, start: int, end: int) -> bool:
    """True if the word at ``text[start:end]`` sits next to an operator/bracket/digit (math-like)."""
    i = start - 1
    while i >= 0 and text[i] == " ":
        i -= 1
    j = end
    while j < len(text) and text[j] == " ":
        j += 1
    before = text[i] if i >= 0 else ""
    after = text[j] if j < len(text) else ""
    # a sentence-final period is not code; "x." at the end of a clause stays prose
    if after == "." and (j + 1 >= len(text) or not text[j + 1].isalnum()):
        after = ""
    if before == "." and (i == 0 or not text[i - 1].isalnum()):
        before = ""
    return before in _OPERATORISH or after in _OPERATORISH


def replace_identifiers(text: str, mapping: Mapping[str, str], *, prose: bool = True,
                        risky: Optional[Set[str]] = None) -> str:
    """Rename identifiers in ``text``.

    In code spans (backticks) every whole-word occurrence is replaced. In prose (``prose=True``) names that are
    also everyday English words (``RISKY_PROSE_WORDS``, single letters ``a``/``i``) are replaced only in a
    code-like context; other names (``count_in_range``, ``lo``, ``xs``) are replaced everywhere.
    Occurrences preceded by a backslash (escape sequences such as ``\\n``) are never touched.
    """
    if not text or not mapping:
        return text
    pat = _ident_pattern(mapping)
    if pat is None:
        return text
    risky = RISKY_PROSE_WORDS if risky is None else risky

    def sub_code(chunk: str) -> str:
        return pat.sub(lambda m: mapping[m.group(1)], chunk)

    def sub_prose(chunk: str) -> str:
        def repl(m: re.Match) -> str:
            word = m.group(1)
            if word.lower() in risky or (len(word) == 1 and word in "aAI"):
                if not _codeish_context(chunk, m.start(1), m.end(1)):
                    return word
            return mapping[word]
        return pat.sub(repl, chunk)

    if not prose:
        return sub_code(text)
    return "".join(sub_code(c) if is_code else sub_prose(c) for is_code, c in split_code_spans(text))


def fmt_number(value: Any) -> str:
    if isinstance(value, bool):
        return repr(value)
    if isinstance(value, float):
        r = repr(value)
        return r
    return str(value)


def replace_numbers_in_prose(text: str, mapping: Mapping[Any, Any]) -> str:
    """Replace whole numbers (``50`` -> ``75``, ``0.1`` -> ``0.15``, ``10%`` -> ``15%``) in prose and code spans."""
    if not text or not mapping:
        return text
    pairs: List[Tuple[str, str]] = []
    for old, new in mapping.items():
        pairs.append((fmt_number(old), fmt_number(new)))
        if isinstance(old, float) and 0 < old < 1 and isinstance(new, float):
            po, pn = old * 100, new * 100
            if abs(po - round(po)) < 1e-9 and abs(pn - round(pn)) < 1e-9:
                pairs.append((f"{int(round(po))}%", f"{int(round(pn))}%"))
                pairs.append((f"{int(round(po))} %", f"{int(round(pn))} %"))
                pairs.append((f"{int(round(po))} percent", f"{int(round(pn))} percent"))
        if isinstance(old, int) and not isinstance(old, bool) and abs(old) >= 1000:
            pairs.append((f"{old:,}", f"{new:,}" if isinstance(new, int) else fmt_number(new)))
    table = dict(pairs)
    keys = sorted(table, key=lambda s: (-len(s), s))
    pat = re.compile(r"(?<![\w.])(" + "|".join(re.escape(k) for k in keys) + r")(?![\w]|\.\d)")
    return pat.sub(lambda m: table[m.group(1)], text)


def humanize_identifier(name: str) -> str:
    words = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name).replace("_", " ").strip().lower()
    return words or name


# --------------------------------------------------------------------------- misc


def unique_name(base: str, taken: Set[str]) -> str:
    """``base`` or ``base_2``, ``base_3``... not in ``taken`` (and not a keyword/builtin)."""
    cand = base
    k = 2
    while cand in taken or cand in KEYWORDS or cand in BUILTIN_NAMES:
        cand = f"{base}_{k}"
        k += 1
    return cand


def first_sentence(text: str) -> str:
    text = " ".join((text or "").strip().split())
    m = re.match(r"(.+?[.!?])(\s|$)", text)
    return (m.group(1) if m else text).strip()


def function_docstring(source: str, func: str) -> Optional[str]:
    tree = parse_py(source)
    if tree is None:
        return None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == func:
            return ast.get_docstring(node)
    return None


def function_signature(source: str, func: str) -> Optional[str]:
    """``name(a, b=1, *args)`` as written in the source."""
    tree = parse_py(source)
    if tree is None:
        return None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == func:
            try:
                args = ast.unparse(node.args)
            except Exception:  # noqa: BLE001
                return f"{func}(...)"
            return f"{func}({args})"
    return None


def defined_functions(source: str) -> List[str]:
    tree = parse_py(source)
    if tree is None:
        return []
    return [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def is_supported_task(task: Task, *, languages: Sequence[str] = ("python",)) -> bool:
    return task_language(task) in languages


def bug_fix_like(task: Task) -> bool:
    return task_kind(task) == TaskKind.BUG_FIX.value


def language_of(task: Task) -> Language:
    return task.language if isinstance(task.language, Language) else Language(str(task.language))
