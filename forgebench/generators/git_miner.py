"""Bug-fix tasks MINED from real git history (owner: F3).

SWE-bench style: a commit that fixes a bug *and* adds or changes tests is a
ready-made task. For every non-merge commit the miner applies

* a **message heuristic** (``fix``, ``bug``, ``regression``, ``hotfix``, ``crash``,
  ``broken``, ``wrong``, ``incorrect`` ...; reverts and merges are skipped), and
* the **source + tests rule**: the commit must change at least one source module
  and at least one test file, and must not delete source modules.

Each candidate is then executed: the parent tree is the workspace, the commit's
versions of its changed test files are the hidden tests, its versions of the
changed source modules are the reference. FAIL_TO_PASS = tests in the changed
test files that fail on the parent and pass after the fix; PASS_TO_PASS = every
test that passes both before and after. Candidates without FAIL_TO_PASS tests
are dropped (and recorded in ``self.rejected`` with the reason).

``GitMinerGenerator(repo_paths=None)`` replays the bundled demo histories
(``seeds/repos/<repo>/history/history.json``) into temporary git repositories:
commits are derived by undoing each recorded commit from the shipped tree, with
fixed dates and a neutral author so commit ids are reproducible. Give
``repo_paths`` to mine local git repositories instead.
"""
from __future__ import annotations

import copy
import difflib
import json
import os
import random
import re
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from ..io import stable_task_id
from ..models import FileBlob, Language, Origin, Task, TaskKind, TestSpec
from .repo_utils import (
    DEFAULT_MAX_FILE_BYTES,
    LICENSE_FILE_NAMES,
    git_provenance,
    add_pythonpath_ini,
    IGNORE_DIRS,
    MANIFEST_NAME,
    GitCommit,
    GitRepo,
    RepoError,
    Variant,
    _keep_file,
    bundled_repo,
    bundled_repo_paths,
    detect_license,
    detect_pythonpath,
    git_env,
    is_source_module,
    is_test_file,
    is_test_path,
    pytest_command,
    describe_divergence,
    enclosing_function,
    function_spans,
    module_name_for,
    probe_divergence,
    rmtree_robust,
    run_variants,
)

__all__ = ["GitMinerGenerator", "FIX_PATTERN", "is_fix_message", "clean_subject", "history_states", "build_demo_repo"]

GENERATOR_NAME = "git_miner"

FIX_PATTERN = re.compile(
    r"\b(fix(e[sd]|ing)?|bug(s|fix)?|regression|hot-?fix|crash(es|ed)?|broken|wrong|incorrect|"
    r"(closes|fixes|resolves) #\d+)\b", re.I)
SKIP_PATTERN = re.compile(r"^\s*(revert|merge)\b", re.I)


def is_fix_message(subject: str, body: str = "") -> bool:
    """SZZ-style message heuristic for bug-fixing commits."""
    if SKIP_PATTERN.search(subject):
        return False
    return bool(FIX_PATTERN.search(subject) or FIX_PATTERN.search(body))


# ----------------------------------------------------------- demo history

def _drop_test_functions(source: str, names: Sequence[str], where: str) -> str:
    import ast
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    spans = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names:
            start = min([node.lineno] + [d.lineno for d in node.decorator_list]) - 1
            spans.append((start, node.end_lineno))
    if len(spans) != len(set(names)):
        raise RepoError(f"history: test(s) {sorted(names)} not found in {where}")
    for start, end in sorted(spans, reverse=True):
        while end < len(lines) and not lines[end].strip():
            end += 1
        del lines[start:end]
    return "".join(lines)


def history_states(final_files: Dict[str, str], history: Dict[str, Any]) -> List[Dict[str, str]]:
    """Tree states ``[initial, after commit 1, ..., after commit N == final_files]``."""
    commits = history.get("commits", [])
    states = [dict(final_files)]
    for index in range(len(commits) - 1, -1, -1):
        commit = commits[index]
        files = dict(states[0])
        for edit in commit.get("edits", []):
            path, before, after = edit["file"], edit["before"], edit["after"]
            text = files.get(path)
            if text is None or text.count(after) != 1:
                raise RepoError(f"history commit {index + 1}: 'after' text must occur once in {path}")
            files[path] = text.replace(after, before, 1)
        for path, names in sorted(commit.get("adds_tests", {}).items()):
            files[path] = _drop_test_functions(files[path], names, path)
        states.insert(0, files)
    return states


def _write_tree(root: str, files: Dict[str, str], previous: Dict[str, str]) -> None:
    for rel in sorted(set(previous) - set(files)):
        os.remove(os.path.join(root, *rel.split("/")))
    for rel, text in sorted(files.items()):
        if previous.get(rel) == text:
            continue
        dest = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)


def build_demo_repo(repo_dir: Path, dest: str) -> str:
    """Replay ``repo_dir/history/history.json`` into a new git repository at ``dest``; returns its path."""
    history = json.loads((Path(repo_dir) / "history" / "history.json").read_text(encoding="utf-8"))
    final_files = dict(bundled_repo(Path(repo_dir).name).files)
    states = history_states(final_files, history)
    os.makedirs(dest, exist_ok=True)
    home = os.path.join(dest, ".fb_home")
    os.makedirs(home, exist_ok=True)
    work = os.path.join(dest, "repo")
    os.makedirs(work, exist_ok=True)
    repo = GitRepo(work, env=git_env(home))
    repo.run("init", "-q")
    entries = [history.get("initial", {"message": "Initial import", "date": "2025-01-01T00:00:00+00:00"})]
    entries += history.get("commits", [])
    previous: Dict[str, str] = {}
    for state, entry in zip(states, entries):
        _write_tree(work, state, previous)
        previous = state
        message = entry["message"] + (("\n\n" + entry["body"]) if entry.get("body") else "")
        env = git_env(home, date=entry.get("date"))
        repo.run("add", "-A", env=env)
        repo.run("commit", "-q", "--allow-empty", "-m", message, env=env)
    return work


# ------------------------------------------------------------------ mining

def _keep(rel: str, text: Optional[str]) -> bool:
    if text is None:
        return False
    parts = PurePosixPath(rel).parts
    if any(part in IGNORE_DIRS for part in parts[:-1]) or rel == MANIFEST_NAME:
        return False
    return _keep_file(rel, len(text.encode("utf-8")), DEFAULT_MAX_FILE_BYTES)


def _tree(repo: GitRepo, rev: str) -> Dict[str, str]:
    paths = [p for p in repo.ls_tree(rev) if not PurePosixPath(p).parts[0].startswith(".git")]
    contents = repo.read_files(rev, paths)
    return {p: t for p, t in sorted(contents.items()) if _keep(p, t)}


def _added_lines(before: str, after: str) -> List[str]:
    out = []
    for line in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0):
        if line.startswith("+") and not line.startswith("+++"):
            stripped = line[1:].strip()
            if len(stripped) >= 6:
                out.append(stripped)
    return out


class GitMinerGenerator:
    """Mine bug-fix commits (message heuristic + source-and-tests rule + executed F2P)."""

    name = GENERATOR_NAME

    def __init__(self, repo_paths: Optional[Sequence[Union[str, Path]]] = None, *, max_commits: int = 500,
                 variant_timeout_s: float = 60.0) -> None:
        self.repo_paths = [Path(p) for p in repo_paths] if repo_paths is not None else None
        self.max_commits = max_commits
        self.variant_timeout_s = variant_timeout_s
        self.rejected: List[Dict[str, Any]] = []
        self._cache: Optional[List[Task]] = None

    # ----------------------------------------------------------------- public
    def generate(self, n: int, seed: int = 0) -> List[Task]:
        """Up to ``n`` mined tasks. Order: oldest fix first, shuffled by ``seed`` (``seed=0`` keeps history order)."""
        if n <= 0:
            return []
        if self.repo_paths is not None and self._cache is None:
            # outside repositories: mine newest fixes first and stop once each repo gave its share (their
            # histories can hold dozens of candidates, each costing two full-suite runs)
            share = -(-n // max(1, len(self.repo_paths))) + 1
            tasks = []
            for path in self.repo_paths:
                tasks += self.mine(path, limit=share)
        else:
            tasks = list(self.mine_all())
        if seed:
            random.Random(seed).shuffle(tasks)
        out = []
        for task in tasks[:n]:
            clone = copy.deepcopy(task)
            clone.source = dict(clone.source, seed=int(seed))
            out.append(clone)
        return out

    def mine_all(self) -> List[Task]:
        if self._cache is None:
            tasks: List[Task] = []
            if self.repo_paths is None:
                for repo_dir in bundled_repo_paths():
                    if not (repo_dir / "history" / "history.json").is_file():
                        continue
                    tmp = tempfile.mkdtemp(prefix="fb_f3_git_")
                    try:
                        work = build_demo_repo(repo_dir, tmp)
                        tasks += self.mine(work, name=repo_dir.name, bundled=True)
                    finally:
                        rmtree_robust(tmp)
            else:
                for path in self.repo_paths:
                    tasks += self.mine(path)
            self._cache = tasks
        return list(self._cache)

    def candidates(self, repo: GitRepo) -> List[Tuple[GitCommit, List[Tuple[str, str]]]]:
        """Commits that pass the message heuristic and the source + tests rule (oldest first)."""
        found = []
        for commit in reversed(repo.log(max_count=self.max_commits)):
            if not commit.parents:
                continue
            if not is_fix_message(commit.subject, commit.body):
                continue
            changes = repo.changed_files(commit.sha)
            src = [p for s, p in changes if p.endswith(".py") and is_source_module(p)]
            tests = [p for s, p in changes if is_test_file(p)]
            deleted_src = [p for s, p in changes if s == "D" and p in src]
            if not src or not tests:
                self.rejected.append({"commit": commit.sha[:12], "subject": commit.subject,
                                      "reason": "does not change both source and tests"})
                continue
            if deleted_src:
                self.rejected.append({"commit": commit.sha[:12], "subject": commit.subject,
                                      "reason": "deletes source modules"})
                continue
            found.append((commit, changes))
        return found

    def mine(self, path: Union[str, Path], *, name: Optional[str] = None, bundled: bool = False,
             limit: Optional[int] = None) -> List[Task]:
        """Tasks from one repository, oldest fix first; with ``limit``, the newest ``limit`` working fixes."""
        repo = GitRepo(path)
        if not GitRepo.available() or not repo.is_repo():
            raise RepoError(f"not a git repository: {path}")
        repo_name = name or Path(path).resolve().name
        tasks = []
        cands = self.candidates(repo)
        if limit is not None:
            cands = list(reversed(cands))
        for commit, changes in cands:
            if limit is not None and len(tasks) >= limit:
                break
            task = self._task(repo, repo_name, commit, changes, bundled)
            if task is not None:
                tasks.append(task)
        return tasks if limit is None else list(reversed(tasks))

    # ---------------------------------------------------------------- per commit
    def _task(self, repo: GitRepo, repo_name: str, commit: GitCommit, changes: List[Tuple[str, str]],
              bundled: bool) -> Optional[Task]:
        parent = commit.parents[0]
        before = _tree(repo, parent)
        after = _tree(repo, commit.sha)
        src = sorted(p for s, p in changes if p.endswith(".py") and is_source_module(p) and p in after)
        test_files = sorted(p for s, p in changes if is_test_file(p) and p in after)
        hidden = {p: after[p] for p in test_files}
        # test helpers / conftest changed by the commit travel with the hidden tests
        for s, p in changes:
            if p in after and is_test_path(p) and not is_test_file(p):
                hidden[p] = after[p]
        reference = {p: after[p] for p in src}
        pythonpath = detect_pythonpath(after)
        if not bundled:
            before, after = add_pythonpath_ini(before, pythonpath), add_pythonpath_ini(after, pythonpath)
        original, fixed = run_variants(before, [Variant("original", write=dict(hidden)),
                                                Variant("reference", write={**hidden, **reference})],
                                       sys_path=pythonpath, variant_timeout_s=self.variant_timeout_s)
        in_changed = lambda tid: tid.split("::", 1)[0] in test_files  # noqa: E731
        f2p = sorted(t for t, o in original.outcomes.items()
                     if in_changed(t) and o in ("failed", "error") and fixed.outcomes.get(t) == "passed")
        p2p = sorted(t for t, o in original.outcomes.items() if o == "passed" and fixed.outcomes.get(t) == "passed")
        failing = sorted(t for t, o in fixed.outcomes.items() if o != "passed" and o not in ("skipped",))
        # a test outside the commit's test files that fails before AND after the fix is a pre-existing
        # (usually environment) failure, not something the fix broke: quarantine it with its reason
        quarantined = {} if bundled else {
            t: "fails before and after the fix: " + ((fixed.messages.get(t) or "").strip().splitlines() or [""])[0][:120]
            for t in failing if not in_changed(t) and original.outcomes.get(t) in ("failed", "error")}
        broken = [t for t in failing if t not in quarantined]
        if not f2p:
            self.rejected.append({"commit": commit.sha[:12], "subject": commit.subject,
                                  "reason": "no test fails before and passes after the fix"})
            return None
        if broken or fixed.collect_errors:
            self.rejected.append({"commit": commit.sha[:12], "subject": commit.subject,
                                  "reason": f"suite not green after the fix: {broken[:3]}"})
            return None
        added = [line for p in src for line in _added_lines(before.get(p, ""), after[p])]
        div = _probe(before, hidden, reference, f2p, pythonpath)
        modules = [m for m in (module_name_for(p, pythonpath) for p in src) if m]
        prompt = _prompt(repo_name, commit, f2p, original.messages, div, added, modules)
        license_id = detect_license(after)
        if bundled:
            license_id = bundled_repo(repo_name).license
        domain = bundled_repo(repo_name).domain if bundled else "software"
        task = Task(
            task_id="",
            kind=TaskKind.BUG_FIX,
            language=Language.PYTHON,
            origin=Origin.MINED,
            title=f"[{repo_name}] {commit.subject}",
            prompt=prompt,
            workspace=[FileBlob(p, t) for p, t in sorted(before.items())],
            reference_solution=[FileBlob(p, t) for p, t in sorted(reference.items())],
            tests=TestSpec(framework="pytest", files=[FileBlob(p, t) for p, t in sorted(hidden.items())],
                           command=pytest_command(after, pythonpath) + _deselect(quarantined), timeout_s=120),
            tags=["mined", domain, f"repo:{repo_name}", "kind:bug_fix", "repo-level"],
            source={
                "generator": GENERATOR_NAME,
                "seed": 0,
                "repo": repo_name,
                "commit": commit.sha,
                "parent": parent,
                "path": src[0],
                "license": license_id or "unknown",
                "bundled": bundled,
                **({} if bundled else _outside_source(repo, after, quarantined)),
            },
            metadata={
                "fail_to_pass": f2p,
                "pass_to_pass": p2p,
                "files_touched": src,
                "domain": domain,
                "entrypoint": src[0],
                "commit": {"sha": commit.sha, "parent": parent, "subject": commit.subject},
                "mining": {"message_rule": FIX_PATTERN.pattern, "changed_tests": test_files,
                           "changed_source": src},
                "difficulty_knobs": {"fail_to_pass": len(f2p), "files_touched": len(src),
                                     "lines_added": len(added)},
                **({"quarantined_tests": dict(sorted(quarantined.items()))} if quarantined else {}),
            },
        )
        task.task_id = stable_task_id(task)
        return task


_PREFIX = re.compile(r"^\s*((fix(e[sd])?|bug(fix)?|hot-?fix)\b\s*[:(\-]?\s*|\[(fix|bug)\]\s*)", re.I)


def _deselect(quarantined: Dict[str, str]) -> List[str]:
    out: List[str] = []
    for tid in sorted(quarantined):
        out += ["--deselect", tid]
    return out


def _outside_source(repo: GitRepo, after: Dict[str, str], quarantined: Dict[str, str]) -> Dict[str, Any]:
    """Provenance extras for a task mined from an outside repository (URL, licence file, quarantine count)."""
    out: Dict[str, Any] = {}
    _sha, remote = git_provenance(repo.path)
    if remote:
        out["url"] = remote
    lic = next((n for n in LICENSE_FILE_NAMES if n in after), None)
    if lic:
        out["license_file"] = lic
    if quarantined:
        out["quarantined_tests"] = len(quarantined)
    return out


def clean_subject(subject: str) -> str:
    """``"Fix: ISBN-10 codes ..."`` -> ``"ISBN-10 codes ..."`` (issue-title style)."""
    text = _PREFIX.sub("", subject).strip() or subject.strip()
    first = text.split(" ", 1)[0]
    return text if re.search(r"[(_.]", first) else text[:1].upper() + text[1:]


def _changed_functions(before: str, after: str) -> List[str]:
    spans = function_spans(after)
    found: List[str] = []
    matcher = difflib.SequenceMatcher(a=before.splitlines(), b=after.splitlines(), autojunk=False)
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        for line in range(j1 + 1, max(j1 + 1, j2) + 1):
            name = enclosing_function(spans, line)
            if name and name not in found:
                found.append(name)
    return found


def _probe(before: Dict[str, str], hidden: Dict[str, str], reference: Dict[str, str], f2p: List[str],
           pythonpath: List[str]) -> Optional[Dict[str, Any]]:
    targets: List[Tuple[str, str]] = []
    rest: List[Tuple[str, str]] = []
    for path in sorted(reference):
        module = module_name_for(path, pythonpath)
        if module is None:
            continue
        changed = _changed_functions(before.get(path, ""), reference[path])
        targets += [(module, q) for q in changed]
        rest += [(module, q) for q, _, _ in function_spans(reference[path]) if q not in changed]
    try:
        return probe_divergence(before, dict(hidden), {**hidden, **reference}, f2p, targets + rest,
                                sys_path=pythonpath)
    except Exception:  # noqa: BLE001 - fall back to prose
        return None


def _prompt(repo_name: str, commit: GitCommit, f2p: List[str], messages: Dict[str, str],
            div: Optional[Dict[str, Any]], added: List[str], modules: List[str]) -> str:
    """An issue in words: the reported problem, observed vs expected behaviour; never tests or the fix."""
    def leaks(text: str) -> bool:
        return any(line in text for line in added)

    subject = clean_subject(commit.subject)
    if leaks(subject):
        subject = "A regression was reported"
    lines = [f"# Issue: {subject}", "", f"**Codebase:** `{repo_name}`", "", "## What happens"]
    sentence = describe_divergence(div) if div is not None else ""
    if sentence and not leaks(sentence):
        lines += ["A minimal reproduction:", "", sentence]
    else:
        where = ", ".join(f"`{m}`" for m in modules) or "the library"
        lines += [f"The behaviour described in the title is broken in {where}."]
    kinds = sorted({(m or "").split(":", 1)[0].strip() for m in messages.values()} -
                   {"", "AssertionError", "assert", "Failed"})
    kinds = [k for k in kinds if k.isidentifier()]
    if kinds:
        lines += ["", "Affected scenarios fail with: " + ", ".join(f"`{k}`" for k in kinds) + "."]
    lines += ["", "## Expected behaviour",
              "The scenario works as described; everything that works today keeps working.", "", "## Notes",
              "- Fix the library code. Hidden acceptance tests reproduce the issue and will be run against your change."]
    return "\n".join(lines).strip() + "\n"
