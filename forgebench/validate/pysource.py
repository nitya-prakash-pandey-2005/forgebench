"""Python source helpers for the proof gate (stdlib ``ast`` + ``difflib`` only).

* byte-exact splicing at AST node positions (``col_offset`` is a UTF-8 byte
  offset), so mutants and stubs change only the targeted text and keep the rest
  of the file (comments, formatting) intact - their diffs are one-liners;
* ``changed_lines`` / ``changed_functions`` between the starting code and the
  reference (where a mutant counts as *patch-local*);
* ``stub_functions``: replace function bodies with ``raise NotImplementedError``
  / ``return None`` / a type-appropriate default (the stub probe);
* ``equivalent``: Trivial Compiler Equivalence (Papadakis et al., ICSE 2015) -
  two sources whose compiled bytecode is identical are behaviourally identical.
"""
from __future__ import annotations

import ast
import difflib
import types
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

Edit = Tuple[int, int, str]  # (start_byte, end_byte, replacement text)

STUB_MESSAGE = "ForgeBench stub probe"


# ------------------------------------------------------------------ positions

class SourceMap:
    """Byte offsets of every line of ``source`` (\\n and \\r\\n aware)."""

    def __init__(self, source: str) -> None:
        self.source = source
        self.data = source.encode("utf-8")
        starts = [0]
        b = self.data
        i, n = 0, len(b)
        while i < n:
            c = b[i]
            if c == 0x0A:
                starts.append(i + 1)
            elif c == 0x0D:
                if i + 1 < n and b[i + 1] == 0x0A:
                    i += 1
                starts.append(i + 1)
            i += 1
        self.starts = starts

    def offset(self, lineno: int, col: int) -> int:
        return self.starts[lineno - 1] + col

    def span(self, node: ast.AST) -> Tuple[int, int]:
        return (self.offset(node.lineno, node.col_offset),
                self.offset(node.end_lineno, node.end_col_offset))

    def text(self, start: int, end: int) -> str:
        return self.data[start:end].decode("utf-8", errors="replace")

    def node_text(self, node: ast.AST) -> str:
        return self.text(*self.span(node))

    def line_prefix(self, node: ast.AST) -> str:
        """Whitespace before ``node`` on its first line (its indentation)."""
        start = self.starts[node.lineno - 1]
        raw = self.data[start:start + node.col_offset].decode("utf-8", errors="replace")
        return raw if not raw.strip() else " " * len(raw)

    def apply(self, edits: Iterable[Edit]) -> str:
        data = self.data
        for start, end, repl in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
            data = data[:start] + repl.encode("utf-8") + data[end:]
        return data.decode("utf-8", errors="replace")


def splice(source: str, edits: Iterable[Edit]) -> str:
    return SourceMap(source).apply(edits)


# ------------------------------------------------------------------ parsing

def parse(source: str) -> Optional[ast.Module]:
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError):
        return None


def compile_error(source: str, path: str = "<task>") -> Optional[str]:
    """None if ``source`` compiles (parser AND compiler checks), else ``"line N: msg"``."""
    try:
        compile(source, path, "exec", dont_inherit=True)
        return None
    except SyntaxError as exc:
        return f"line {exc.lineno}: {exc.msg}"
    except (ValueError, TypeError) as exc:  # e.g. null bytes
        return str(exc)


def _code_signature(co: types.CodeType):
    consts = tuple(_code_signature(c) if isinstance(c, types.CodeType) else (type(c).__name__, repr(c))
                   for c in co.co_consts)
    return (co.co_code, consts, co.co_names, co.co_varnames, co.co_freevars, co.co_cellvars,
            co.co_argcount, co.co_kwonlyargcount, co.co_posonlyargcount, co.co_flags)


def bytecode_signature(source: str, path: str = "<task>"):
    try:
        return _code_signature(compile(source, path, "exec", dont_inherit=True))
    except (SyntaxError, ValueError, TypeError):
        return None


def equivalent(a: str, b: str, path: str = "<task>") -> bool:
    """Trivial Compiler Equivalence: identical bytecode (constants included)."""
    sa, sb = bytecode_signature(a, path), bytecode_signature(b, path)
    return sa is not None and sa == sb


# ------------------------------------------------------------------ diffs

def _lines(text: Optional[str]) -> List[str]:
    return (text or "").splitlines()


def changed_lines(old: Optional[str], new: str) -> Set[int]:
    """1-based line numbers of ``new`` that are added / modified relative to ``old``.

    A pure deletion marks the lines that now surround the deleted block.
    ``old=None`` (a new file) marks every line.
    """
    new_lines = _lines(new)
    if old is None:
        return set(range(1, len(new_lines) + 1))
    out: Set[int] = set()
    sm = difflib.SequenceMatcher(None, _lines(old), new_lines, autojunk=False)
    for tag, _i1, _i2, j1, j2 in sm.get_opcodes():
        if tag in ("replace", "insert"):
            out.update(range(j1 + 1, j2 + 1))
        elif tag == "delete":
            for ln in (j1, j1 + 1):
                if 1 <= ln <= len(new_lines):
                    out.add(ln)
    return out


def added_lines(old: Optional[str], new: str) -> List[str]:
    """Lines (stripped) that the change from ``old`` to ``new`` adds or rewrites."""
    new_lines = _lines(new)
    return [new_lines[i - 1].strip() for i in sorted(changed_lines(old, new)) if new_lines[i - 1].strip()]


# ------------------------------------------------------------------ functions

@dataclass
class FunctionInfo:
    qualname: str
    node: ast.AST
    lineno: int        # first line incl. decorators
    end_lineno: int
    depth: int         # nesting depth (0 = module level or class method)


def functions(tree: ast.AST) -> List[FunctionInfo]:
    out: List[FunctionInfo] = []

    def visit(node: ast.AST, prefix: str, depth: int) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                q = f"{prefix}{child.name}"
                first = min([child.lineno] + [d.lineno for d in child.decorator_list])
                out.append(FunctionInfo(q, child, first, child.end_lineno or child.lineno, depth))
                visit(child, q + ".", depth + 1)
            elif isinstance(child, ast.ClassDef):
                visit(child, f"{prefix}{child.name}.", depth)
            else:
                visit(child, prefix, depth)

    visit(tree, "", 0)
    return out


def _dump(node: ast.AST) -> str:
    return ast.dump(node, include_attributes=False)


def changed_functions(old: Optional[str], new: str) -> List[str]:
    """Qualified names of functions in ``new`` that are new or differ structurally from ``old``."""
    new_tree = parse(new)
    if new_tree is None:
        return []
    old_tree = parse(old) if old is not None else None
    old_map = {f.qualname: _dump(f.node) for f in functions(old_tree)} if old_tree is not None else {}
    return [f.qualname for f in functions(new_tree) if old_map.get(f.qualname) != _dump(f.node)]


def outermost(qualnames: Sequence[str]) -> List[str]:
    """Drop names nested inside another listed name (``f.g`` when ``f`` is listed)."""
    names = sorted(set(qualnames), key=lambda q: (q.count("."), q))
    keep: List[str] = []
    for q in names:
        if not any(q.startswith(k + ".") for k in keep):
            keep.append(q)
    return sorted(keep)


def enclosing_function(funcs: Sequence[FunctionInfo], lineno: int) -> Optional[str]:
    best: Optional[FunctionInfo] = None
    for f in funcs:
        if f.lineno <= lineno <= f.end_lineno and (best is None or f.lineno >= best.lineno):
            best = f
    return best.qualname if best else None


# ------------------------------------------------------------------ stubs

_DEFAULT_BY_CALL = {
    "len": "0", "sum": "0", "int": "0", "round": "0", "abs": "0", "max": "0", "min": "0", "float": "0.0",
    "str": '""', "repr": '""', "format": '""', "sorted": "[]", "list": "[]", "dict": "{}", "set": "set()",
    "tuple": "()", "bool": "False", "any": "False", "all": "False", "isinstance": "False",
}


def default_return(func: ast.AST) -> Optional[str]:
    """A type-appropriate "empty" value guessed from the function's return statements."""
    assigned: Dict[str, ast.AST] = {}
    for node in ast.walk(func):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            assigned.setdefault(node.targets[0].id, node.value)
    for node in ast.walk(func):
        if not isinstance(node, ast.Return) or node.value is None:
            continue
        v = node.value
        if isinstance(v, ast.Name) and v.id in assigned:  # "count = 0 ... return count"
            v = assigned[v.id]
        if isinstance(v, ast.Constant):
            if v.value is None:
                continue
            if isinstance(v.value, bool):
                return "False"
            if isinstance(v.value, int):
                return "0"
            if isinstance(v.value, float):
                return "0.0"
            if isinstance(v.value, str):
                return '""'
            if isinstance(v.value, bytes):
                return 'b""'
        if isinstance(v, (ast.List, ast.ListComp)):
            return "[]"
        if isinstance(v, (ast.Dict, ast.DictComp)):
            return "{}"
        if isinstance(v, (ast.Set, ast.SetComp)):
            return "set()"
        if isinstance(v, ast.Tuple):
            return "()"
        if isinstance(v, ast.JoinedStr):
            return '""'
        if isinstance(v, (ast.Compare, ast.BoolOp)) or (isinstance(v, ast.UnaryOp) and isinstance(v.op, ast.Not)):
            return "False"
        if isinstance(v, ast.BinOp) and not isinstance(v.op, ast.Mod):
            return "0"
        if isinstance(v, ast.Call):
            fn = v.func
            name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
            if name == "join":
                return '""'
            if name in _DEFAULT_BY_CALL:
                return _DEFAULT_BY_CALL[name]
    return None


def _stub_statement(mode: str, func: ast.AST) -> Optional[str]:
    if mode == "raise":
        return f'raise NotImplementedError("{STUB_MESSAGE}")'
    if mode == "none":
        return "return None"
    if mode == "default":
        val = default_return(func)
        return f"return {val}" if val is not None else None
    raise ValueError(f"unknown stub mode {mode!r}")


def _is_docstring(stmt: ast.stmt) -> bool:
    return isinstance(stmt, ast.Expr) and isinstance(getattr(stmt, "value", None), ast.Constant) \
        and isinstance(stmt.value.value, str)


def stub_functions(source: str, qualnames: Sequence[str], mode: str = "raise") -> Optional[str]:
    """Replace the bodies of ``qualnames`` (outermost only) with a stub statement.

    Docstrings are kept. Returns None when nothing could be stubbed (no such
    function, or ``mode="default"`` cannot infer a value for any of them).
    """
    tree = parse(source)
    if tree is None:
        return None
    wanted = set(outermost(qualnames))
    sm = SourceMap(source)
    edits: List[Edit] = []
    for f in functions(tree):
        if f.qualname not in wanted:
            continue
        node = f.node
        stmt = _stub_statement(mode, node)
        if stmt is None:
            continue
        body = list(node.body)
        if body and _is_docstring(body[0]):
            doc, rest = body[0], body[1:]
        else:
            doc, rest = None, body
        if rest:
            start = sm.span(rest[0])[0]
            end = sm.span(rest[-1])[1]
            edits.append((start, end, stmt))
        elif doc is not None:
            end = sm.span(doc)[1]
            if doc.lineno == node.lineno:  # "def f(): '''doc'''"
                edits.append((end, end, f"; {stmt}"))
            else:
                edits.append((end, end, "\n" + sm.line_prefix(doc) + stmt))
    if not edits:
        return None
    out = sm.apply(edits)
    return out if parse(out) is not None else None


def module_name(path: str) -> Optional[str]:
    """``pkg/mod.py`` -> ``pkg.mod`` (``pkg/__init__.py`` -> ``pkg``); None for non-.py paths."""
    p = path.replace("\\", "/")
    if not p.endswith(".py"):
        return None
    parts = p[:-3].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    if not parts or not all(s.isidentifier() for s in parts):
        return None
    return ".".join(parts)


def literal_strings(sources: Dict[str, str]) -> List[str]:
    """String constants of the given sources (used for test-input mining)."""
    out: List[str] = []
    for src in sources.values():
        tree = parse(src)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and 0 < len(node.value) <= 40:
                out.append(node.value)
    return out
