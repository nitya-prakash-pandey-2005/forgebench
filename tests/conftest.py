"""Shared pytest fixtures for the ForgeBench test-suite (owned by R7 QA).

Golden fixtures
---------------
`tests/fixtures/*.json` hold hand-written `Task` objects (see
`tests/fixtures/build_golden.py`). Load them in any module's tests with the
fixtures below, e.g.::

    def test_something(bugfix_task, any_runner):
        ...

Fixtures provided:
    golden_tasks        dict name -> Task for every golden fixture
    bugfix_task         valid Python bug-fix (strong tests)
    feature_task        valid Python feature task
    invalid_task        invalid: untouched workspace already passes
    flaky_task          invalid: coin-flip hidden test
    weak_task           valid bug-fix with a single weak test (low mutation score)
    js_task             valid JavaScript bug-fix (node --test)
    tmp_run_dir         empty run folder (like out/runs/<ts>/) inside tmp_path
    local_runner        tiny reference runner from this file (no R4 dependency)
    real_runner         forgebench.sandbox.runner.SubprocessRunner() (skips if absent)
    any_runner          SubprocessRunner if importable, otherwise local_runner
    scripted_runner_cls ScriptedRunner class: deterministic fake Runner for unit tests

Helpers importable as plain functions: `load_golden(name)`, `overlay_files(ws, patch)`.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from forgebench.models import FileBlob, RunResult, Task  # noqa: E402

GOLDEN_NAMES = [
    "bugfix_valid",
    "feature_valid",
    "invalid_original_passes",
    "flaky",
    "weak_tests",
    "js_bugfix_valid",
]
PY_GOLDEN = [n for n in GOLDEN_NAMES if n != "js_bugfix_valid"]
HAS_NODE = shutil.which("node") is not None


def load_golden(name: str) -> Task:
    data = json.loads((FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8"))
    return Task.from_dict(data)


def golden_meta(task: Task) -> Dict:
    return dict(task.metadata.get("golden", {}))


def overlay_files(workspace: List[FileBlob], patch: List[FileBlob]) -> List[FileBlob]:
    """Reference semantics for overlay: patch replaces same path, new paths appended."""
    out: Dict[str, FileBlob] = {b.path: FileBlob(b.path, b.content) for b in workspace}
    for b in patch:
        out[b.path] = FileBlob(b.path, b.content)
    return list(out.values())


def files_for(task: Task, patch: Optional[List[FileBlob]] = None) -> List[FileBlob]:
    files = overlay_files(task.workspace, patch or [])
    return overlay_files(files, task.tests.files)


# --------------------------------------------------------------- local runner
class LocalRunner:
    """Minimal, dependency-free Runner used to self-check fixtures.

    Not a security sandbox. It maps a leading "python" to sys.executable so the
    venv interpreter (which has pytest) is used.
    """

    name = "local-test-runner"

    def run(self, files: List[FileBlob], command: List[str], timeout_s: int) -> RunResult:
        work = Path(tempfile.mkdtemp(prefix="fb_qa_"))
        try:
            for b in files:
                p = (work / b.path).resolve()
                if work.resolve() not in p.parents:
                    raise ValueError(f"unsafe path {b.path!r}")
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(b.content, encoding="utf-8")
            cmd = list(command)
            if cmd and cmd[0] in ("python", "python3"):
                cmd[0] = sys.executable
            env = {k: v for k, v in os.environ.items()
                   if k.upper() in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "PATHEXT", "COMSPEC", "HOME", "USERPROFILE")}
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            t0 = time.time()
            try:
                p = subprocess.run(cmd, cwd=work, capture_output=True, text=True,
                                   timeout=timeout_s, env=env)
                return RunResult(passed=p.returncode == 0, exit_code=p.returncode,
                                 duration_s=time.time() - t0, stdout=p.stdout, stderr=p.stderr)
            except subprocess.TimeoutExpired:
                return RunResult(passed=False, exit_code=-1, duration_s=time.time() - t0,
                                 timed_out=True)
        finally:
            shutil.rmtree(work, ignore_errors=True)


# ------------------------------------------------------------ scripted runner
class ScriptedRunner:
    """Deterministic fake Runner.

    Classifies each run of `task` by file content:
      "reference" -> files contain the task's reference_solution content
      "original"  -> files contain the untouched workspace content
      "other"     -> anything else (e.g. a mutant, a solver patch)
    and returns the next scripted outcome for that class (cycling).

    Example: ScriptedRunner(task, reference=[True, False], original=[False])
    makes the reference alternate pass/fail -> any Validator must flag it flaky.
    """

    name = "scripted"

    def __init__(self, task: Task, reference=(True,), original=(False,), other=(False,)):
        self.task = task
        self.script = {"reference": list(reference), "original": list(original), "other": list(other)}
        self.calls: List[str] = []

    def classify(self, files: List[FileBlob]) -> str:
        by_path = {b.path: b.content for b in files}
        ref = {b.path: b.content for b in self.task.reference_solution}
        ws = {b.path: b.content for b in self.task.workspace}
        if ref and all(by_path.get(p) == c for p, c in ref.items()):
            return "reference"
        if all(by_path.get(p) == c for p, c in ws.items() if p in ref or not ref):
            return "original"
        return "other"

    def run(self, files: List[FileBlob], command: List[str], timeout_s: int) -> RunResult:
        kind = self.classify(files)
        seq = self.script[kind]
        n = sum(1 for c in self.calls if c == kind)
        self.calls.append(kind)
        ok = bool(seq[n % len(seq)])
        return RunResult(passed=ok, exit_code=0 if ok else 1, duration_s=0.01,
                         stdout="scripted", tests_passed=1 if ok else 0, tests_failed=0 if ok else 1)


# ------------------------------------------------------------------- fixtures
@pytest.fixture(scope="session")
def golden_tasks() -> Dict[str, Task]:
    return {n: load_golden(n) for n in GOLDEN_NAMES}


@pytest.fixture
def bugfix_task() -> Task:
    return load_golden("bugfix_valid")


@pytest.fixture
def feature_task() -> Task:
    return load_golden("feature_valid")


@pytest.fixture
def invalid_task() -> Task:
    return load_golden("invalid_original_passes")


@pytest.fixture
def flaky_task() -> Task:
    return load_golden("flaky")


@pytest.fixture
def weak_task() -> Task:
    return load_golden("weak_tests")


@pytest.fixture
def js_task() -> Task:
    if not HAS_NODE:
        pytest.skip("node not on PATH")
    return load_golden("js_bugfix_valid")


@pytest.fixture
def tmp_run_dir(tmp_path) -> Path:
    d = tmp_path / "runs" / "20261126-000000"
    d.mkdir(parents=True)
    return d


@pytest.fixture(scope="session")
def local_runner() -> LocalRunner:
    return LocalRunner()


@pytest.fixture(scope="session")
def real_runner():
    mod = pytest.importorskip("forgebench.sandbox.runner", reason="R4 forgebench/sandbox/runner.py not present yet")
    cls = getattr(mod, "SubprocessRunner", None)
    if cls is None:
        pytest.fail("forgebench.sandbox.runner has no SubprocessRunner (SPEC interface)")
    return cls()


@pytest.fixture(scope="session")
def any_runner(local_runner):
    try:
        from forgebench.sandbox.runner import SubprocessRunner  # type: ignore
        return SubprocessRunner()
    except Exception:
        return local_runner


@pytest.fixture(scope="session")
def scripted_runner_cls() -> Callable[..., ScriptedRunner]:
    return ScriptedRunner
