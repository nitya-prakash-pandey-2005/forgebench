"""Docker sandbox: same ``run(files, command, timeout_s)`` contract as ``SubprocessRunner``.

``DockerRunner(image="python:3.12-slim", network=False, memory_mb=1024, cpus=1.0)``

Each run materialises the files into a fresh host temp dir, bind-mounts it at
``/sbx`` and runs the command in ``/sbx/ws`` inside a throw-away container::

    docker run --rm --name fb-<id> --network none --memory 1024m --cpus 1.0
               --pids-limit 256 --cap-drop ALL --security-opt no-new-privileges
               -v <tmp>:/sbx -w /sbx/ws <image> <command>

pytest / node:test commands get the same junit instrumentation as the
subprocess runner, so ``forgebench.sandbox.results.per_test_outcomes`` works.

Notes
-----
* ``available()`` is True only when the docker CLI exists AND the daemon
  answers ``docker version`` within a few seconds (result cached 60 s).
* The image must already contain the test tooling (pytest for Python tasks,
  Node >= 18 for node:test). ForgeBench never pulls images itself: run
  ``docker pull`` / ``docker build`` yourself. ``--pull never`` is passed so
  a missing image fails fast instead of downloading.
* No network unless ``network=True``.
"""
from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Dict, List, Optional, Sequence

from forgebench.models import FileBlob, RunResult
from forgebench.sandbox.runner import (JUNIT_NAME, SandboxPathError, collect_results, detect_framework,
                                       instrument_command, materialise, parse_test_counts, rmtree_robust,
                                       truncate_output, write_sandbox_support)

__all__ = ["DockerRunner"]

_AVAIL_LOCK = threading.Lock()
_AVAIL_CACHE: Dict[str, tuple] = {}
_AVAIL_TTL_S = 60.0


def _docker_exe() -> Optional[str]:
    return shutil.which("docker")


class DockerRunner:
    """Run test commands inside a disposable Docker container (see module doc)."""

    name = "docker"

    def __init__(self, image: Optional[str] = None, network: bool = False, memory_mb: int = 1024,
                 cpus: float = 1.0, max_output_chars: int = 20_000, pids_limit: int = 256,
                 tmp_root: Optional[str] = None, extra_args: Sequence[str] = ()) -> None:
        # FORGEBENCH_DOCKER_IMAGE picks a local image with pytest, e.g. the one built from docker/sandbox.Dockerfile
        self.image = image or os.environ.get("FORGEBENCH_DOCKER_IMAGE") or "python:3.12-slim"
        self.network = bool(network)
        self.memory_mb = int(memory_mb)
        self.cpus = float(cpus)
        self.max_output_chars = int(max_output_chars)
        self.pids_limit = int(pids_limit)
        self.tmp_root = tmp_root
        self.extra_args = [str(a) for a in extra_args]

    # ------------------------------------------------------------------ availability
    @classmethod
    def available(cls, timeout_s: float = 6.0) -> bool:
        """True when the docker daemon answers (cached for 60 s). Never raises."""
        exe = _docker_exe()
        if not exe:
            return False
        now = time.monotonic()
        with _AVAIL_LOCK:
            hit = _AVAIL_CACHE.get(exe)
            if hit is not None and now - hit[1] < _AVAIL_TTL_S:
                return hit[0]
        try:
            proc = subprocess.run([exe, "version", "--format", "{{.Server.Version}}"], capture_output=True,
                                  text=True, timeout=timeout_s, stdin=subprocess.DEVNULL)
            ok = proc.returncode == 0 and bool(proc.stdout.strip())
        except (OSError, subprocess.SubprocessError):
            ok = False
        with _AVAIL_LOCK:
            _AVAIL_CACHE[exe] = (ok, now)
        return ok

    def describe(self) -> Dict[str, object]:
        return {"runner": "docker", "name": self.name, "image": self.image,
                "network": "allowed" if self.network else "none", "memory_limit_mb": self.memory_mb,
                "cpus": self.cpus}

    # ------------------------------------------------------------------ command
    def docker_command(self, container: str, mount_dir: str, command: Sequence[str],
                       env: Optional[Dict[str, str]] = None) -> List[str]:
        exe = _docker_exe() or "docker"
        cmd = [exe, "run", "--rm", "--name", container, "--pull", "never",
               "--memory", f"{self.memory_mb}m", "--cpus", f"{self.cpus:g}", "--pids-limit", str(self.pids_limit),
               "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
               "-v", f"{os.path.abspath(mount_dir)}:/sbx", "-w", "/sbx/ws",
               "-e", "HOME=/sbx/home", "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONIOENCODING=utf-8",
               "-e", "PYTHONHASHSEED=0", "-e", "PYTHONUTF8=1", "-e", "PYTHONUNBUFFERED=1", "-e", "TZ=UTC",
               "-e", "PYTHONPATH=/sbx/ws", "-e", "NO_COLOR=1", "-e", "FORGEBENCH_SANDBOX=docker",
               "-e", "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1", "-e", "PYTEST_ADDOPTS=-p no:cacheprovider --rootdir=/sbx/ws"]
        if not self.network:
            cmd += ["--network", "none"]
        for k, v in sorted((env or {}).items()):
            cmd += ["-e", f"{k}={v}"]
        cmd += self.extra_args + [self.image]
        inner = [str(c) for c in command]
        if inner and os.path.basename(inner[0]).lower() in ("pytest", "py.test"):
            inner = ["python", "-m", "pytest"] + inner[1:]
        return cmd + inner

    # ------------------------------------------------------------------ run
    def run(self, files: List[FileBlob], command: List[str], timeout_s: int,
            env: Optional[Dict[str, str]] = None) -> RunResult:
        start = time.perf_counter()
        if not self.available():
            return RunResult(passed=False, exit_code=-3, duration_s=0.0,
                             stderr="forgebench docker sandbox: docker daemon not available")
        base = tempfile.mkdtemp(prefix="fb_dkr_", dir=self.tmp_root)
        workdir = os.path.join(base, "ws")
        os.makedirs(workdir)
        os.makedirs(os.path.join(base, "home"))
        container = "fb-" + secrets.token_hex(6)
        try:
            try:
                written = materialise(files, workdir)
                write_sandbox_support(base, block_network=False)
            except (SandboxPathError, OSError) as exc:
                return RunResult(passed=False, exit_code=-2, duration_s=time.perf_counter() - start,
                                 stderr=f"forgebench docker sandbox: cannot materialise files: {exc}")
            framework = detect_framework(command)
            inner = instrument_command(command, framework, f"/sbx/{JUNIT_NAME}") if framework else list(command)
            cmd = self.docker_command(container, base, inner, env)
            timed_out = False
            try:
                proc = subprocess.run(cmd, capture_output=True, timeout=max(float(timeout_s), 1.0),
                                      stdin=subprocess.DEVNULL)
                code, out, err = proc.returncode, proc.stdout, proc.stderr
            except subprocess.TimeoutExpired as exc:
                timed_out = True
                code, out, err = -9, exc.stdout or b"", exc.stderr or b""
                subprocess.run([_docker_exe() or "docker", "kill", container], capture_output=True, timeout=30,
                               stdin=subprocess.DEVNULL)
            except OSError as exc:
                return RunResult(passed=False, exit_code=127, duration_s=time.perf_counter() - start,
                                 stderr=f"forgebench docker sandbox: cannot start docker: {exc}")
            stdout = truncate_output(out.decode("utf-8", "replace"), self.max_output_chars)
            stderr = truncate_output(err.decode("utf-8", "replace"), self.max_output_chars)
            if timed_out:
                stderr = (stderr + f"\nforgebench docker sandbox: TIMEOUT after {timeout_s}s; container killed").lstrip()
            tp, tf = parse_test_counts(stdout + "\n" + stderr)
            result = RunResult(passed=(code == 0 and not timed_out), exit_code=int(code),
                               duration_s=round(time.perf_counter() - start, 4), stdout=stdout, stderr=stderr,
                               timed_out=timed_out, tests_passed=tp, tests_failed=tf)
            return collect_results(result, framework, os.path.join(base, JUNIT_NAME), "/sbx/ws", written)
        finally:
            rmtree_robust(base)

    def __repr__(self) -> str:
        return f"DockerRunner(image={self.image!r}, network={self.network})"
