"""Small helpers shared by the proof-gate modules (validator, mutation, amplify, certificate)."""
from __future__ import annotations

import hashlib
import inspect
import json
import posixpath
import random
import re
import threading
import weakref
from typing import Any, Dict, Iterable, List, Optional, Sequence

from forgebench.models import FileBlob, RunResult, Task
from forgebench.sandbox.runner import _pytest_index, detect_framework, overlay  # noqa: F401

PY_EXT = (".py",)
JS_EXT = (".js", ".mjs", ".cjs")
TEST_DIRS = {"tests", "test", "__tests__", "spec", "testing"}


def norm(path: str) -> str:
    p = str(path).replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return posixpath.normpath(p)


def as_map(blobs: Iterable[FileBlob]) -> Dict[str, str]:
    return {norm(b.path): b.content for b in blobs or []}


def is_test_path(path: str) -> bool:
    p = norm(path)
    base = posixpath.basename(p)
    if base == "conftest.py" or base.startswith(("test_", "test-")) or base.endswith("_test.py"):
        return True
    if re.search(r"\.(test|spec)\.[cm]?[jt]s$", base) or base.startswith("test.") or base.endswith(("-test.js", "_test.js")):
        return True
    return any(part in TEST_DIRS for part in p.split("/")[:-1])


def is_js(task: Task) -> bool:
    return getattr(task.language, "value", task.language) == "javascript"


def source_ext(task: Task) -> tuple:
    return JS_EXT if is_js(task) else PY_EXT


def framework_of(task: Task) -> str:
    fw = (task.tests.framework or "").lower()
    if fw.startswith("node") or is_js(task):
        return "node"
    return "pytest"


def reference_files(task: Task) -> List[FileBlob]:
    """workspace + reference_solution (overlay), WITHOUT hidden tests."""
    return overlay(task.workspace, task.reference_solution)


def run_files(task: Task, patch: Optional[Sequence[FileBlob]] = None) -> List[FileBlob]:
    """workspace + patch + hidden tests (hidden tests win, exactly like grading)."""
    return overlay(overlay(task.workspace, list(patch or [])), task.tests.files)


def changed_source_files(task: Task) -> Dict[str, Optional[str]]:
    """{path: workspace content or None} for every non-test source file the reference changes."""
    ws = as_map(task.workspace)
    out: Dict[str, Optional[str]] = {}
    for blob in task.reference_solution:
        p = norm(blob.path)
        if not p.endswith(source_ext(task)) or is_test_path(p):
            continue
        if ws.get(p) != blob.content:
            out[p] = ws.get(p)
    return dict(sorted(out.items()))


def canonical_files(blobs: Iterable[FileBlob]) -> str:
    return json.dumps(sorted([[norm(b.path), b.content] for b in blobs or []]), ensure_ascii=False,
                      separators=(",", ":"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def task_fingerprint(task: Task) -> str:
    payload = json.dumps({
        "workspace": canonical_files(task.workspace),
        "reference": canonical_files(task.reference_solution),
        "tests": canonical_files(task.tests.files),
        "command": list(task.tests.command), "framework": task.tests.framework,
        "language": getattr(task.language, "value", task.language),
    }, sort_keys=True)
    return sha256_text(payload)


def seed_for(task: Task, salt: str = "") -> int:
    """Deterministic RNG seed from the task id (falls back to content when the id is empty)."""
    key = (task.task_id or task_fingerprint(task)) + "|" + salt
    return int(hashlib.sha256(key.encode("utf-8")).hexdigest()[:16], 16)


def rng_for(task: Task, salt: str = "") -> random.Random:
    return random.Random(seed_for(task, salt))


def code_seed(task: Task, salt: str = "") -> int:
    """Seed from the task's CODE only (workspace + reference, not tests / id).

    Used for mutant sampling so that a task whose hidden tests were amplified
    (new task id, same code) is scored against exactly the same mutants.
    """
    key = canonical_files(task.workspace) + "|" + canonical_files(task.reference_solution) + "|" + salt
    return int(hashlib.sha256(key.encode("utf-8")).hexdigest()[:16], 16)


def code_rng(task: Task, salt: str = "") -> random.Random:
    return random.Random(code_seed(task, salt))


def pytest_args(command: Sequence[str]) -> Optional[List[str]]:
    """Arguments after the pytest token of ``command`` (None if it does not run pytest directly)."""
    cmd = [str(c) for c in command or []]
    idx = _pytest_index(cmd)
    return None if idx is None else cmd[idx + 1:]


def supports_env(runner: Any) -> bool:
    """True if ``runner.run`` accepts an ``env=`` override (ForgeBench runners do)."""
    try:
        sig = inspect.signature(runner.run)
    except (TypeError, ValueError):
        return False
    return "env" in sig.parameters or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())


def run(runner: Any, files: List[FileBlob], command: Sequence[str], timeout_s: float,
        env: Optional[Dict[str, str]] = None) -> RunResult:
    """``runner.run`` with an optional env override when the runner supports it."""
    timeout = max(1, int(round(timeout_s)))
    if env and supports_env(runner):
        return runner.run(files, list(command), timeout, env=env)
    return runner.run(files, list(command), timeout)


def runner_label(runner: Any) -> Dict[str, Any]:
    desc = getattr(runner, "describe", None)
    if callable(desc):
        try:
            d = desc()
            if isinstance(d, dict):
                return {str(k): (v if isinstance(v, (str, int, float, bool)) or v is None else str(v))
                        for k, v in d.items()}
        except Exception:  # noqa: BLE001
            pass
    return {"runner": str(getattr(runner, "name", type(runner).__name__)), "class": type(runner).__name__}


# ------------------------------------------------------------- runtime versions

_RUNTIME_CACHE: "weakref.WeakKeyDictionary[Any, Dict[str, str]]" = weakref.WeakKeyDictionary()
_RUNTIME_FALLBACK: Dict[int, Dict[str, str]] = {}
_RUNTIME_LOCK = threading.Lock()

_PY_PROBE = ("import json, platform, sys\n"
             "try:\n    import pytest; pv = pytest.__version__\nexcept Exception:\n    pv = None\n"
             "print('FBRT ' + json.dumps({'python': platform.python_version(), "
             "'implementation': platform.python_implementation(), 'platform': sys.platform, 'pytest': pv}))\n")


def runtime_info(runner: Any, need_node: bool = False) -> Dict[str, str]:
    """Interpreter versions INSIDE the sandbox (python, pytest, node), cached per runner."""
    with _RUNTIME_LOCK:
        try:
            cached = _RUNTIME_CACHE.get(runner)
        except TypeError:
            cached = _RUNTIME_FALLBACK.get(id(runner))
    if cached is not None and (not need_node or "node" in cached):
        return dict(cached)
    info: Dict[str, str] = dict(cached or {})
    if "python" not in info:
        try:
            res = run(runner, [FileBlob(".forgebench/runtime_probe.py", _PY_PROBE)],
                      ["python", ".forgebench/runtime_probe.py"], 60)
            m = re.search(r"FBRT (\{.*\})", res.stdout or "")
            if m:
                info.update({k: str(v) for k, v in json.loads(m.group(1)).items() if v is not None})
        except Exception:  # noqa: BLE001
            pass
        info.setdefault("python", "unknown")
    if need_node and "node" not in info:
        try:
            res = run(runner, [FileBlob(".forgebench/node_probe.js", "console.log('FBNODE ' + process.version);\n")],
                      ["node", ".forgebench/node_probe.js"], 60)
            m = re.search(r"FBNODE (v[\d.]+)", res.stdout or "")
            info["node"] = m.group(1) if m else "unknown"
        except Exception:  # noqa: BLE001
            info["node"] = "unknown"
    with _RUNTIME_LOCK:
        try:
            _RUNTIME_CACHE[runner] = dict(info)
        except TypeError:
            _RUNTIME_FALLBACK[id(runner)] = dict(info)
    return info


def match_test_ids(declared: str, actual: Iterable[str]) -> List[str]:
    """Actual test ids that a declared id refers to (exact, ``::name`` suffix, bare name, params)."""
    d = str(declared).strip()
    if not d:
        return []
    acts = list(actual)
    if d in acts:
        return [d]
    d_norm = d.replace("\\", "/")
    out = []
    d_name = d_norm.split("::")[-1]
    d_file = d_norm.split("::")[0] if "::" in d_norm else None
    for a in acts:
        a_name = a.split("::")[-1]
        a_file = a.split("::")[0] if "::" in a else None
        base = a_name.split("[")[0]
        names_match = a_name == d_name or base == d_name or a_name.split(" > ")[-1] == d_name
        if not names_match:
            continue
        if d_file and a_file and not (a_file == d_file or a_file.endswith("/" + d_file) or d_file.endswith("/" + a_file)):
            continue
        out.append(a)
    return out
