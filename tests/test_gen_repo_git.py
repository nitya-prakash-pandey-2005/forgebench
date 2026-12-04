"""GitMinerGenerator: bug-fix commits mined from git history (owner: F3)."""
from __future__ import annotations

import os

import pytest

from forgebench.validate import leakage

from forgebench.generators.git_miner import GitMinerGenerator, build_demo_repo, is_fix_message
from forgebench.generators.repo_utils import GitRepo, SEEDS_REPOS_DIR, git_env, rmtree_robust, verify_tasks
from forgebench.models import Origin, TaskKind

pytestmark = pytest.mark.skipif(not GitRepo.available(), reason="git not installed")


@pytest.fixture(scope="module")
def mined():
    gen = GitMinerGenerator()
    return gen, gen.generate(50)


def test_message_heuristic():
    assert is_fix_message("Fix: ISBN-10 codes ending in X are rejected")
    assert is_fix_message("Catalogue search misses titles (regression)")
    assert is_fix_message("Bug: reserving exactly the remaining stock raises")
    assert not is_fix_message("docs: README wording")
    assert not is_fix_message("Revert \"Fix allocate\"")
    assert not is_fix_message("prefix handling")


def test_bundled_history_mines_every_fix_commit(mined):
    gen, tasks = mined
    assert len(tasks) == 6
    subjects = [t.metadata["commit"]["subject"] for t in tasks]
    assert any("ISBN-10" in s for s in subjects) and any("allocate" in s for s in subjects)
    assert {t.source["repo"] for t in tasks} == {"shopcart", "lendlib"}
    rejected = {r["subject"]: r["reason"] for r in gen.rejected}
    assert rejected.get("Fix typo in README") == "does not change both source and tests"
    for task in tasks:
        meta = task.metadata
        assert task.kind is TaskKind.BUG_FIX and task.origin is Origin.MINED
        assert task.task_id.startswith("mined-")
        assert meta["fail_to_pass"] and meta["pass_to_pass"]
        assert all(t.split("::")[0] in meta["mining"]["changed_tests"] for t in meta["fail_to_pass"])
        assert len(task.source["commit"]) == 40 and task.source["license"] == "MIT"
        assert not any(b.path.startswith(".git") for b in task.workspace)
        for ref in task.reference_solution:
            fixed_lines = set(ref.content.splitlines()) - {line for b in task.workspace if b.path == ref.path
                                                          for line in b.content.splitlines()}
            assert not any(len(line.strip()) >= 6 and line.strip() in task.prompt for line in fixed_lines)
        for tid in meta["fail_to_pass"]:
            assert tid.split("::")[-1] not in task.prompt and tid.split("::")[0] not in task.prompt
        assert "def test_" not in task.prompt and "assert " not in task.prompt
        result = leakage.analyze(task, meta["fail_to_pass"], strict_prompt_asserts=True)
        assert result["ok"] and not result["warnings"], result["findings"]


def test_mined_tasks_verify_for_real(mined):
    _, tasks = mined
    reports = verify_tasks(tasks)
    assert all(r["ok"] for r in reports), [r["problems"][:2] for r in reports if not r["ok"]]


def test_replay_is_reproducible(tmp_path):
    shas = []
    for name in ("a", "b"):
        work = build_demo_repo(SEEDS_REPOS_DIR / "lendlib", str(tmp_path / name))
        shas.append(GitRepo(work).head())
    assert shas[0] and shas[0] == shas[1]
    a = [t.task_id for t in GitMinerGenerator().generate(10)]
    assert a == [t.task_id for t in GitMinerGenerator().generate(10)]


def _commit(repo, message, files, date):
    for rel, text in files.items():
        path = os.path.join(repo.path, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    env = git_env(os.path.dirname(repo.path), date=date)
    repo.run("add", "-A", env=env)
    repo.run("commit", "-q", "-m", message, env=env)


def test_any_local_git_repo(tmp_path):
    work = tmp_path / "proj"
    work.mkdir()
    repo = GitRepo(work, env=git_env(str(tmp_path)))
    repo.run("init", "-q")
    _commit(repo, "initial", {
        "pkg/__init__.py": "",
        "pkg/text.py": "def shout(s):\n    return s.upper()\n\n\ndef initials(name):\n    return name[0]\n",
        "tests/test_text.py": "from pkg.text import shout\n\n\ndef test_shout():\n    assert shout('a') == 'A'\n",
    }, "2025-01-01T10:00:00+00:00")
    _commit(repo, "Fix initials for multi-word names", {
        "pkg/text.py": "def shout(s):\n    return s.upper()\n\n\ndef initials(name):\n"
                       "    return ''.join(part[0] for part in name.split())\n",
        "tests/test_text.py": "from pkg.text import initials, shout\n\n\ndef test_shout():\n    assert shout('a') == 'A'\n"
                              "\n\ndef test_initials():\n    assert initials('Ada Lovelace') == 'AL'\n",
    }, "2025-01-02T10:00:00+00:00")
    _commit(repo, "feat: nothing to see", {"pkg/extra.py": "X = 1\n"}, "2025-01-03T10:00:00+00:00")
    tasks = GitMinerGenerator([work]).generate(5)
    assert len(tasks) == 1
    task = tasks[0]
    assert task.metadata["fail_to_pass"] == ["tests/test_text.py::test_initials"]
    assert task.metadata["pass_to_pass"] == ["tests/test_text.py::test_shout"]
    assert verify_tasks(tasks)[0]["ok"]
    rmtree_robust(work / ".git")
