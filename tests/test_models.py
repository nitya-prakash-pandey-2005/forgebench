"""Tests for the FROZEN contract in forgebench/models.py and for the golden fixtures.

Owned by R7 (QA). These tests must stay green: a failure here means either the
frozen contract was edited (R2/whoever touched models.py) or a fixture is broken.
"""
from __future__ import annotations

import dataclasses
import json
import re
from typing import get_type_hints

import pytest

from forgebench import models as m
from forgebench.models import (
    CalibrationResult, Difficulty, FileBlob, Language, Origin, RunResult,
    SolverAttempt, Task, TaskKind, ValidationReport,
)

from conftest import GOLDEN_NAMES, HAS_NODE, LocalRunner, files_for, golden_meta, load_golden

TASK_ID_RE = re.compile(r"^(synthetic|mined|variant)-[0-9a-f]{10}$")


def make_task(**over) -> Task:
    kw = dict(
        task_id="synthetic-0123456789", kind=TaskKind.BUG_FIX, language=Language.PYTHON,
        origin=Origin.SYNTHETIC, title="t", prompt="p",
        workspace=[FileBlob("a.py", "x = 1\n")],
        reference_solution=[FileBlob("a.py", "x = 2\n")],
        tests=m.TestSpec(files=[FileBlob("tests/test_a.py", "def test_x():\n    pass\n")]),
    )
    kw.update(over)
    return Task(**kw)


# ------------------------------------------------------------------ frozen fields
FROZEN_FIELDS = {
    "FileBlob": ["path", "content"],
    "TestSpec": ["framework", "files", "command", "timeout_s"],
    "Task": ["task_id", "kind", "language", "origin", "title", "prompt", "workspace",
             "reference_solution", "tests", "parent_id", "tags", "source", "difficulty", "metadata"],
    "RunResult": ["passed", "exit_code", "duration_s", "stdout", "stderr", "timed_out",
                  "tests_passed", "tests_failed"],
    "ValidationReport": ["task_id", "reference_passes", "original_fails", "flaky", "mutation_score",
                         "mutants_total", "mutants_killed", "reasons", "valid"],
    "SolverAttempt": ["solver", "passed", "duration_s", "error"],
    "CalibrationResult": ["task_id", "attempts", "pass_rate", "difficulty",
                          "contamination_score", "contaminated"],
}


@pytest.mark.parametrize("cls_name", sorted(FROZEN_FIELDS))
def test_frozen_fields_prefix_unchanged(cls_name):
    """Frozen fields must exist in order; only optional fields may be appended."""
    cls = getattr(m, cls_name)
    names = [f.name for f in dataclasses.fields(cls)]
    expected = FROZEN_FIELDS[cls_name]
    assert names[: len(expected)] == expected, f"{cls_name} fields changed: {names}"
    for extra in dataclasses.fields(cls)[len(expected):]:
        assert extra.default is not dataclasses.MISSING or extra.default_factory is not dataclasses.MISSING, \
            f"{cls_name}.{extra.name} was added without a default (contract says optional only)"


def test_enum_values():
    assert {e.value for e in Language} >= {"python", "javascript"}
    assert {e.value for e in TaskKind} >= {"bug_fix", "feature", "refactor", "test_writing"}
    assert {e.value for e in Difficulty} >= {"easy", "medium", "hard", "unsolved"}
    assert {e.value for e in Origin} >= {"synthetic", "mined", "variant"}
    # str-enums compare equal to their values (other modules rely on this)
    assert TaskKind.BUG_FIX == "bug_fix" and Difficulty.EASY == "easy"
    assert TaskKind("feature") is TaskKind.FEATURE


def test_enum_rejects_unknown():
    with pytest.raises(ValueError):
        TaskKind("not-a-kind")
    with pytest.raises(ValueError):
        Task.from_dict({**make_task().to_dict(), "difficulty": "impossible"})


# ------------------------------------------------------------------ defaults
def test_testspec_defaults_are_independent():
    a, b = m.TestSpec(), m.TestSpec()
    assert a.framework == "pytest"
    assert a.command == ["python", "-m", "pytest", "-q"]
    assert a.timeout_s == 60 and a.files == []
    a.command.append("-x")
    a.files.append(FileBlob("x", "y"))
    assert b.command == ["python", "-m", "pytest", "-q"] and b.files == [], "mutable default shared"


def test_task_defaults():
    t = make_task()
    assert t.parent_id is None and t.difficulty is None
    assert t.tags == [] and t.source == {} and t.metadata == {}
    t2 = make_task()
    t.tags.append("x")
    assert t2.tags == []


def test_runresult_and_report_defaults():
    r = RunResult(passed=True, exit_code=0, duration_s=0.1)
    assert (r.stdout, r.stderr, r.timed_out, r.tests_passed, r.tests_failed) == ("", "", False, 0, 0)
    v = ValidationReport(task_id="x", reference_passes=True, original_fails=True, flaky=False)
    assert v.valid is False and v.mutation_score is None and v.reasons == []
    assert v.mutants_total == 0 and v.mutants_killed == 0
    c = CalibrationResult(task_id="x", attempts=[], pass_rate=0.0, difficulty=Difficulty.UNSOLVED)
    assert c.contamination_score == 0.0 and c.contaminated is False
    assert SolverAttempt(solver="null", passed=False, duration_s=0.0).error is None


# ------------------------------------------------------------------ round-trips
def test_task_roundtrip_full():
    t = make_task(parent_id="synthetic-aaaaaaaaaa", tags=["x", "y"], source={"repo": "r", "n": 1},
                  difficulty=Difficulty.HARD, metadata={"k": [1, 2, {"z": None}]},
                  tests=m.TestSpec(framework="node:test", files=[FileBlob("t.test.js", "//")],
                                   command=["node", "--test"], timeout_s=7))
    d = t.to_dict()
    assert d["kind"] == "bug_fix" and d["language"] == "python" and d["origin"] == "synthetic"
    assert d["difficulty"] == "hard"
    s = json.dumps(d)  # must be JSON-serialisable with no custom encoder
    t2 = Task.from_dict(json.loads(s))
    assert t2 == t
    assert isinstance(t2.kind, TaskKind) and isinstance(t2.difficulty, Difficulty)
    assert isinstance(t2.workspace[0], FileBlob) and isinstance(t2.tests, m.TestSpec)


def test_task_roundtrip_minimal_dict_uses_defaults():
    d = make_task().to_dict()
    for k in ("parent_id", "tags", "source", "difficulty", "metadata"):
        d.pop(k)
    d["tests"] = {"files": []}
    t = Task.from_dict(d)
    assert t.tests.command == ["python", "-m", "pytest", "-q"] and t.tests.timeout_s == 60
    assert t.difficulty is None and t.parent_id is None and t.tags == []


@pytest.mark.parametrize("diff", [None] + list(Difficulty))
def test_task_difficulty_roundtrip(diff):
    t = make_task(difficulty=diff)
    assert Task.from_dict(json.loads(json.dumps(t.to_dict()))).difficulty == diff


@pytest.mark.parametrize("kind", list(TaskKind))
@pytest.mark.parametrize("origin", list(Origin))
def test_task_kind_origin_roundtrip(kind, origin):
    t = make_task(kind=kind, origin=origin, language=Language.JAVASCRIPT)
    t2 = Task.from_dict(t.to_dict())
    assert (t2.kind, t2.origin, t2.language) == (kind, origin, Language.JAVASCRIPT)


def test_task_from_dict_does_not_alias_input():
    d = make_task(tags=["a"], metadata={"k": 1}).to_dict()
    t = Task.from_dict(d)
    t.tags.append("b")
    t.metadata["k2"] = 2
    assert d["tags"] == ["a"] and "k2" not in d["metadata"]


def test_validation_report_roundtrip():
    v = ValidationReport(task_id="x", reference_passes=True, original_fails=True, flaky=False,
                         mutation_score=0.75, mutants_total=4, mutants_killed=3,
                         reasons=["ok"], valid=True)
    d = json.loads(json.dumps(v.to_dict()))
    assert ValidationReport(**d) == v


def test_calibration_result_roundtrip():
    c = CalibrationResult(task_id="x", pass_rate=0.5, difficulty=Difficulty.MEDIUM,
                          attempts=[SolverAttempt("null", False, 0.1, "boom"),
                                    SolverAttempt("reference", True, 0.2)],
                          contamination_score=0.3, contaminated=False)
    d = json.loads(json.dumps(c.to_dict()))
    assert d["difficulty"] == "medium"
    back = CalibrationResult(task_id=d["task_id"], pass_rate=d["pass_rate"],
                             difficulty=Difficulty(d["difficulty"]),
                             attempts=[SolverAttempt(**a) for a in d["attempts"]],
                             contamination_score=d["contamination_score"], contaminated=d["contaminated"])
    assert back == c


@pytest.mark.parametrize("cls", [FileBlob, RunResult, SolverAttempt])
def test_plain_dataclass_asdict_roundtrip(cls):
    samples = {
        FileBlob: FileBlob("pkg/mod.py", "print('é ✓')\n"),
        RunResult: RunResult(False, 1, 0.5, "out", "err", True, 2, 3),
        SolverAttempt: SolverAttempt("heuristic", True, 1.5, None),
    }
    obj = samples[cls]
    assert cls(**json.loads(json.dumps(dataclasses.asdict(obj)))) == obj


def test_protocols_are_runtime_checkable():
    class G:
        name = "g"
        def generate(self, n, seed=0): return []

    class R:
        name = "r"
        def run(self, files, command, timeout_s): return RunResult(True, 0, 0.0)

    class S:
        name = "s"
        def solve(self, task): return []

    class V:
        name = "v"
        def vary(self, task, seed=0): return None

    assert isinstance(G(), m.Generator) and isinstance(R(), m.Runner)
    assert isinstance(S(), m.Solver) and isinstance(V(), m.Variator)
    assert not isinstance(object(), m.Runner)


def test_type_hints_resolve():
    for cls in (Task, m.TestSpec, ValidationReport, CalibrationResult):
        get_type_hints(cls)


# ------------------------------------------------------------------ golden fixtures
@pytest.mark.parametrize("name", GOLDEN_NAMES)
def test_golden_fixture_is_well_formed(name):
    t = load_golden(name)
    assert TASK_ID_RE.match(t.task_id), t.task_id
    assert Task.from_dict(json.loads(json.dumps(t.to_dict()))) == t
    meta = golden_meta(t)
    assert meta.get("fixture") is True
    for blob in t.workspace + t.reference_solution + t.tests.files:
        assert "\\" not in blob.path and not blob.path.startswith("/") and ".." not in blob.path.split("/")
    assert {b.path for b in t.reference_solution} <= {b.path for b in t.workspace}


def test_golden_ids_unique(golden_tasks):
    ids = [t.task_id for t in golden_tasks.values()]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("name", GOLDEN_NAMES)
def test_golden_fixture_behaves_as_labelled(name):
    """Self-check with the tiny LocalRunner, so module failures are never blamed on fixtures."""
    t = load_golden(name)
    if t.language == Language.JAVASCRIPT and not HAS_NODE:
        pytest.skip("node not on PATH")
    meta = golden_meta(t)
    r = LocalRunner()
    orig = r.run(files_for(t), t.tests.command, t.tests.timeout_s)
    assert (not orig.passed) == meta["expected_original_fails"], orig.stdout + orig.stderr
    if meta["expected_flaky"]:
        outcomes = {r.run(files_for(t, t.reference_solution), t.tests.command, 60).passed for _ in range(8)}
        assert outcomes == {True, False}, "flaky fixture did not flip in 8 runs (p ~ 0.008)"
    else:
        for _ in range(2):
            ref = r.run(files_for(t, t.reference_solution), t.tests.command, t.tests.timeout_s)
            assert ref.passed == meta["expected_reference_passes"], ref.stdout + ref.stderr
