"""Runtime glue shared by R5 (variation + calibration).

Prefers R4's sandbox (`forgebench.sandbox.runner.SubprocessRunner` and
`forgebench.sandbox.runner.overlay`). When that module is not importable this file
provides a MINIMAL FALLBACK runner. The fallback is NOT a security sandbox: it gives
a fresh temp dir, a timeout and a scrubbed environment, nothing more.
"""
from __future__ import annotations

import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, Iterable, List, Optional, Sequence

from forgebench.models import FileBlob, RunResult, Task

# ----------------------------------------------------------------- overlay


def _local_overlay(workspace: List[FileBlob], patch: List[FileBlob]) -> List[FileBlob]:
    """Patch files replace same-path workspace files; new paths are appended."""
    out: Dict[str, FileBlob] = {}
    for b in workspace:
        out[_norm(b.path)] = FileBlob(_norm(b.path), b.content)
    for b in patch or []:
        out[_norm(b.path)] = FileBlob(_norm(b.path), b.content)
    return list(out.values())


def get_overlay() -> Callable[[List[FileBlob], List[FileBlob]], List[FileBlob]]:
    try:  # R4 contract
        from forgebench.sandbox.runner import overlay  # type: ignore

        return overlay
    except Exception:
        return _local_overlay


def overlay(workspace: List[FileBlob], patch: List[FileBlob]) -> List[FileBlob]:
    return get_overlay()(workspace, patch)


def _norm(p: str) -> str:
    p = p.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return posixpath.normpath(p)


# ----------------------------------------------------------------- runner

_PYTEST_COUNTS = re.compile(r"(\d+) (passed|failed|error|errors)\b")
_NODE_COUNTS = re.compile(r"^\s*(?:#|ℹ)\s*(pass|fail)\s+(\d+)\s*$", re.M)


def parse_counts(stdout: str) -> tuple:
    passed = failed = 0
    for n, kind in _PYTEST_COUNTS.findall(stdout or ""):
        if kind == "passed":
            passed = int(n)
        else:
            failed += int(n)
    for kind, n in _NODE_COUNTS.findall(stdout or ""):
        if kind == "pass":
            passed = int(n)
        else:
            failed = int(n)
    return passed, failed


class FallbackSubprocessRunner:
    """FALLBACK (R5): used only when forgebench.sandbox.runner is unavailable.

    Temp dir + timeout + scrubbed env. Not isolation-grade; R4's runner replaces it.
    """

    name = "fallback-subprocess"

    def run(self, files: List[FileBlob], command: List[str], timeout_s: int) -> RunResult:
        tmp = tempfile.mkdtemp(prefix="fb_r5_")
        start = time.perf_counter()
        try:
            for b in files:
                dest = os.path.join(tmp, *_norm(b.path).split("/"))
                os.makedirs(os.path.dirname(dest) or tmp, exist_ok=True)
                with open(dest, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(b.content)
            cmd = list(command)
            if cmd and cmd[0] in ("python", "python3", "py"):
                cmd[0] = sys.executable
            elif cmd and cmd[0] == "node":
                cmd[0] = shutil.which("node") or "node"
            env = {k: v for k, v in os.environ.items()
                   if k.upper() in ("PATH", "SYSTEMROOT", "SYSTEMDRIVE", "TEMP", "TMP", "HOME",
                                    "USERPROFILE", "COMSPEC", "PATHEXT", "WINDIR", "LANG", "LC_ALL")}
            env.update({"PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0",
                        "PYTHONIOENCODING": "utf-8", "PYTEST_ADDOPTS": "-p no:cacheprovider",
                        "NODE_NO_WARNINGS": "1", "NO_COLOR": "1"})
            try:
                proc = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True,
                                      encoding="utf-8", errors="replace", timeout=timeout_s, env=env)
            except subprocess.TimeoutExpired as e:
                out = e.stdout if isinstance(e.stdout, str) else (e.stdout or b"").decode("utf-8", "replace")
                return RunResult(passed=False, exit_code=-1, duration_s=time.perf_counter() - start,
                                 stdout=out[-20000:], stderr="timeout", timed_out=True)
            except FileNotFoundError as e:
                return RunResult(passed=False, exit_code=-2, duration_s=time.perf_counter() - start,
                                 stderr=f"command not found: {e}")
            tp, tf = parse_counts(proc.stdout)
            return RunResult(passed=proc.returncode == 0, exit_code=proc.returncode,
                             duration_s=time.perf_counter() - start, stdout=proc.stdout[-20000:],
                             stderr=proc.stderr[-20000:], tests_passed=tp, tests_failed=tf)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def default_runner():
    """R4's SubprocessRunner if importable, else the FALLBACK runner."""
    try:
        from forgebench.sandbox.runner import SubprocessRunner  # type: ignore

        return SubprocessRunner()
    except Exception:
        return FallbackSubprocessRunner()


def run_many(runner, jobs: Sequence[tuple], workers: int = 0) -> List[RunResult]:
    """Run (files, command, timeout) jobs concurrently, results in input order."""
    if not jobs:
        return []
    workers = workers or min(8, (os.cpu_count() or 2))
    if len(jobs) == 1 or workers <= 1:
        return [runner.run(f, c, t) for f, c, t in jobs]
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(lambda j: runner.run(j[0], j[1], j[2]), jobs))


# ----------------------------------------------------------------- task helpers

TEST_DIRS = {"tests", "test", "__tests__", "spec"}


def is_test_path(path: str) -> bool:
    p = _norm(path)
    base = posixpath.basename(p)
    if base == "conftest.py":
        return True
    if base.startswith("test_") or base.endswith("_test.py") or base.startswith("test-"):
        return True
    if re.search(r"\.(test|spec)\.[cm]?js$", base):
        return True
    parts = p.split("/")[:-1]
    return any(part in TEST_DIRS for part in parts)


def source_files(task: Task, lang_ext: Optional[str] = None, include_reference: bool = True) -> Dict[str, str]:
    """Non-test source files of the workspace (reference overlay applied if asked)."""
    files = overlay(task.workspace, task.reference_solution) if include_reference else list(task.workspace)
    ext = lang_ext or (".js" if task.language.value == "javascript" else ".py")
    return {_norm(b.path): b.content for b in files if b.path.endswith(ext) and not is_test_path(b.path)}


def as_map(blobs: Iterable[FileBlob]) -> Dict[str, str]:
    return {_norm(b.path): b.content for b in blobs}


def hidden_test_run(runner, task: Task, patch: List[FileBlob], timeout_s: Optional[int] = None) -> RunResult:
    files = overlay(overlay(task.workspace, patch), task.tests.files)
    return runner.run(files, list(task.tests.command), int(timeout_s or task.tests.timeout_s))


def quick_validity(runner, task: Task) -> tuple:
    """(valid, reasons): reference passes hidden tests and untouched workspace fails."""
    jobs = [
        (overlay(overlay(task.workspace, task.reference_solution), task.tests.files),
         list(task.tests.command), int(task.tests.timeout_s)),
        (overlay(task.workspace, task.tests.files), list(task.tests.command), int(task.tests.timeout_s)),
    ]
    ref, orig = run_many(runner, jobs, workers=2)
    reasons = []
    if not ref.passed:
        reasons.append("reference fails hidden tests: " + (ref.stdout or ref.stderr)[-400:])
    if orig.passed:
        reasons.append("untouched workspace already passes hidden tests")
    return (ref.passed and not orig.passed), reasons
