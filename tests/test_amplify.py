"""Mutation-guided test amplification (forgebench.validate.amplify)."""
from __future__ import annotations

import functools

import pytest

from conftest import HAS_NODE, load_golden
from forgebench.sandbox.runner import SubprocessRunner
from forgebench.validate.amplify import TestAmplifier, candidate_calls, harvest_calls
from forgebench.validate.validator import Validator

RUNNER = SubprocessRunner()
BUDGET = 8  # mutants (same budget as the demo profile)


@functools.lru_cache(maxsize=None)
def _amplified(name: str = "weak_tests"):
    task = load_golden(name)
    return task, TestAmplifier(RUNNER, max_new_tests=6, time_budget_s=60, max_mutants=BUDGET).amplify(task)


def test_weak_tests_amplification_raises_mutation_score():
    task, (new, info) = _amplified()
    assert info["before"] is not None and info["before"] < 0.6
    assert info["after"] > info["before"] and info["after"] >= 0.9
    assert info["added_tests"] and len(info["added_tests"]) <= 6
    assert info["file"] in {b.path for b in new.tests.files}
    assert info["file"] not in {b.path for b in task.tests.files}
    assert all(t.startswith(info["file"] + "::") for t in info["added_tests"])
    assert new.task_id and new.task_id != task.task_id
    assert new.workspace == task.workspace and new.reference_solution == task.reference_solution
    assert new.metadata["amplification"]["after"] == info["after"]
    content = [b.content for b in new.tests.files if b.path == info["file"]][0]
    assert "from calendar_utils import is_leap" in content and "assert is_leap(" in content


def test_amplified_task_revalidates_on_same_mutants():
    _task, (new, info) = _amplified()
    rep = Validator(RUNNER, max_mutants=BUDGET).validate(new)
    assert rep.valid, rep.reasons
    assert rep.mutants_total == info["mutants_total"]
    assert rep.mutants_killed == info["killed_after"]
    for t in info["added_tests"]:
        assert rep.details["per_test"][t] is True  # the reference passes every added test


def test_amplification_is_deterministic():
    _task, (new, info) = _amplified()
    again_task, again_info = TestAmplifier(RUNNER, max_new_tests=6, max_mutants=BUDGET).amplify(load_golden("weak_tests"))
    assert again_info["added_tests"] == info["added_tests"]
    assert [b.content for b in again_task.tests.files] == [b.content for b in new.tests.files]
    assert again_task.task_id == new.task_id


def test_strong_tests_left_unchanged():
    task = load_golden("bugfix_valid")
    new, info = TestAmplifier(RUNNER, max_mutants=BUDGET).amplify(task)
    assert new is task and info["added_tests"] == [] and info["reason"]


@pytest.mark.skipif(not HAS_NODE, reason="node not on PATH")
def test_js_skips_cleanly():
    task = load_golden("js_bugfix_valid")
    new, info = TestAmplifier(RUNNER).amplify(task)
    assert new is task and info["added_tests"] == [] and "Python" in info["reason"]


def test_time_budget_respected():
    task = load_golden("weak_tests")
    new, info = TestAmplifier(RUNNER, time_budget_s=0.001, max_mutants=BUDGET).amplify(task)
    assert new is task and info["added_tests"] == [] and "budget" in info["reason"]


def test_harvest_and_candidates_are_deterministic():
    tests = {"tests/test_x.py": "from m import f, g\nimport m as mm\n\n"
                                "def test_a():\n    assert f(3, 'ab') == 1\n    assert mm.g([1, 2], k=2)\n"
                                "    assert len(f(x, 1))\n"}
    calls, imports = harvest_calls(tests)
    assert imports == ["from m import f, g", "import m as mm"]
    assert sorted(c[0] for c in calls) == ["f", "mm.g"]  # f(x, 1) skipped: non-literal argument; len skipped
    c1 = candidate_calls(calls, ["def f(a, b):\n    return a % 100 == 0\n"])
    c2 = candidate_calls(calls, ["def f(a, b):\n    return a % 100 == 0\n"])
    assert c1 == c2 and len(c1) > 10
    assert ("f", "99, 'ab'") in c1 and ("f", "101, 'ab'") in c1  # reference constants +-1
    assert ("mm.g", "[], k=2") in c1
    assert ("f", "3, 'ab'") not in c1  # existing calls are not re-proposed
