"""RepoBugGenerator: bug injection into any local Python repo, killed by its own tests (owner: F3)."""
from __future__ import annotations

import textwrap

import pytest

from forgebench.generators.repo_bug import RepoBugGenerator, coverage_map
from forgebench.generators.repo_utils import bundled_repo, load_repo, verify_task
from forgebench.models import Origin, TaskKind

TOY_SRC = '''
"""Tiny statistics helpers."""


def clamp(value, low, high):
    """Limit value to the closed range [low, high]."""
    if value < low:
        return low
    if value > high:
        return high
    return value


def mean(values):
    if not values:
        raise ValueError("mean of nothing")
    return sum(values) / len(values)


def count_in_range(values, low, high):
    """How many values lie in [low, high] (inclusive)."""
    total = 0
    for v in values:
        if low <= v <= high:
            total += 1
    return total


def never_tested(x):
    return x * 2 + 1
'''

TOY_TESTS = '''
import pytest

from toystats.core import clamp, count_in_range, mean


def test_clamp_inside_and_edges():
    assert clamp(5, 0, 10) == 5
    assert clamp(-1, 0, 10) == 0
    assert clamp(11, 0, 10) == 10
    assert clamp(10, 0, 10) == 10


def test_mean():
    assert mean([1, 2, 3, 6]) == 3
    with pytest.raises(ValueError):
        mean([])


def test_count_in_range_is_inclusive():
    assert count_in_range([0, 1, 5, 10, 11], 0, 10) == 4
'''


@pytest.fixture(scope="module")
def toy_repo(tmp_path_factory):
    root = tmp_path_factory.mktemp("toyrepo")
    (root / "toystats").mkdir()
    (root / "toystats" / "__init__.py").write_text("", encoding="utf-8")
    (root / "toystats" / "core.py").write_text(textwrap.dedent(TOY_SRC).lstrip(), encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_core.py").write_text(textwrap.dedent(TOY_TESTS).lstrip(), encoding="utf-8")
    (root / "LICENSE").write_text("MIT License\n\nPermission is hereby granted, free of charge, to any person "
                                  "obtaining a copy of this software\n", encoding="utf-8")
    return root


def test_any_local_repo_gives_verified_bug_tasks(toy_repo):
    gen = RepoBugGenerator([toy_repo])
    tasks = gen.generate(3, seed=0)
    assert len(tasks) == 3
    snap = load_repo(toy_repo)
    for task in tasks:
        meta = task.metadata
        assert task.kind is TaskKind.BUG_FIX and task.origin is Origin.SYNTHETIC
        assert meta["fail_to_pass"] and not set(meta["fail_to_pass"]) & set(meta["pass_to_pass"])
        assert meta["bug"]["file"] == "toystats/core.py"
        assert meta["bug"]["function"] != "never_tested"           # only covered lines are mutated
        assert task.reference_solution[0].content == snap.files["toystats/core.py"]
        hidden = {b.path for b in task.tests.files}
        assert hidden == {"tests/test_core.py"} and not hidden & {b.path for b in task.workspace}
        assert task.source["license"] == "MIT"
        bug_line = meta["bug"]
        assert bug_line["description"] not in task.prompt
        assert verify_task(task)["ok"]
    assert len({t.task_id for t in tasks}) == 3


def test_candidates_only_on_covered_lines_and_seeded(toy_repo):
    gen = RepoBugGenerator([toy_repo])
    snap = load_repo(toy_repo)
    passed, coverage = coverage_map(snap)
    assert len(passed) == 3
    covered = {line for cov in coverage.values() for line in cov.get("toystats/core.py", [])}
    cands = gen.candidates(snap, seed=0)
    assert cands and all(inj.lineno in covered for _, inj, _ in cands)
    assert [c[1].source for c in gen.candidates(snap, seed=0)] == [c[1].source for c in cands]
    assert [c[1].source for c in gen.candidates(snap, seed=1)] != [c[1].source for c in cands]


def test_bundled_repo_task_is_deterministic():
    first = RepoBugGenerator().generate(1, seed=0)
    second = RepoBugGenerator().generate(1, seed=0)
    assert len(first) == 1
    assert first[0].task_id == second[0].task_id
    task = first[0]
    assert task.source["repo"] in ("lendlib", "shopcart") and task.source["license"] == "MIT"
    assert len(task.metadata["pass_to_pass"]) >= 30
    assert task.prompt.startswith("# Bug report:") and "should" in task.prompt and "```" not in task.prompt
    _assert_no_test_leak(task)


def _assert_no_test_leak(task):
    from forgebench.validate import leakage
    for tid in task.metadata["fail_to_pass"]:
        assert tid.split("::")[-1] not in task.prompt and tid.split("::")[0] not in task.prompt
    result = leakage.analyze(task, task.metadata["fail_to_pass"], strict_prompt_asserts=True)
    assert result["ok"] and not result["warnings"], result["findings"]


def test_snapshot_excludes_feature_and_history_folders():
    files = bundled_repo("shopcart").files
    assert not any(p.startswith(("features/", "history/")) for p in files)
