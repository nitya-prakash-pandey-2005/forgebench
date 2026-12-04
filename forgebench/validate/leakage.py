"""Leakage analysis: does the task give away its answer or its hidden tests?

Three static probes (plain text / AST, no execution):

* ``hidden_tests_in_workspace`` - a hidden test file shipped verbatim in the
  workspace, or a hidden test function whose (normalised) source appears in a
  workspace file. When FAIL_TO_PASS ids are known only those tests count:
  PASS_TO_PASS tests are existing tests and are *meant* to be visible.
* ``reference_lines_in_prompt`` - a substantive line the reference adds
  (not a signature / import / brace / short line) appears verbatim in the prompt.
* ``reference_in_workspace`` - the reference's change is already sitting in
  another workspace file (>= 3 substantive lines, >= 80 % of them in one file).

* ``vcs_metadata_in_workspace`` - a ``.git`` / ``.hg`` / ``.svn`` folder shipped in
  the workspace (history can contain the fix or the hidden tests).
* ``test_names_in_prompt`` - the identifier of a hidden FAIL_TO_PASS Python test
  (``test_*``) appears in the prompt. JS test titles are prose and a bug report
  legitimately paraphrases them, so they are not matched.
* ``test_snippets_in_prompt`` - a hidden ``assert`` line (>= 20 chars) of a
  FAIL_TO_PASS test is quoted verbatim in the prompt (expected value revealed).
  Reported as a WARNING by default (issue-style reports quote the failing
  assertion as their reproducer); gating with ``strict_prompt_asserts=True``.
  When FAIL_TO_PASS is unknown every hidden test counts.
"""
from __future__ import annotations

import ast
import re
from typing import Dict, Iterable, List, Optional, Sequence, Set

from forgebench.models import Task
from forgebench.validate import common, pysource

_TRIVIAL = re.compile(r"^(?:[\])}{(\[;,]+|else:?|try:|finally:|pass|break|continue|return;?|\}\s*else\s*\{|"
                      r"[\])}]+\s*[;,]?|\"\"\"|''')$")
_SIGNATURE = re.compile(r"^(?:async\s+def|def|class|function\*?|export\s+(?:default\s+)?function|import|from|"
                        r"export|module\.exports|const\s+\w+\s*=\s*require|@)\b")


VCS_DIRS = (".git", ".hg", ".svn")
LEAK_KINDS = ("hidden_tests_in_workspace", "reference_lines_in_prompt", "reference_in_workspace",
              "test_snippets_in_prompt", "test_names_in_prompt", "vcs_metadata_in_workspace")
WARN_KINDS = ("test_snippets_in_prompt",)
# `name: Type` / `name: Type = default` declarations: a feature prompt must state its API
_DECLARATION = re.compile(r"^[A-Za-z_]\w*\s*:\s*[\w\[\], .|]+(?:=\s*(?:None|True|False|-?[\d.]+|['\"][^'\"]*['\"]))?$")


def _norm_ws(text: str) -> str:
    return " ".join(text.split())


def substantive(line: str) -> bool:
    s = line.strip()
    if len(s) < 12 or _TRIVIAL.match(s) or _SIGNATURE.match(s) or _DECLARATION.match(s):
        return False
    if s.startswith(("#", "//", "/*", "*", '"""', "'''")):
        return False
    return True


def _py_test_functions(path: str, content: str) -> Dict[str, str]:
    """{nodeid: normalised source} of test functions in a pytest file."""
    tree = pysource.parse(content)
    if tree is None:
        return {}
    sm = pysource.SourceMap(content)
    out: Dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            out[f"{path}::{node.name}"] = _norm_ws(sm.text(*sm.span(node)))
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and sub.name.startswith("test"):
                    out[f"{path}::{node.name}::{sub.name}"] = _norm_ws(sm.text(*sm.span(sub)))
    return out


_JS_TEST = re.compile(r"""\b(?:test|it)(?:\.only|\.skip|\.todo)?\s*\(\s*(['"`])((?:\\.|(?!\1).)*)\1""")


def _js_test_functions(path: str, content: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    matches = list(_JS_TEST.finditer(content))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
        out[f"{path}::{m.group(2)}"] = _norm_ws(content[m.start():end])
    return out


def test_functions(task: Task) -> Dict[str, str]:
    """{test id: normalised source} for every hidden test (static view)."""
    out: Dict[str, str] = {}
    for blob in task.tests.files:
        p = common.norm(blob.path)
        if p.endswith(".py"):
            out.update(_py_test_functions(p, blob.content))
        elif p.endswith(common.JS_EXT):
            out.update(_js_test_functions(p, blob.content))
    return out


def _test_id_matches(static_id: str, ids: Iterable[str]) -> bool:
    name = static_id.split("::")[-1]
    for t in ids:
        if t == static_id or t.split("::")[-1].split("[")[0] == name or t.split("::")[-1].endswith(" > " + name):
            if t.split("::")[0] == static_id.split("::")[0] or "::" not in t:
                return True
    return False


def analyze(task: Task, fail_to_pass: Optional[Sequence[str]] = None,
            strict_prompt_asserts: bool = False) -> Dict[str, object]:
    """Static leakage probes. ``test_snippets_in_prompt`` only fails the check when
    ``strict_prompt_asserts`` is set (otherwise it is a reported warning: issue-style
    bug reports quote the failing assertion as their reproducer)."""
    ws = common.as_map(task.workspace)
    ws_norm = {p: _norm_ws(c) for p, c in ws.items()}
    hidden = common.as_map(task.tests.files)
    findings: Dict[str, List[str]] = {k: [] for k in LEAK_KINDS}
    f2p = list(fail_to_pass) if fail_to_pass else None

    # 1. hidden tests visible in the workspace
    funcs = test_functions(task)
    for path, content in hidden.items():
        if ws.get(path) == content:
            ids_here = [t for t in funcs if t.startswith(path + "::")]
            if f2p is None or any(_test_id_matches(t, f2p) for t in ids_here) or not ids_here:
                findings["hidden_tests_in_workspace"].append(f"{path} (identical file in workspace)")
    for tid, src in funcs.items():
        if f2p is not None and not _test_id_matches(tid, f2p):
            continue
        if len(src) < 40:
            continue
        for p, text in ws_norm.items():
            if src in text and not any(tid.startswith(x.split(" ")[0] + "::") for x in findings["hidden_tests_in_workspace"]):
                findings["hidden_tests_in_workspace"].append(f"{tid} (found in {p})")
                break

    # 2. reference fix lines in the prompt
    prompt = _norm_ws(task.prompt or "")
    for path, old in common.changed_source_files(task).items():
        new = common.as_map(task.reference_solution)[path]
        old_lines = {_norm_ws(x) for x in (old or "").splitlines()}
        for line in pysource.added_lines(old, new):
            n = _norm_ws(line)
            if substantive(line) and n not in old_lines and n in prompt:
                findings["reference_lines_in_prompt"].append(f"{path}: `{n}`")

    # 3. reference change already present in another workspace file
    for path, old in common.changed_source_files(task).items():
        new = common.as_map(task.reference_solution)[path]
        old_lines = {_norm_ws(x) for x in (old or "").splitlines()}
        lines = [_norm_ws(x) for x in pysource.added_lines(old, new) if substantive(x)]
        lines = [x for x in lines if x not in old_lines]
        if len(lines) < 3:
            continue
        for p, content in ws.items():
            if p == path:
                continue
            have = {_norm_ws(x) for x in content.splitlines()}
            hit = sum(1 for x in lines if x in have)
            if hit / len(lines) >= 0.8:
                findings["reference_in_workspace"].append(f"{path} change found in {p} ({hit}/{len(lines)} lines)")

    # 4. hidden assertions of fail-to-pass tests quoted in the prompt
    f2p_funcs = {tid: src for tid, src in funcs.items() if f2p is None or _test_id_matches(tid, f2p)}
    for path, content in hidden.items():
        for line in content.splitlines():
            s = line.strip()
            n = _norm_ws(s)
            if not (s.startswith(("assert ", "assert.", "assert(", "expect(")) and len(s) >= 20 and n in prompt):
                continue
            if f2p is not None and not any(tid.startswith(path + "::") and n in src for tid, src in f2p_funcs.items()):
                continue
            findings["test_snippets_in_prompt"].append(f"{path}: `{n}`")

    # 5. hidden (fail-to-pass) test names in the prompt
    raw_prompt = task.prompt or ""
    for tid in sorted(f2p_funcs):
        name = tid.split("::")[-1]
        if not tid.split("::")[0].endswith(".py"):
            continue  # JS titles are prose ("finds x at index 0"): a bug description legitimately overlaps
        if len(name) >= 8 and re.search(r"(?<![A-Za-z0-9_])" + re.escape(name) + r"(?![A-Za-z0-9_])", raw_prompt):
            findings["test_names_in_prompt"].append(tid)

    # 6. version-control metadata shipped in the workspace
    vcs = sorted({"/".join(p.split("/")[: i + 1]) for p in ws for i, part in enumerate(p.split("/")[:-1])
                  if part in VCS_DIRS})
    findings["vcs_metadata_in_workspace"] = vcs

    gating = [k for k in LEAK_KINDS if strict_prompt_asserts or k not in WARN_KINDS]
    leaks = [x for k in gating for x in findings[k]]
    warnings = [x for k in LEAK_KINDS if k not in gating for x in findings[k]]
    return {"ok": not leaks, "findings": findings, "f2p_aware": f2p is not None, "gating": gating,
            "warnings": warnings}


def describe(result: Dict[str, object]) -> List[str]:
    """Human-readable rejection reasons for a leakage result."""
    f = result.get("findings", {}) or {}
    out: List[str] = []
    for item in f.get("hidden_tests_in_workspace", []):
        out.append(f"leakage: hidden test visible in the workspace: {item}")
    for item in f.get("reference_lines_in_prompt", []):
        out.append(f"leakage: reference fix line appears verbatim in the prompt: {item}")
    for item in f.get("reference_in_workspace", []):
        out.append(f"leakage: reference solution already present in the workspace: {item}")
    gating = result.get("gating") or LEAK_KINDS
    for item in (f.get("test_snippets_in_prompt", []) if "test_snippets_in_prompt" in gating else []):
        out.append(f"leakage: hidden assertion quoted in the prompt: {item}")
    for item in f.get("test_names_in_prompt", []):
        out.append(f"leakage: hidden test name appears in the prompt: {item}")
    for item in f.get("vcs_metadata_in_workspace", []):
        out.append(f"leakage: version-control metadata in the workspace: {item}")
    return out


def unused(_: Set[str]) -> None:  # pragma: no cover - keeps linters quiet about typing imports
    return None
