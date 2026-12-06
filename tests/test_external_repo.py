"""Tasks minted from an outside codebase (owner: W3-CORE).

Builds a throwaway git repository in ``tmp_path`` (src/ layout, conftest fixture, LICENSE, one slow test) - no
network - and checks that ``RepoBugGenerator`` mints tasks from it that pass the full proof gate, carry the
repository's licence and pinned commit, and quarantine the slow test with a recorded reason.
"""
from __future__ import annotations

import subprocess
import textwrap

import pytest

from forgebench.generators import repo_bug
from forgebench.generators.repo_bug import RepoBugGenerator, coverage_map, quarantine_tests
from forgebench.generators.repo_utils import GitRepo, VariantResult, git_provenance, load_repo
from forgebench.sandbox.runner import SubprocessRunner
from forgebench.validate.validator import Validator

SRC = '''
"""Small text helpers."""


def slug(text, sep="-"):
    """Lower-case words joined by ``sep``."""
    words = [w for w in text.lower().split() if w]
    return sep.join(words)


def clip(values, low, high):
    """Values limited to [low, high]."""
    out = []
    for v in values:
        if v < low:
            out.append(low)
        elif v > high:
            out.append(high)
        else:
            out.append(v)
    return out


def total_length(words):
    n = 0
    for w in words:
        n += len(w)
    return n
'''

CONFTEST = '''
import pytest


@pytest.fixture
def sample_words():
    return ["Alpha", "beta", "Gamma"]
'''

TESTS = '''
import time

from textkit.core import clip, slug, total_length


def test_slug(sample_words):
    assert slug(" ".join(sample_words)) == "alpha-beta-gamma"
    assert slug("A  b", sep="_") == "a_b"


def test_clip():
    assert clip([-5, 0, 5, 10, 15], 0, 10) == [0, 0, 5, 10, 10]


def test_total_length(sample_words):
    assert total_length(sample_words) == 14


def test_slow_but_green():
    time.sleep(SLOW)
    assert slug("x") == "x"
'''

MIT = ("MIT License\n\nCopyright (c) ForgeBench contributors\n\nPermission is hereby granted, free of charge, to any "
       "person obtaining a copy of this software\n")


def _git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                   env={**GitRepo(root).env})


@pytest.fixture(scope="module")
def outside_repo(tmp_path_factory):
    if not GitRepo.available():
        pytest.skip("git not installed")
    root = tmp_path_factory.mktemp("outside")
    (root / "src" / "textkit").mkdir(parents=True)
    (root / "src" / "textkit" / "__init__.py").write_text("", encoding="utf-8")
    (root / "src" / "textkit" / "core.py").write_text(textwrap.dedent(SRC).lstrip(), encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "conftest.py").write_text(textwrap.dedent(CONFTEST).lstrip(), encoding="utf-8")
    slow = repo_bug.SLOW_TEST_S + 0.5
    (root / "tests" / "test_core.py").write_text(
        textwrap.dedent(TESTS).lstrip().replace("SLOW", repr(slow)), encoding="utf-8")
    (root / "LICENSE").write_text(MIT, encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "initial")
    return root


def test_snapshot_detects_src_layout_licence_and_commit(outside_repo):
    snap = load_repo(outside_repo)
    head = GitRepo(outside_repo).head()
    assert snap.pythonpath == ["src"] and snap.packages == ["textkit"]
    assert snap.license == "MIT" and snap.license_file == "LICENSE"
    assert snap.commit == head and len(head) == 40 and not snap.bundled
    assert "tests/conftest.py" in snap.files and "src/textkit/core.py" in snap.source_modules
    # no pytest config of its own: ForgeBench adds a marked root pytest.ini so `src` resolves inside the workspace
    assert "pythonpath = src" in snap.files["pytest.ini"]


def test_nested_folder_gets_no_commit(outside_repo):
    assert git_provenance(outside_repo / "src") == (None, None)


def test_slow_test_is_quarantined_with_reason(outside_repo):
    snap = load_repo(outside_repo)
    passed, _ = coverage_map(snap)
    slow_id = "tests/test_core.py::test_slow_but_green"
    assert slow_id not in passed and len(passed) == 3
    assert snap.quarantined[slow_id].startswith("slow:")
    assert snap.test_command[-2:] == ["--deselect", slow_id]


def test_quarantine_flags_flaky_outcomes():
    a = VariantResult("a", outcomes={"t::x": "passed", "t::y": "passed"}, durations={"t::x": 0.1})
    b = VariantResult("b", outcomes={"t::x": "failed", "t::y": "passed"}, durations={"t::y": 0.1})
    assert list(quarantine_tests(a, b)) == ["t::x"]
    assert quarantine_tests(a, b)["t::x"].startswith("flaky:")


def test_tasks_from_outside_repo_pass_the_proof_gate(outside_repo):
    gen = RepoBugGenerator([outside_repo])
    tasks = gen.generate(2, seed=3)
    assert len(tasks) == 2
    head = GitRepo(outside_repo).head()
    validator = Validator(SubprocessRunner(), max_mutants=4, reruns=2)
    for task in tasks:
        assert task.source["commit"] == head
        assert task.source["license"] == "MIT" and task.source["license_file"] == "LICENSE"
        assert task.source["quarantined_tests"] == 1
        ini = {b.path: b.content for b in task.workspace}["pytest.ini"]
        assert "pythonpath = src" in ini and not any(c.startswith("pythonpath=") for c in task.tests.command)
        assert task.metadata["bug"]["file"] == "src/textkit/core.py"
        assert "tests/test_core.py::test_slow_but_green" not in task.metadata["pass_to_pass"]
        report = validator.validate(task)
        assert report.valid, report.reasons
        assert report.reference_passes and report.original_fails and not report.flaky
    assert _ids(tasks) == _ids(RepoBugGenerator([outside_repo]).generate(2, seed=3))


def _ids(tasks):
    return [t.task_id for t in tasks]
