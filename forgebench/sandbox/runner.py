"""Local subprocess sandbox for ForgeBench.

`SubprocessRunner` materialises a list of `FileBlob`s into a fresh temporary
directory, runs a test command there with a hard timeout and an isolated,
whitelisted environment, kills the whole process tree on timeout (Windows Job
Object + taskkill, POSIX process group), truncates huge outputs and always
cleans up. On top of that it:

* asks the test framework for a machine-readable report written OUTSIDE the
  workspace (pytest ``--junitxml``, node:test ``--test-reporter=junit``), parses it
  and attaches per-test outcomes to the RunResult
  (read them with ``forgebench.sandbox.results.per_test_outcomes``);
* pins pytest's rootdir to the workspace (and drops a guard ``pytest.ini`` one
  level up), so stray config files in temp-dir ancestors can never change
  collection or node ids;
* blocks outbound network for every Python process in the run (best effort,
  ``sitecustomize`` guard, see ``_netguard.py``);
* accepts a per-run ``env`` override (e.g. ``{"PYTHONHASHSEED": "1"}`` for
  flakiness probes).

It is the always-available, offline sandbox. `DockerRunner` (docker_runner.py)
is the stronger-isolation upgrade and reuses the helpers defined here.
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from forgebench.models import FileBlob, RunResult
from forgebench.sandbox import results as _results

__all__ = [
    "overlay",
    "normalize_path",
    "materialise",
    "parse_test_counts",
    "truncate_output",
    "kill_process_tree",
    "rmtree_robust",
    "detect_framework",
    "instrument_command",
    "netguard_source",
    "SandboxPathError",
    "SubprocessRunner",
]

IS_WINDOWS = os.name == "nt"
DEFAULT_MAX_OUTPUT_CHARS = 20_000
PYTHON_ALIASES = {"python", "python3", "python.exe", "python3.exe", "py"}
JUNIT_NAME = "fb_junit.xml"
GUARD_INI = "[pytest]\n# ForgeBench guard: stops pytest from picking up config files above the sandbox.\n"


class SandboxPathError(ValueError):
    """A FileBlob path tries to escape the sandbox (absolute path, '..', drive)."""


# ----------------------------------------------------------------- file helpers

def normalize_path(path: str) -> str:
    """Return a clean POSIX relative path, or raise SandboxPathError.

    Rejects absolute paths, Windows drive letters, UNC paths, empty paths and any
    '..' component, so a malicious task cannot write outside its sandbox.
    """
    if path is None:
        raise SandboxPathError("empty path")
    p = str(path).replace("\\", "/").strip()
    while p.startswith("./"):
        p = p[2:]
    if not p or p in (".", "/"):
        raise SandboxPathError(f"empty path: {path!r}")
    if p.startswith("/") or re.match(r"^[A-Za-z]:", p) or p.startswith("//"):
        raise SandboxPathError(f"absolute path not allowed: {path!r}")
    parts = [seg for seg in p.split("/") if seg not in ("", ".")]
    if any(seg == ".." for seg in parts):
        raise SandboxPathError(f"path escapes sandbox: {path!r}")
    if not parts:
        raise SandboxPathError(f"empty path: {path!r}")
    return "/".join(parts)


def _safe_norm(path: str) -> str:
    try:
        return normalize_path(path)
    except SandboxPathError:
        return str(path)


def overlay(workspace: Sequence[FileBlob], patch: Sequence[FileBlob]) -> List[FileBlob]:
    """Overlay `patch` on `workspace`: same path replaces, new path is added.

    Order is stable: workspace order first (with replaced content in place), then
    new files in patch order. Inputs are never mutated; new FileBlob objects are
    returned. Paths are compared after normalisation ('./a.py' == 'a.py').
    """
    out: Dict[str, FileBlob] = {}
    for blob in workspace or []:
        key = _safe_norm(blob.path)
        out[key] = FileBlob(path=blob.path, content=blob.content)
    for blob in patch or []:
        key = _safe_norm(blob.path)
        if key in out:
            out[key] = FileBlob(path=out[key].path, content=blob.content)
        else:
            out[key] = FileBlob(path=blob.path, content=blob.content)
    return list(out.values())


def materialise(files: Iterable[FileBlob], root: str) -> List[str]:
    """Write files under `root` (byte-exact, UTF-8, no newline translation)."""
    written: List[str] = []
    root_abs = os.path.abspath(root)
    for blob in files:
        rel = normalize_path(blob.path)
        dest = os.path.abspath(os.path.join(root_abs, *rel.split("/")))
        if os.path.commonpath([root_abs, dest]) != root_abs:  # belt and braces
            raise SandboxPathError(f"path escapes sandbox: {blob.path!r}")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8", newline="") as fh:
            fh.write(blob.content if blob.content is not None else "")
        written.append(rel)
    return written


def _on_rm_error(func, path, _exc):  # pragma: no cover - platform dependent
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
        func(path)
    except OSError:
        pass


def rmtree_robust(path: str, attempts: int = 5) -> bool:
    """Remove a directory tree, retrying (Windows may hold handles briefly)."""
    for i in range(attempts):
        if not os.path.exists(path):
            return True
        try:
            if sys.version_info >= (3, 12):
                shutil.rmtree(path, onexc=_on_rm_error)
            else:  # pragma: no cover
                shutil.rmtree(path, onerror=_on_rm_error)
        except OSError:
            pass
        if not os.path.exists(path):
            return True
        time.sleep(0.05 * (2 ** i))
    shutil.rmtree(path, ignore_errors=True)
    return not os.path.exists(path)


# ------------------------------------------------------------- output helpers

_PYTEST_COUNT_RE = re.compile(
    r"(\d+)\s+(passed|failed|errors?|xfailed|xpassed|skipped|deselected|warnings?|rerun)\b"
)
_PYTEST_SUMMARY_RE = re.compile(r"\bin\s+[\d.]+s\b|no tests ran")
_UNITTEST_RAN_RE = re.compile(r"^Ran (\d+) tests? in", re.M)
_UNITTEST_FAILED_RE = re.compile(r"^FAILED \(([^)]*)\)", re.M)
_NODE_RE = re.compile(r"^\s*(?:#|ℹ|i)\s*(pass|fail|cancelled)\s+(\d+)\s*$", re.M)


def parse_test_counts(output: str) -> Tuple[int, int]:
    """Parse (tests_passed, tests_failed) from pytest / unittest / node:test output.

    tests_failed counts failures + errors (+ xpassed under strict runs is ignored).
    Returns (0, 0) when no recognisable summary is found.
    """
    if not output:
        return 0, 0
    lines = output.splitlines()
    # pytest: the final summary line, e.g. "2 failed, 3 passed, 1 error in 0.12s"
    for line in reversed(lines[-200:]):
        if not _PYTEST_SUMMARY_RE.search(line):
            continue
        counts = {}
        for num, word in _PYTEST_COUNT_RE.findall(line):
            word = {"error": "errors", "warning": "warnings"}.get(word, word)
            counts[word] = counts.get(word, 0) + int(num)
        if counts or "no tests ran" in line:
            passed = counts.get("passed", 0)
            failed = counts.get("failed", 0) + counts.get("errors", 0)
            return passed, failed
    # unittest: "Ran 5 tests in 0.001s" + "OK" / "FAILED (failures=1, errors=1)"
    ran = _UNITTEST_RAN_RE.findall(output)
    if ran:
        total = int(ran[-1])
        failed = 0
        m = _UNITTEST_FAILED_RE.findall(output)
        if m:
            for part in m[-1].split(","):
                k, _, v = part.strip().partition("=")
                if k in ("failures", "errors", "unexpectedSuccesses") and v.isdigit():
                    failed += int(v)
        return max(total - failed, 0), failed
    # node:test (tap "# pass 3" / spec "i pass 3")
    node = _NODE_RE.findall(output)
    if node:
        vals: Dict[str, int] = {}
        for word, num in node:
            vals[word] = int(num)
        return vals.get("pass", 0), vals.get("fail", 0) + vals.get("cancelled", 0)
    return 0, 0


def truncate_output(text: str, limit: int = DEFAULT_MAX_OUTPUT_CHARS) -> str:
    """Keep head (1/4) and tail (3/4) of long output; the tail holds the summary."""
    if limit <= 0 or text is None or len(text) <= limit:
        return text or ""
    head = limit // 4
    tail = limit - head
    dropped = len(text) - head - tail
    return f"{text[:head]}\n... [forgebench: truncated {dropped} chars] ...\n{text[-tail:]}"


def _read_capped(path: str, limit: int) -> str:
    """Read a captured output file without loading gigabytes into memory."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return ""
    byte_cap = max(limit, 1) * 4 + 1024          # UTF-8 worst case + slack
    with open(path, "rb") as fh:
        if limit <= 0 or size <= byte_cap:
            return truncate_output(fh.read().decode("utf-8", errors="replace"), limit)
        head_b = fh.read(limit)                  # >= limit//4 chars
        fh.seek(size - limit * 2)
        tail_b = fh.read()
    head = head_b.decode("utf-8", errors="replace")[: limit // 4]
    tail = tail_b.decode("utf-8", errors="replace")[-(limit - limit // 4):]
    return f"{head}\n... [forgebench: output was {size} bytes, truncated] ...\n{tail}"


# ------------------------------------------------------------ process helpers

def kill_process_tree(proc: subprocess.Popen) -> None:
    """Kill `proc` and every descendant. Safe to call on an exited process.

    Windows: taskkill /F /T (walks the tree by parent PID). POSIX: SIGKILL to the
    process group (the child leads a new session). `_ProcessGuard` adds a
    Windows Job Object on top so orphans whose parent already died are killed too.
    """
    try:
        if IS_WINDOWS:
            # /T walks the tree by parent PID, /F forces termination.
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)  # leader started a new session
            except (ProcessLookupError, PermissionError):
                pass
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:  # pragma: no cover - extremely unlikely
        pass


if IS_WINDOWS:  # ---------------------------------------------- Windows Job Object
    import ctypes
    from ctypes import wintypes

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD)]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    _JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    _JobObjectExtendedLimitInformation = 9

    try:
        _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _k32.CreateJobObjectW.restype = wintypes.HANDLE
        _k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        _k32.SetInformationJobObject.restype = wintypes.BOOL
        _k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        _k32.AssignProcessToJobObject.restype = wintypes.BOOL
        _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        _k32.TerminateJobObject.restype = wintypes.BOOL
        _k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        _k32.CloseHandle.restype = wintypes.BOOL
        _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    except (OSError, AttributeError):  # pragma: no cover
        _k32 = None
else:
    _k32 = None


class _ProcessGuard:
    """Owns a child's whole process tree for the lifetime of one run.

    Windows: a Job Object with KILL_ON_JOB_CLOSE (+ optional job memory cap), so
    every descendant - even orphans whose parent already exited - is killed.
    POSIX: the child leads a new session; the group is SIGKILLed, and an optional
    RLIMIT_AS memory cap is applied with prlimit (Linux).
    Any failure here degrades gracefully to plain tree-kill.
    """

    def __init__(self, memory_limit_mb: Optional[int] = None) -> None:
        self.memory_limit_mb = memory_limit_mb
        self.job = None

    def attach(self, proc: subprocess.Popen) -> None:
        if IS_WINDOWS and _k32 is not None:
            try:
                job = _k32.CreateJobObjectW(None, None)
                if not job:
                    return
                info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
                flags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                if self.memory_limit_mb:
                    flags |= _JOB_OBJECT_LIMIT_JOB_MEMORY
                    info.JobMemoryLimit = int(self.memory_limit_mb) * 1024 * 1024
                info.BasicLimitInformation.LimitFlags = flags
                _k32.SetInformationJobObject(job, _JobObjectExtendedLimitInformation,
                                             ctypes.byref(info), ctypes.sizeof(info))
                if _k32.AssignProcessToJobObject(job, wintypes.HANDLE(int(proc._handle))):
                    self.job = job
                else:
                    _k32.CloseHandle(job)
            except Exception:  # pragma: no cover - never fail a run over this
                self.job = None
        elif not IS_WINDOWS and self.memory_limit_mb:
            try:
                import resource
                lim = int(self.memory_limit_mb) * 1024 * 1024
                resource.prlimit(proc.pid, resource.RLIMIT_AS, (lim, lim))
            except Exception:  # pragma: no cover - e.g. macOS has no prlimit
                pass

    def kill_all(self, proc: Optional[subprocess.Popen]) -> None:
        if self.job is not None:
            try:
                _k32.TerminateJobObject(self.job, 1)
            except Exception:  # pragma: no cover
                pass
        if proc is None:
            return
        if proc.poll() is None:
            kill_process_tree(proc)
        elif not IS_WINDOWS:
            try:  # leader gone: reap the rest of its process group
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass

    def close(self) -> None:
        if self.job is not None:
            try:
                _k32.CloseHandle(self.job)  # KILL_ON_JOB_CLOSE reaps stragglers
            except Exception:  # pragma: no cover
                pass
            self.job = None


_PYTEST_SHIM_CACHE: Dict[str, Optional[str]] = {}
_PYTEST_SHIM_LOCK = threading.Lock()


def _pytest_extra_path(python: str) -> Optional[str]:
    """If pytest for `python` lives only in the user site, return its directory.

    The sandbox disables the user site (PYTHONNOUSERSITE=1) so user .pth hooks
    and random user packages do not leak in. When pytest itself is installed in
    the user site, only that one directory is added back via PYTHONPATH.
    """
    with _PYTEST_SHIM_LOCK:
        if python in _PYTEST_SHIM_CACHE:
            return _PYTEST_SHIM_CACHE[python]
        extra: Optional[str] = None
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0
        try:
            ok = subprocess.run([python, "-s", "-c", "import pytest"], capture_output=True,
                                timeout=60, creationflags=flags).returncode == 0
            if not ok:
                r = subprocess.run(
                    [python, "-c", "import os, pytest; print(os.path.dirname(os.path.dirname(pytest.__file__)))"],
                    capture_output=True, text=True, timeout=60, creationflags=flags)
                if r.returncode == 0 and r.stdout.strip():
                    extra = r.stdout.strip().splitlines()[-1]
        except (OSError, subprocess.SubprocessError):
            extra = None
        _PYTEST_SHIM_CACHE[python] = extra
        return extra


# ------------------------------------------------------- framework detection

_NODE_VERSION_CACHE: Dict[str, Optional[Tuple[int, int, int]]] = {}


def node_version(node_exe: str) -> Optional[Tuple[int, int, int]]:
    """``(major, minor, patch)`` of a node executable (cached), or None."""
    with _PYTEST_SHIM_LOCK:
        if node_exe in _NODE_VERSION_CACHE:
            return _NODE_VERSION_CACHE[node_exe]
        ver: Optional[Tuple[int, int, int]] = None
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0
            r = subprocess.run([node_exe, "--version"], capture_output=True, text=True, timeout=30,
                               creationflags=flags)
            m = re.match(r"v?(\d+)\.(\d+)\.(\d+)", (r.stdout or "").strip())
            if r.returncode == 0 and m:
                ver = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except (OSError, subprocess.SubprocessError):
            ver = None
        _NODE_VERSION_CACHE[node_exe] = ver
        return ver


def node_supports_junit(ver: Optional[Tuple[int, int, int]]) -> bool:
    """node:test gained the junit reporter in v21.3 / v20.13."""
    if not ver:
        return False
    major, minor = ver[0], ver[1]
    return major >= 22 or (major == 21 and minor >= 3) or (major == 20 and minor >= 13)


def _pytest_index(cmd: Sequence[str]) -> Optional[int]:
    if not cmd:
        return None
    head = os.path.basename(str(cmd[0])).lower()
    if head in ("pytest", "pytest.exe", "py.test", "py.test.exe"):
        return 0
    if head in PYTHON_ALIASES or head.startswith("python"):
        for i in range(1, len(cmd)):
            tok = str(cmd[i])
            if tok == "-m" and i + 1 < len(cmd) and str(cmd[i + 1]) == "pytest":
                return i + 1
            if tok == "-mpytest":
                return i
            if not tok.startswith("-"):
                return None  # a script, not "-m pytest"
    return None


def detect_framework(command: Sequence[str]) -> Optional[str]:
    """``"pytest"`` / ``"node"`` when the command runs that test runner directly, else None."""
    cmd = [str(c) for c in command or []]
    if _pytest_index(cmd) is not None:
        return "pytest"
    if cmd and os.path.basename(cmd[0]).lower() in ("node", "node.exe") and "--test" in cmd:
        return "node"
    return None


def instrument_command(command: Sequence[str], framework: Optional[str], report_path: str,
                       node_junit: bool = True) -> List[str]:
    """Add the machine-readable reporter flags for ``framework`` (no-op if already present)."""
    cmd = [str(c) for c in command]
    if framework == "pytest":
        idx = _pytest_index(cmd)
        if idx is None or any(a.startswith(("--junitxml", "--junit-xml")) for a in cmd):
            return cmd
        return cmd[: idx + 1] + [f"--junitxml={report_path}"] + cmd[idx + 1:]
    if framework == "node":
        if any(a.startswith("--test-reporter") for a in cmd) or "--test" not in cmd:
            return cmd
        i = cmd.index("--test")
        extra = ["--test-reporter=tap", "--test-reporter-destination=stdout"]
        if node_junit:
            extra += ["--test-reporter=junit", f"--test-reporter-destination={report_path}"]
        return cmd[: i + 1] + extra + cmd[i + 1:]
    return cmd


_NETGUARD_SOURCE: Optional[str] = None


def netguard_source() -> str:
    """Source of the sitecustomize network guard (``_netguard.py``)."""
    global _NETGUARD_SOURCE
    if _NETGUARD_SOURCE is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_netguard.py")
        with open(path, "r", encoding="utf-8") as fh:
            _NETGUARD_SOURCE = fh.read()
    return _NETGUARD_SOURCE


def _addopts_path(path: str) -> str:
    """Quote a path for PYTEST_ADDOPTS (parsed with shlex, POSIX rules)."""
    p = path.replace("\\", "/")
    return '"' + p.replace('"', '\\"') + '"'


def write_sandbox_support(base: str, block_network: bool) -> Optional[str]:
    """Create the guard pytest.ini and (optionally) the sitecustomize dir; return that dir."""
    with open(os.path.join(base, "pytest.ini"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(GUARD_INI)
    if not block_network:
        return None
    site = os.path.join(base, "fbsite")
    os.makedirs(site, exist_ok=True)
    with open(os.path.join(site, "sitecustomize.py"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(netguard_source())
    return site


def collect_results(result: RunResult, framework: Optional[str], report_path: str, workdir: str,
                    written: Sequence[str]) -> RunResult:
    """Parse the junit report (if any) and attach per-test outcomes to ``result``."""
    if framework is None or not os.path.isfile(report_path):
        return result
    if framework == "pytest":
        outcomes = _results.parse_pytest_junit(report_path, known_files=written)
    else:
        outcomes = _results.parse_node_junit(report_path, root_dir=workdir, known_files=written)
    if not outcomes:
        return result
    _results.attach(result, framework, outcomes, "junit")
    summary = _results.summarize(outcomes)
    result.tests_passed = summary[_results.PASSED]
    result.tests_failed = summary[_results.FAILED] + summary[_results.ERROR]
    return result


_ENV_PASSTHROUGH_WIN = (
    "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER", "OS",
)
_ENV_PASSTHROUGH_POSIX = ("LANG", "LC_ALL", "LC_CTYPE")


# ------------------------------------------------------------------ the runner

class SubprocessRunner:
    """Run a command over materialised files in a throw-away temp directory.

    Parameters
    ----------
    name: runner name reported to the pipeline ("subprocess").
    python: interpreter that replaces a leading "python"/"python3" in commands
        (default: the interpreter running ForgeBench, so pytest is guaranteed).
    max_output_chars: cap for stdout/stderr kept in RunResult (head+tail kept).
    disable_plugin_autoload: set PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 (faster startup,
        no third-party pytest plugins leak in). Default True.
    extra_env: extra environment variables for every run.
    keep_tmp: keep the temp dir (debugging only).
    tmp_root: parent directory for sandboxes (default: system temp).
    memory_limit_mb: memory cap for the whole process tree (Windows Job Object /
        Linux RLIMIT_AS). None disables it.
    block_network: install the sitecustomize network guard for Python processes
        (best effort; loopback stays allowed). Default True.
    collect_results: add junit reporters to pytest / node:test commands and attach
        per-test outcomes to the RunResult. Default True.

    Sandbox layout (one fresh dir per run)::

        fb_sbx_XXXX/
          ws/            the task files; cwd of the command
          home/          HOME / USERPROFILE / TMP for the run
          fbsite/        sitecustomize.py network guard (first on PYTHONPATH)
          pytest.ini     guard config (stops config discovery above the sandbox)
          fb_junit.xml   machine-readable test report (outside the workspace)
    """

    def __init__(
        self,
        name: str = "subprocess",
        python: Optional[str] = None,
        max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS,
        disable_plugin_autoload: bool = True,
        extra_env: Optional[Dict[str, str]] = None,
        keep_tmp: bool = False,
        tmp_root: Optional[str] = None,
        memory_limit_mb: Optional[int] = 2048,
        block_network: bool = True,
        collect_results: bool = True,
    ) -> None:
        self.memory_limit_mb = memory_limit_mb
        self.name = name
        self.python = python or sys.executable or "python"
        self.max_output_chars = max_output_chars
        self.disable_plugin_autoload = disable_plugin_autoload
        self.extra_env = dict(extra_env or {})
        self.keep_tmp = keep_tmp
        self.tmp_root = tmp_root
        self.block_network = block_network
        self.collect_results = collect_results
        self.last_tmpdir: Optional[str] = None

    # -- description used by certificates / manifests -------------------------
    def describe(self) -> Dict[str, object]:
        return {
            "runner": "subprocess", "name": self.name, "python": os.path.basename(self.python),
            "network": "blocked (sitecustomize guard)" if self.block_network else "allowed",
            "memory_limit_mb": self.memory_limit_mb, "platform": sys.platform,
        }

    # -- command / env -----------------------------------------------------
    def resolve_command(self, command: Sequence[str], env: Dict[str, str]) -> List[str]:
        cmd = [str(c) for c in command]
        if not cmd:
            raise ValueError("empty command")
        head = os.path.basename(cmd[0]).lower()
        if head in PYTHON_ALIASES:
            cmd[0] = self.python
        elif head in ("pytest", "pytest.exe", "py.test"):
            cmd = [self.python, "-m", "pytest"] + cmd[1:]
        elif not os.path.isabs(cmd[0]):
            found = shutil.which(cmd[0], path=env.get("PATH"))
            if found:
                cmd[0] = found
        return cmd

    def build_env(self, workdir: str, home: str, overrides: Optional[Dict[str, str]] = None,
                  site_dir: Optional[str] = None) -> Dict[str, str]:
        env: Dict[str, str] = {}
        names = _ENV_PASSTHROUGH_WIN if IS_WINDOWS else _ENV_PASSTHROUGH_POSIX
        for k in names:
            v = os.environ.get(k)
            if v:
                env[k] = v
        env["PATH"] = os.environ.get("PATH", os.defpath)
        tmp = os.path.join(home, "tmp")
        os.makedirs(tmp, exist_ok=True)
        pythonpath = []
        if site_dir:
            pythonpath.append(site_dir)  # first, so a workspace sitecustomize.py cannot shadow the guard
        pythonpath.append(workdir)
        extra = _pytest_extra_path(self.python)
        if extra:
            pythonpath.append(extra)
        env.update({
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONHASHSEED": "0",
            "PYTHONNOUSERSITE": "1",
            "PYTHONUNBUFFERED": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
            "PYTHONPATH": os.pathsep.join(pythonpath),
            "PYTEST_ADDOPTS": f"-p no:cacheprovider --rootdir={_addopts_path(workdir)}",
            "HOME": home,
            "USERPROFILE": home,
            "TMPDIR": tmp,
            "TEMP": tmp,
            "TMP": tmp,
            "TZ": "UTC",
            "NO_COLOR": "1",
            "NODE_NO_WARNINGS": "1",
            "FORGEBENCH_SANDBOX": self.name,
        })
        if site_dir:
            env["FORGEBENCH_NETWORK"] = "blocked"
        if not IS_WINDOWS:
            env.setdefault("LANG", "C.UTF-8")
        if self.disable_plugin_autoload:
            env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        env.update(self.extra_env)
        if overrides:
            env.update({str(k): str(v) for k, v in overrides.items()})
        return env

    # -- main entry point ----------------------------------------------------
    def run(
        self,
        files: List[FileBlob],
        command: List[str],
        timeout_s: int,
        env: Optional[Dict[str, str]] = None,
    ) -> RunResult:
        """Materialise `files`, run `command` in that dir, return a RunResult.

        `env` (optional, ForgeBench extension) overrides environment variables
        for this run only, e.g. {"PYTHONHASHSEED": "7"} for flakiness probes.
        Per-test outcomes (pytest / node:test) are attached to the result; read
        them with ``forgebench.sandbox.results.per_test_outcomes(result, framework)``.
        """
        start = time.perf_counter()
        base = tempfile.mkdtemp(prefix="fb_sbx_", dir=self.tmp_root)
        self.last_tmpdir = base
        workdir = os.path.join(base, "ws")
        home = os.path.join(base, "home")
        os.makedirs(workdir)
        os.makedirs(home)
        out_path = os.path.join(base, "stdout.txt")
        err_path = os.path.join(base, "stderr.txt")
        report_path = os.path.join(base, JUNIT_NAME)
        proc: Optional[subprocess.Popen] = None
        timed_out = False
        exit_code = -1
        try:
            try:
                written = materialise(files, workdir)
                site_dir = write_sandbox_support(base, self.block_network)
            except (SandboxPathError, OSError) as exc:
                return RunResult(passed=False, exit_code=-2, duration_s=time.perf_counter() - start,
                                 stderr=f"forgebench sandbox: cannot materialise files: {exc}")
            run_env = self.build_env(workdir, home, env, site_dir=site_dir)
            try:
                cmd = self.resolve_command(command, run_env)
            except ValueError as exc:
                return RunResult(passed=False, exit_code=-2, duration_s=time.perf_counter() - start,
                                 stderr=f"forgebench sandbox: {exc}")
            framework = detect_framework(cmd) if self.collect_results else None
            if framework is not None:
                junit_ok = framework != "node" or node_supports_junit(node_version(cmd[0]))
                cmd = instrument_command(cmd, framework, report_path, node_junit=junit_ok)
            popen_kw = {}
            if IS_WINDOWS:
                popen_kw["creationflags"] = (subprocess.CREATE_NEW_PROCESS_GROUP
                                             | getattr(subprocess, "CREATE_NO_WINDOW", 0))
            else:
                popen_kw["start_new_session"] = True
            guard = _ProcessGuard(self.memory_limit_mb)
            try:
                with open(out_path, "wb") as out_fh, open(err_path, "wb") as err_fh:
                    try:
                        proc = subprocess.Popen(cmd, cwd=workdir, env=run_env, stdin=subprocess.DEVNULL,
                                                stdout=out_fh, stderr=err_fh, **popen_kw)
                    except (FileNotFoundError, PermissionError, OSError) as exc:
                        return RunResult(passed=False, exit_code=127, duration_s=time.perf_counter() - start,
                                         stderr=f"forgebench sandbox: cannot start {cmd[0]!r}: {exc}")
                    guard.attach(proc)
                    try:
                        exit_code = proc.wait(timeout=max(float(timeout_s), 0.1))
                    except subprocess.TimeoutExpired:
                        timed_out = True
                        guard.kill_all(proc)
                        exit_code = proc.returncode if proc.returncode is not None else -9
                    else:
                        guard.kill_all(proc)  # leader exited: reap orphaned grandchildren
            finally:
                guard.close()
            duration = time.perf_counter() - start
            stdout = _read_capped(out_path, self.max_output_chars)
            stderr = _read_capped(err_path, self.max_output_chars)
            if timed_out:
                stderr = (stderr + f"\nforgebench sandbox: TIMEOUT after {timeout_s}s; process tree killed").lstrip()
            tp, tf = parse_test_counts(stdout + "\n" + stderr)
            result = RunResult(
                passed=(exit_code == 0 and not timed_out),
                exit_code=int(exit_code),
                duration_s=round(duration, 4),
                stdout=stdout,
                stderr=stderr,
                timed_out=timed_out,
                tests_passed=tp,
                tests_failed=tf,
            )
            return collect_results(result, framework, report_path, workdir, written)
        finally:
            if proc is not None and proc.poll() is None:  # defensive: never leak
                kill_process_tree(proc)
            if not self.keep_tmp:
                rmtree_robust(base)

    def __repr__(self) -> str:
        return f"SubprocessRunner(name={self.name!r}, python={self.python!r})"
