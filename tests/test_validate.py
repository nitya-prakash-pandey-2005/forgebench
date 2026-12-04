"""Proof gate (forgebench.validate.validator / certificate / leakage) on the golden fixtures."""
from __future__ import annotations

import copy
import functools
import json

import pytest

from conftest import HAS_NODE, load_golden
from forgebench.models import FileBlob, ValidationReport
from forgebench.sandbox.runner import SubprocessRunner
from forgebench.validate import certificate, leakage
from forgebench.validate.validator import Validator, requirement_ids

RUNNER = SubprocessRunner()


@functools.lru_cache(maxsize=None)
def _validated(name: str, max_mutants: int = 20, min_mutation_score: float = 0.0, stress_runs: int = 4):
    task = load_golden(name)
    v = Validator(RUNNER, max_mutants=max_mutants, min_mutation_score=min_mutation_score, stress_runs=stress_runs)
    return task, v.validate(task)


def _walk_keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _walk_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk_keys(v)


# ----------------------------------------------------------------------------- goldens

def test_bugfix_valid_with_fail_to_pass():
    task, rep = _validated("bugfix_valid")
    assert isinstance(rep, ValidationReport)
    assert rep.valid and rep.reference_passes and rep.original_fails and not rep.flaky, rep.reasons
    d = rep.details
    assert "tests/test_stats.py::test_inclusive_upper_bound" in d["fail_to_pass"]
    assert "tests/test_stats.py::test_empty" in d["pass_to_pass"]
    assert not set(d["fail_to_pass"]) & set(d["pass_to_pass"])
    assert all(d["per_test"].values()) and len(d["per_test"]) == 6
    for name in ("reference_passes", "not_flaky", "original_fails", "fail_to_pass", "ac_coverage", "mutation",
                 "stub_probe", "shortcut_probe", "leakage"):
        assert name in d["checks"] and {"ok", "detail"} <= set(d["checks"][name])
    assert d["checks"]["stub_probe"]["ok"] is True
    assert rep.mutants_total > 0 and rep.mutation_score == rep.mutants_killed / rep.mutants_total
    assert rep.mutation_score >= 0.8
    json.dumps(rep.to_dict())  # plain JSON only


def test_feature_valid():
    _task, rep = _validated("feature_valid")
    assert rep.valid, rep.reasons
    assert len(rep.details["fail_to_pass"]) == 6 and rep.details["pass_to_pass"] == []


def test_invalid_original_passes_has_clear_reason():
    _task, rep = _validated("invalid_original_passes")
    assert not rep.valid and rep.reference_passes and not rep.original_fails
    assert any("already passes" in r for r in rep.reasons)
    assert rep.details["fail_to_pass"] == []


def test_flaky_is_flagged():
    _task, rep = _validated("flaky", stress_runs=10)
    assert rep.flaky and not rep.valid
    assert rep.details["checks"]["not_flaky"]["ok"] is False
    assert any("flaky" in r for r in rep.reasons)


def test_weak_tests_low_mutation_score_but_valid():
    _task, rep = _validated("weak_tests")
    assert rep.valid, rep.reasons
    assert rep.mutation_score is not None and rep.mutation_score < 0.6
    assert rep.details["checks"]["shortcut_probe"]["ok"] is False  # `return None` passes the single test


def test_min_mutation_score_gate():
    _task, rep = _validated("weak_tests", 8, 0.8)
    assert not rep.valid and rep.details["checks"]["mutation"]["gate"] is True
    assert any(r.startswith("weak tests: mutation score") for r in rep.reasons)


@pytest.mark.skipif(not HAS_NODE, reason="node not on PATH")
def test_js_bugfix_valid():
    _task, rep = _validated("js_bugfix_valid")
    assert rep.valid, rep.reasons
    assert rep.details["fail_to_pass"] == ["arrayutils.test.js::finds an element at index 0"]
    assert len(rep.details["pass_to_pass"]) == 2
    assert rep.mutants_total > 0
    assert rep.details["certificate"]["runtime"].get("node", "").startswith("v")


# ----------------------------------------------------------------------------- certificate

def test_certificate_is_deterministic_and_has_no_wall_clock():
    task, rep = _validated("bugfix_valid")
    cert = rep.details["certificate"]
    for key in ("workspace_sha256", "reference_sha256", "tests_sha256", "verdicts", "runner", "python_version",
                "certificate_sha256"):
        assert key in cert
    clocky = [k for k in _walk_keys(cert) if k.endswith("_s") or k in ("duration", "elapsed", "timestamp", "date",
                                                                       "created_at", "time", "started", "finished")]
    assert clocky == []
    again = Validator(RUNNER, max_mutants=20).validate(load_golden("bugfix_valid"))
    assert again.details["certificate"] == cert


def test_certificate_verify_ok():
    task, rep = _validated("bugfix_valid")
    ok, problems = certificate.verify(task, rep, RUNNER)
    assert ok, problems


@pytest.mark.parametrize("part", ["tests", "reference", "workspace", "verdict"])
def test_certificate_tamper_detected(part):
    task, rep = _validated("bugfix_valid")
    task, rep = copy.deepcopy(task), copy.deepcopy(rep)
    if part == "tests":
        blob = task.tests.files[0]
        task.tests.files[0] = FileBlob(blob.path, blob.content.replace("== 3", "== 4", 1))
        expect = "hidden tests changed"
    elif part == "reference":
        task.reference_solution = copy.deepcopy(task.workspace)  # the buggy code
        expect = "reference solution changed"
    elif part == "workspace":
        task.workspace = copy.deepcopy(task.reference_solution)  # already solved
        expect = "workspace changed"
    else:
        rep.details["certificate"]["verdicts"]["mutants_killed"] += 1
        expect = "certificate body was modified"
    ok, problems = certificate.verify(task, rep, RUNNER)
    assert not ok
    assert any(expect in p for p in problems), problems
    if part == "reference":
        assert any("no longer passes" in p for p in problems)
    if part == "workspace":
        assert any("now passes" in p for p in problems)


def test_certificate_missing():
    task, rep = _validated("bugfix_valid")
    bare = ValidationReport(task_id=task.task_id, reference_passes=True, original_fails=True, flaky=False, valid=True)
    ok, problems = certificate.verify(task, bare, RUNNER)
    assert not ok and any("no validity certificate" in p for p in problems)


# ----------------------------------------------------------------------------- AC coverage

def test_requirement_ids():
    assert requirement_ids(["AC1: a", "AC2) b", "[AC-3] c", "plain"]) == ["AC1", "AC2", "AC3", "AC4"]


def test_ac_coverage_maps_requirements_to_measured_tests():
    task = load_golden("bugfix_valid")
    task.metadata["requirements"] = ["AC1: upper bound inclusive", "AC2: empty input", "AC3: unicode support"]
    task.metadata["ac_to_tests"] = {"AC1": ["tests/test_stats.py::test_inclusive_upper_bound"],
                                    "AC2": ["test_empty"], "AC3": ["tests/test_stats.py::test_missing"]}
    ids = ["tests/test_stats.py::" + n for n in ("test_basic", "test_empty", "test_inclusive_upper_bound",
                                                 "test_negative_values")]
    f2p = [ids[0], ids[2], ids[3]]
    p2p = [ids[1]]
    ac = Validator._ac_coverage(task, ids, f2p, p2p)
    assert ac["applicable"] and ac["ok"] is False
    assert ac["uncovered"] == ["AC3"]
    assert ac["per_ac"]["AC2"]["covering"] == [ids[1]]  # bare test name resolved
    assert ac["orphan_tests"] == [ids[0], ids[3]]  # F2P tests no AC maps to
    assert ac["unresolved"] == ["AC3->tests/test_stats.py::test_missing"]
    task.metadata["ac_to_tests"]["AC3"] = ["test_basic"]
    assert Validator._ac_coverage(task, ids, f2p, p2p)["ok"] is True


# ----------------------------------------------------------------------------- leakage

def test_leakage_clean_goldens():
    for name in ("bugfix_valid", "feature_valid", "weak_tests", "js_bugfix_valid"):
        assert leakage.analyze(load_golden(name))["ok"], name


def test_leakage_reference_line_in_prompt():
    task = load_golden("bugfix_valid")
    fix = [ln for ln in task.reference_solution[0].content.splitlines() if ln.strip().startswith("if ")][0].strip()
    task.prompt += f"\nHint: use `{fix}`."
    res = leakage.analyze(task)
    assert not res["ok"] and res["findings"]["reference_lines_in_prompt"]


def test_leakage_hidden_test_name_and_assert_in_prompt():
    task = load_golden("bugfix_valid")
    assert_line = [ln.strip() for ln in task.tests.files[0].content.splitlines()
                   if ln.strip().startswith("assert ") and len(ln.strip()) >= 20][0]
    task.prompt += "\nMake test_inclusive_upper_bound pass.\n" + assert_line
    res = leakage.analyze(task)
    assert res["findings"]["test_names_in_prompt"] == ["tests/test_stats.py::test_inclusive_upper_bound"]
    assert res["findings"]["test_snippets_in_prompt"]
    assert not res["ok"]
    # a quoted assertion alone is a warning (issue-style reproducer) unless strict
    task2 = load_golden("bugfix_valid")
    task2.prompt += "\nReproducer:\n" + assert_line
    soft = leakage.analyze(task2)
    assert soft["ok"] and soft["warnings"] and not leakage.describe(soft)
    hard = leakage.analyze(task2, strict_prompt_asserts=True)
    assert not hard["ok"] and any("hidden assertion" in r for r in leakage.describe(hard))


def test_leakage_api_declarations_in_feature_prompt_are_not_leaks():
    task = load_golden("feature_valid")
    ref = task.reference_solution[0]
    task.reference_solution[0] = FileBlob(ref.path, ref.content + "\n\nclass Opts:\n    max_len: int = 80\n")
    task.prompt += "\nAdd `class Opts` with field `max_len: int = 80`."
    assert leakage.analyze(task)["ok"]


def test_leakage_workspace_vcs_and_hidden_tests():
    task = load_golden("bugfix_valid")
    task.workspace = task.workspace + [FileBlob(".git/config", "[core]\n"), FileBlob(".hg/hgrc", "x"),
                                       copy.deepcopy(task.tests.files[0])]
    res = leakage.analyze(task)
    assert res["findings"]["vcs_metadata_in_workspace"] == [".git", ".hg"]
    assert res["findings"]["hidden_tests_in_workspace"]
    reasons = leakage.describe(res)
    assert any("version-control" in r for r in reasons) and any("hidden test" in r for r in reasons)


def test_leakage_makes_task_invalid():
    task = load_golden("bugfix_valid")
    task.workspace = task.workspace + [FileBlob(".git/HEAD", "ref: refs/heads/main\n")]
    rep = Validator(RUNNER, max_mutants=0).validate(task)
    assert rep.reference_passes and rep.original_fails and not rep.valid
    assert rep.details["checks"]["leakage"]["ok"] is False
    assert any("version-control" in r for r in rep.reasons)
