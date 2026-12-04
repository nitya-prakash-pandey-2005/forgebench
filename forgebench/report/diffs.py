"""Unified-diff and test-id helpers used by the exporter and the dashboard.

Stdlib only (``difflib``, ``ast``, ``re``). Inputs are lists of FileBlob-like
objects or plain ``{"path", "content"}`` dicts.
"""
from __future__ import annotations

import ast
import difflib
import re
from typing import Any, Dict, Iterable, List, Optional

NO_NEWLINE = "\\ No newline at end of file\n"


def _as_map(files: Optional[Iterable[Any]]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for f in files or []:
        if isinstance(f, dict):
            path, content = f.get("path"), f.get("content", "")
        else:
            path, content = getattr(f, "path", None), getattr(f, "content", "")
        if path:
            out[str(path)] = content if isinstance(content, str) else str(content)
    return out


def _lines(text: str) -> List[str]:
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith(("\n", "\r")):
        # difflib needs an explicit marker for a missing trailing newline
        lines[-1] = lines[-1] + "\n" + NO_NEWLINE
    return lines


def file_diff(path: str, old: Optional[str], new: Optional[str], context: int = 3) -> str:
    """git-style unified diff of one file. ``old=None`` means a new file, ``new=None`` a deletion."""
    if old == new:
        return ""
    header = [f"diff --git a/{path} b/{path}\n"]
    if old is None:
        header.append("new file mode 100644\n")
        fromfile, tofile = "/dev/null", f"b/{path}"
    elif new is None:
        header.append("deleted file mode 100644\n")
        fromfile, tofile = f"a/{path}", "/dev/null"
    else:
        fromfile, tofile = f"a/{path}", f"b/{path}"
    body = list(difflib.unified_diff(_lines(old or ""), _lines(new or ""), fromfile, tofile, n=context))
    if not body:
        return ""
    return "".join(header + body)


def file_diffs(old_files: Optional[Iterable[Any]], new_files: Optional[Iterable[Any]],
               overlay: bool = True, context: int = 3) -> List[Dict[str, str]]:
    """Per-file diffs from ``old_files`` to ``new_files``.

    ``overlay=True`` (ForgeBench semantics): ``new_files`` are overlaid on ``old_files``,
    so files missing from ``new_files`` are unchanged, not deleted.
    Returns ``[{"path", "status": added|modified|deleted, "diff", "added", "removed"}]``.
    """
    old, new = _as_map(old_files), _as_map(new_files)
    paths = sorted(set(new) | (set() if overlay else set(old)))
    out: List[Dict[str, str]] = []
    for p in paths:
        o, n = old.get(p), new.get(p)
        d = file_diff(p, o, n, context=context)
        if not d:
            continue
        status = "added" if o is None else ("deleted" if n is None else "modified")
        added = sum(1 for ln in d.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in d.splitlines() if ln.startswith("-") and not ln.startswith("---"))
        out.append({"path": p, "status": status, "diff": d, "added": added, "removed": removed})
    return out


def unified_patch(old_files: Optional[Iterable[Any]], new_files: Optional[Iterable[Any]],
                  overlay: bool = True, context: int = 3) -> str:
    """One multi-file patch string (``git apply`` compatible for text files)."""
    return "".join(d["diff"] for d in file_diffs(old_files, new_files, overlay=overlay, context=context))


# ---------------------------------------------------------------- test ids

_JS_TEST_RE = re.compile(r"""\b(?:test|it)(?:\.only|\.skip|\.todo)?\s*\(\s*(['"`])((?:\\.|(?!\1).)*)\1""")


def python_test_ids(path: str, content: str) -> List[str]:
    """pytest node ids (``file::test`` / ``file::Class::test``) found statically."""
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return []
    ids: List[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            ids.append(f"{path}::{node.name}")
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and sub.name.startswith("test"):
                    ids.append(f"{path}::{node.name}::{sub.name}")
    return ids


def js_test_ids(path: str, content: str) -> List[str]:
    """``file::name`` ids for ``test('name', ...)`` / ``it('name', ...)`` calls."""
    return [f"{path}::{m.group(2)}" for m in _JS_TEST_RE.finditer(content)]


def static_test_ids(test_files: Optional[Iterable[Any]], framework: str = "pytest") -> List[str]:
    ids: List[str] = []
    for path, content in sorted(_as_map(test_files).items()):
        if framework.startswith("node") or path.endswith((".js", ".mjs", ".cjs", ".ts")):
            ids.extend(js_test_ids(path, content))
        else:
            ids.extend(python_test_ids(path, content))
    return ids
