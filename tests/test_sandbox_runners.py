"""Sandbox runners: SubprocessRunner per-test outcomes + DockerRunner contract (skips without a daemon)."""
from __future__ import annotations

import time

import pytest

from conftest import load_golden
from forgebench.models import FileBlob, RunResult
from forgebench.sandbox.docker_runner import DockerRunner
from forgebench.sandbox.results import per_test_outcomes
from forgebench.sandbox.runner import SubprocessRunner
from forgebench.validate import common


def test_subprocess_runner_per_test_outcomes():
    task = load_golden("bugfix_valid")
    runner = SubprocessRunner()
    ref = runner.run(common.run_files(task, task.reference_solution), task.tests.command, 60)
    orig = runner.run(common.run_files(task, []), task.tests.command, 60)
    assert ref.passed and not orig.passed
    ref_out, orig_out = per_test_outcomes(ref, "pytest"), per_test_outcomes(orig, "pytest")
    assert len(ref_out) == 6 and all(ref_out.values())
    assert orig_out["tests/test_stats.py::test_inclusive_upper_bound"] is False
    assert orig_out["tests/test_stats.py::test_empty"] is True


def test_subprocess_runner_blocks_network():
    code = ("import socket\ntry:\n    socket.create_connection(('203.0.113.1', 80), timeout=2)\n"
            "    print('CONNECTED')\nexcept Exception as e:\n    print('BLOCKED', type(e).__name__)\n")
    res = SubprocessRunner().run([FileBlob("probe.py", code)], ["python", "probe.py"], 30)
    assert "BLOCKED" in res.stdout and "CONNECTED" not in res.stdout


def test_docker_available_is_fast_and_boolean():
    t0 = time.perf_counter()
    ok = DockerRunner.available()
    assert isinstance(ok, bool) and isinstance(DockerRunner().available(), bool)
    assert time.perf_counter() - t0 < 15


def test_docker_command_is_isolated():
    r = DockerRunner(memory_mb=512, cpus=0.5)
    cmd = r.docker_command("fb-test", ".", ["pytest", "-q"], env={"PYTHONHASHSEED": "7"})
    joined = " ".join(cmd)
    assert "--network none" in joined and "--memory 512m" in joined and "--cpus 0.5" in joined
    assert "--pull never" in joined and "--cap-drop ALL" in joined
    assert cmd[-5:] == [r.image, "python", "-m", "pytest", "-q"]
    assert "PYTHONHASHSEED=7" in cmd
    assert "--network" not in DockerRunner(network=True).docker_command("x", ".", ["python", "-V"])
    assert r.describe()["runner"] == "docker"


def test_docker_run_without_daemon_returns_result():
    if DockerRunner.available():
        pytest.skip("docker daemon is up: covered by test_docker_runs_golden")
    res = DockerRunner().run([FileBlob("a.py", "print(1)\n")], ["python", "a.py"], 10)
    assert isinstance(res, RunResult) and not res.passed and "not available" in res.stderr


def test_docker_runs_golden():
    if not DockerRunner.available():
        pytest.skip("docker daemon not available")
    task = load_golden("bugfix_valid")
    r = DockerRunner()
    ref = r.run(common.run_files(task, task.reference_solution), task.tests.command, 120)
    if "No module named pytest" in (ref.stdout + ref.stderr):
        pytest.skip(f"image {r.image} has no pytest")
    if "No such image" in ref.stderr or "Unable to find image" in ref.stderr:
        pytest.skip(f"image {r.image} is not pulled locally (tests never pull images)")
    assert ref.passed
    assert all(per_test_outcomes(ref, "pytest").values())
