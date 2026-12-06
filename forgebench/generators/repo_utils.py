"""Shared helpers for the codebase-level generators (owner: F3).

Used by :mod:`repo_feature`, :mod:`repo_bug` and :mod:`git_miner`:

* **Repository snapshots** - :func:`load_repo` reads a local repository into a
  :class:`RepoSnapshot` (sorted POSIX paths -> text, ``\\n`` newlines) with
  ignore rules (VCS dirs, virtualenvs, caches, build output, binaries) and hard
  size caps, classifies files into source modules / test files / support files,
  detects the licence and the ``src``-layout import path.
* **Pytest batch driver** - :func:`run_variants` materialises a workspace once in
  a temp dir and runs pytest *in one subprocess* for many file-level variants
  (e.g. base vs. reference, or one variant per injected bug). Each variant gets
  per-test outcomes, short crash messages and, optionally, per-test line coverage
  collected with a tiny ``sys.settrace`` tracer. A watchdog thread interrupts a
  variant that hangs (infinite-loop bugs) and the parent resumes after a crash.
* **Static helpers** - test-id enumeration by AST, function spans, humanised test
  names, licence detection, git plumbing (:class:`GitRepo`).

Everything is stdlib-only and deterministic: sorted iteration, no wall clock in
any produced content, no randomness.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

__all__ = [
    "SEEDS_REPOS_DIR", "RepoSnapshot", "RepoError", "RepoTooLargeError", "load_repo", "bundled_repo_paths",
    "bundled_repo", "collect_files", "is_test_path", "is_test_file", "is_source_module", "detect_license", "git_provenance", "add_pythonpath_ini", "has_pytest_config",
    "detect_pythonpath", "pytest_command", "static_test_ids", "function_spans", "enclosing_function",
    "humanize_test_name", "Variant", "VariantResult", "run_variants", "GitRepo", "GitCommit", "git_env",
    "rmtree_robust", "content_digest", "split_files", "verify_task", "verify_tasks", "probe_divergence", "describe_divergence",
    "module_name_for",
]

HERE = Path(__file__).resolve().parent
SEEDS_REPOS_DIR = HERE / "seeds" / "repos"
MANIFEST_NAME = "forgebench_repo.json"

IGNORE_DIRS = frozenset({
    ".git", ".hg", ".svn", "__pycache__", ".venv", "venv", "env", ".env", ".tox", ".nox", "node_modules",
    "build", "dist", ".eggs", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".idea", ".vscode",
    "site-packages", ".ipynb_checkpoints", "htmlcov", ".hypothesis", ".benchmarks",
})
#: Text files kept in a workspace besides ``.py`` (repo config, docs, small test data).
CONFIG_FILES = frozenset({"pyproject.toml", "setup.cfg", "setup.py", "pytest.ini", "tox.ini", "conftest.py",
                          "requirements.txt", "MANIFEST.in"})
DOC_PREFIXES = ("readme", "license", "licence", "copying", "changelog", "changes", "history", "notice")
DATA_SUFFIXES = frozenset({".json", ".txt", ".csv", ".tsv", ".yaml", ".yml", ".ini", ".cfg", ".toml", ".md",
                           ".rst", ".xml", ".html", ".sql"})
TEST_DIR_NAMES = frozenset({"tests", "test", "testing"})
NON_SOURCE_TOP_DIRS = frozenset({"docs", "doc", "examples", "example", "scripts", "benchmarks", "bench", "tools",
                                 "ci", ".github", "contrib", "demo", "demos"})
NON_SOURCE_FILES = frozenset({"setup.py", "noxfile.py", "fabfile.py", "conftest.py", "manage.py"})

DEFAULT_MAX_FILE_BYTES = 512_000
DEFAULT_MAX_TOTAL_BYTES = 3_000_000
DEFAULT_MAX_FILES = 600


class RepoError(RuntimeError):
    """A repository cannot be used (missing, unreadable, no tests ...)."""


class RepoTooLargeError(RepoError):
    """The repository exceeds the configured size caps."""


# ---------------------------------------------------------------- classification

def _parts(rel: str) -> Tuple[str, ...]:
    return PurePosixPath(rel).parts


def is_test_path(rel: str) -> bool:
    """True for anything that belongs to the test suite (test files, conftest, test helpers/data)."""
    parts = _parts(rel)
    if not parts:
        return False
    name = parts[-1]
    if name == "conftest.py":
        return True
    if name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py")):
        return True
    return any(part in TEST_DIR_NAMES for part in parts[:-1])


def is_test_file(rel: str) -> bool:
    """True for a pytest-collectable test module (``test_*.py`` / ``*_test.py``)."""
    name = _parts(rel)[-1] if rel else ""
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def is_source_module(rel: str) -> bool:
    """True for an importable source module that bugs may be injected into."""
    parts = _parts(rel)
    if not parts or not parts[-1].endswith(".py") or is_test_path(rel):
        return False
    if parts[-1] in NON_SOURCE_FILES or parts[0] in NON_SOURCE_TOP_DIRS:
        return False
    return True


def _keep_file(rel: str, size: int, max_file_bytes: int) -> bool:
    if size > max_file_bytes:
        return False
    name = _parts(rel)[-1]
    lower = name.lower()
    if name.endswith(".py") or name in CONFIG_FILES:
        return True
    if len(_parts(rel)) == 1 and lower.startswith(DOC_PREFIXES):
        return True
    suffix = PurePosixPath(name).suffix.lower()
    return is_test_path(rel) and suffix in DATA_SUFFIXES and size <= 64_000


def collect_files(root: os.PathLike, *, exclude: Iterable[str] = (), max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
                  max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES, max_files: int = DEFAULT_MAX_FILES) -> Dict[str, str]:
    """Read the text files of a repository that a task workspace needs.

    Skips VCS / virtualenv / cache / build directories, binaries, undecodable
    files and files over ``max_file_bytes``. Newlines are normalised to ``\\n``.
    Raises :class:`RepoTooLargeError` past ``max_files`` / ``max_total_bytes``.
    """
    base = Path(root).resolve()
    if not base.is_dir():
        raise RepoError(f"not a directory: {root}")
    excluded = {str(PurePosixPath(e.replace("\\", "/"))).strip("/") for e in exclude}
    files: Dict[str, str] = {}
    total = 0
    for dirpath, dirnames, filenames in os.walk(base):
        rel_dir = Path(dirpath).relative_to(base).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir
        keep_dirs = []
        for d in sorted(dirnames):
            rel = f"{rel_dir}/{d}" if rel_dir else d
            if d in IGNORE_DIRS or d.endswith(".egg-info") or rel in excluded:
                continue
            if os.path.islink(os.path.join(dirpath, d)):
                continue
            keep_dirs.append(d)
        dirnames[:] = keep_dirs
        for name in sorted(filenames):
            rel = f"{rel_dir}/{name}" if rel_dir else name
            if rel in excluded:
                continue
            path = os.path.join(dirpath, name)
            if os.path.islink(path):
                continue
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            if not _keep_file(rel, size, max_file_bytes):
                continue
            try:
                raw = Path(path).read_bytes()
            except OSError:
                continue
            if b"\0" in raw:
                continue
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                continue
            text = text.replace("\r\n", "\n").replace("\r", "\n")
            total += len(text.encode("utf-8"))
            files[rel] = text
            if len(files) > max_files:
                raise RepoTooLargeError(f"{root}: more than {max_files} files (cap)")
            if total > max_total_bytes:
                raise RepoTooLargeError(f"{root}: more than {max_total_bytes} bytes of text (cap)")
    return dict(sorted(files.items()))


# --------------------------------------------------------------------- licences

LICENSE_FILE_NAMES = ("LICENSE", "LICENSE.txt", "LICENSE.md", "LICENSE.rst", "LICENCE", "LICENCE.txt",
                      "LICENCE.md", "COPYING", "COPYING.txt", "COPYING.md")
_LICENSE_RULES: Sequence[Tuple[str, Sequence[str]]] = (
    ("AGPL-3.0", (r"GNU AFFERO GENERAL PUBLIC LICENSE",)),
    ("LGPL-3.0", (r"GNU LESSER GENERAL PUBLIC LICENSE", r"Version 3")),
    ("LGPL-2.1", (r"GNU LESSER GENERAL PUBLIC LICENSE",)),
    ("GPL-3.0", (r"GNU GENERAL PUBLIC LICENSE", r"Version 3")),
    ("GPL-2.0", (r"GNU GENERAL PUBLIC LICENSE",)),
    ("Apache-2.0", (r"Apache License", r"Version 2\.0")),
    ("MPL-2.0", (r"Mozilla Public License", r"2\.0")),
    ("BSD-3-Clause", (r"Redistribution and use in source and binary forms", r"(Neither the name|names of its\s+contributors)")),
    ("BSD-2-Clause", (r"Redistribution and use in source and binary forms",)),
    ("MIT", (r"Permission is hereby granted, free of charge",)),
    ("ISC", (r"Permission to use, copy, modify, and(/or)? distribute this software for any",)),
    ("Unlicense", (r"This is free and unencumbered software released into the public domain",)),
    ("CC0-1.0", (r"CC0 1\.0 Universal",)),
    ("Zlib", (r"This software is provided 'as-is', without any express or implied",)),
)
_SPDX_RE = re.compile(r"SPDX-License-Identifier:\s*([A-Za-z0-9.+-]+)")
_PYPROJECT_LICENSE_RE = re.compile(r"^\s*license\s*=\s*(?:\{\s*text\s*=\s*)?[\"']([^\"']+)[\"']", re.M)
_CLASSIFIER_RE = re.compile(r"License :: OSI Approved :: ([A-Za-z0-9 .+-]+?)(?: License)?[\"'\n]")
_CLASSIFIER_MAP = {"MIT": "MIT", "Apache Software": "Apache-2.0", "BSD": "BSD-3-Clause", "ISC": "ISC",
                   "Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
                   "GNU General Public License v3 (GPLv3)": "GPL-3.0",
                   "GNU General Public License v2 (GPLv2)": "GPL-2.0"}


def _classify_license_text(text: str) -> Optional[str]:
    head = text[:8000]
    spdx = _SPDX_RE.search(head)
    if spdx:
        return spdx.group(1)
    for name, patterns in _LICENSE_RULES:
        if all(re.search(p, head, re.I) for p in patterns):
            return name
    return None


def detect_license(files: Mapping[str, str]) -> str:
    """SPDX-style licence id of a repository, or ``"unknown"``.

    Looks at top-level LICENSE/COPYING files first, then ``pyproject.toml`` /
    ``setup.cfg`` metadata and trove classifiers.
    """
    for name in LICENSE_FILE_NAMES:
        for rel, text in files.items():
            if rel.lower() == name.lower():
                found = _classify_license_text(text)
                if found:
                    return found
    for meta in ("pyproject.toml", "setup.cfg", "setup.py"):
        text = files.get(meta)
        if not text:
            continue
        match = _PYPROJECT_LICENSE_RE.search(text)
        if match and len(match.group(1)) <= 40:
            return match.group(1).strip()
        cls = _CLASSIFIER_RE.search(text)
        if cls:
            return _CLASSIFIER_MAP.get(cls.group(1).strip(), cls.group(1).strip())
    return "unknown"


def detect_pythonpath(files: Mapping[str, str]) -> List[str]:
    """Extra import roots the tests need (``["src"]`` for a src-layout package)."""
    roots = set()
    for rel in files:
        parts = _parts(rel)
        if len(parts) >= 3 and parts[0] == "src" and parts[-1] == "__init__.py":
            roots.add("src")
        elif len(parts) == 2 and parts[0] == "src" and parts[1].endswith(".py") and parts[1] != "__init__.py":
            roots.add("src")
    return sorted(roots)


def _ini_has_addopts(files: Mapping[str, str]) -> bool:
    for name in ("pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml"):
        text = files.get(name, "")
        if re.search(r"^\s*addopts\s*=", text, re.M):
            return True
    return False


#: Marker line of the ``pytest.ini`` ForgeBench adds to a src-layout workspace that has no pytest config.
PYTHONPATH_INI_MARKER = "# Added by ForgeBench: src-layout import root for the hidden tests."


def has_pytest_config(files: Mapping[str, str]) -> bool:
    """True if the workspace root carries its own pytest configuration (so pytest never looks above it)."""
    if "pytest.ini" in files:
        return True
    checks = (("tox.ini", r"^\[pytest\]"), ("setup.cfg", r"^\[tool:pytest\]"),
              ("pyproject.toml", r"^\[tool\.pytest(\.ini_options)?\]"))
    return any(re.search(rx, files.get(name, ""), re.M) for name, rx in checks)


def add_pythonpath_ini(files: Mapping[str, str], pythonpath: Sequence[str]) -> Dict[str, str]:
    """``files`` plus a minimal root ``pytest.ini`` setting ``pythonpath`` when the repo needs one and has none.

    pytest resolves the ``pythonpath`` option relative to the directory of the ini file it found. A src-layout
    repository without its own pytest config would otherwise pick up the sandbox's guard ``pytest.ini`` one level
    above the workspace, and ``-o pythonpath=src`` would point outside the workspace (``ModuleNotFoundError``).
    """
    out = dict(files)
    if pythonpath and not has_pytest_config(files):
        out["pytest.ini"] = "\n".join(["[pytest]", PYTHONPATH_INI_MARKER, "pythonpath = " + " ".join(pythonpath), ""])
    return dict(sorted(out.items()))


def pytest_command(files: Mapping[str, str], pythonpath: Sequence[str] = ()) -> List[str]:
    """The test command for a workspace: plain ``python -m pytest -q`` plus what the repo needs."""
    cmd = ["python", "-m", "pytest", "-q"]
    if pythonpath and PYTHONPATH_INI_MARKER not in files.get("pytest.ini", ""):
        cmd += ["-o", "pythonpath=" + " ".join(pythonpath)]
    if _ini_has_addopts(files):
        cmd += ["-o", "addopts="]
    return cmd


def content_digest(files: Mapping[str, str]) -> str:
    h = hashlib.sha256()
    for rel in sorted(files):
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(files[rel].encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


# --------------------------------------------------------------------- snapshot

@dataclass
class RepoSnapshot:
    """An in-memory copy of a repository, ready to become task workspaces."""

    name: str
    root: str
    files: Dict[str, str]
    license: str = "unknown"
    domain: str = "software"
    description: str = ""
    packages: List[str] = field(default_factory=list)
    pythonpath: List[str] = field(default_factory=list)
    bundled: bool = False
    manifest: Dict[str, Any] = field(default_factory=dict)
    commit: Optional[str] = None        # git HEAD of an outside repository (provenance); None for seeds / non-git
    remote: Optional[str] = None        # public https origin URL of an outside repository, if any
    license_file: Optional[str] = None  # top-level licence file the licence id was read from
    quarantined: Dict[str, str] = field(default_factory=dict)  # test id -> reason (slow / flaky), outside repos

    def deselect_args(self) -> List[str]:
        """pytest ``--deselect`` arguments for the quarantined tests (sorted, deterministic)."""
        out: List[str] = []
        for tid in sorted(self.quarantined):
            out += ["--deselect", tid]
        return out

    @property
    def digest(self) -> str:
        return content_digest(self.files)

    @property
    def test_files(self) -> List[str]:
        return [rel for rel in self.files if is_test_file(rel)]

    @property
    def test_paths(self) -> List[str]:
        """Everything that belongs to the test suite (tests, conftest, helpers, data)."""
        return [rel for rel in self.files if is_test_path(rel)]

    @property
    def source_modules(self) -> List[str]:
        return [rel for rel in self.files if is_source_module(rel)]

    @property
    def test_command(self) -> List[str]:
        return pytest_command(self.files, self.pythonpath) + self.deselect_args()

    def without_tests(self) -> Dict[str, str]:
        return {rel: text for rel, text in self.files.items() if not is_test_path(rel)}

    def tests_only(self) -> Dict[str, str]:
        return {rel: text for rel, text in self.files.items() if is_test_path(rel)}


def _read_manifest(root: Path) -> Dict[str, Any]:
    path = root / MANIFEST_NAME
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _guess_packages(files: Mapping[str, str], pythonpath: Sequence[str]) -> List[str]:
    found = set()
    for rel in files:
        parts = _parts(rel)
        if parts and parts[-1] == "__init__.py":
            if len(parts) == 2 and not is_test_path(rel):
                found.add(parts[0])
            elif len(parts) == 3 and parts[0] in pythonpath:
                found.add(parts[1])
    return sorted(found)


def load_repo(path: os.PathLike, name: Optional[str] = None, *, max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
              max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES, max_files: int = DEFAULT_MAX_FILES) -> RepoSnapshot:
    """Snapshot a local repository (bundled seed repos carry a ``forgebench_repo.json`` manifest)."""
    root = Path(path).resolve()
    if not root.is_dir():
        raise RepoError(f"repository not found: {path}")
    manifest = _read_manifest(root)
    exclude = list(manifest.get("exclude", []))
    files = collect_files(root, exclude=exclude, max_file_bytes=max_file_bytes,
                          max_total_bytes=max_total_bytes, max_files=max_files)
    if not files:
        raise RepoError(f"no usable text files in {path}")
    pythonpath = list(manifest.get("pythonpath", detect_pythonpath(files)))
    if not manifest:
        files = add_pythonpath_ini(files, pythonpath)
    license_id = manifest.get("license") or detect_license(files)
    bundled = False
    try:
        root.relative_to(SEEDS_REPOS_DIR.resolve())
        bundled = True
    except ValueError:
        pass
    commit = remote = None
    if not bundled:
        commit, remote = git_provenance(root)
    return RepoSnapshot(
        name=str(name or manifest.get("name") or root.name),
        root=str(root),
        files=files,
        license=str(license_id),
        domain=str(manifest.get("domain", "software")),
        description=str(manifest.get("description", "")),
        packages=list(manifest.get("packages", _guess_packages(files, pythonpath))),
        pythonpath=pythonpath,
        bundled=bundled,
        manifest=manifest,
        commit=commit,
        remote=remote,
        license_file=next((n for n in LICENSE_FILE_NAMES if n in files), None),
    )


def git_provenance(root: os.PathLike) -> Tuple[Optional[str], Optional[str]]:
    """``(HEAD sha, public https origin)`` when ``root`` is the top level of a git work tree, else ``(None, None)``.

    Only the repository's own top level counts: a folder nested inside some other repository (for example the
    bundled seed apps inside the ForgeBench checkout) gets no commit, so its tasks stay byte-identical across
    ForgeBench commits. Credentials embedded in a remote URL are never recorded.
    """
    if shutil.which("git") is None:
        return None, None
    repo = GitRepo(root)
    try:
        top = repo.run("rev-parse", "--show-toplevel", check=True).decode("utf-8", "replace").strip()
    except (RepoError, OSError, subprocess.SubprocessError):
        return None, None
    if not top or os.path.normcase(str(Path(top).resolve())) != os.path.normcase(str(Path(root).resolve())):
        return None, None
    sha = repo.head()
    remote: Optional[str] = None
    try:
        url = repo.run("config", "--get", "remote.origin.url", check=False).decode("utf-8", "replace").strip()
    except (OSError, subprocess.SubprocessError):
        url = ""
    if url.startswith("https://") and "@" not in url.split("/", 3)[2]:
        remote = url[:-4] if url.endswith(".git") else url
    return sha, remote


def bundled_repo_paths() -> List[Path]:
    """Every bundled seed repository (directories with a manifest), sorted by name."""
    if not SEEDS_REPOS_DIR.is_dir():
        return []
    return sorted(p for p in SEEDS_REPOS_DIR.iterdir() if (p / MANIFEST_NAME).is_file())


_BUNDLED_CACHE: Dict[str, RepoSnapshot] = {}


def bundled_repo(name: str) -> RepoSnapshot:
    """Snapshot of a bundled seed repo by name (cached per process; treat as read-only)."""
    if name not in _BUNDLED_CACHE:
        path = SEEDS_REPOS_DIR / name
        if not (path / MANIFEST_NAME).is_file():
            raise RepoError(f"unknown bundled repo {name!r}; known: {[p.name for p in bundled_repo_paths()]}")
        _BUNDLED_CACHE[name] = load_repo(path)
    return _BUNDLED_CACHE[name]


def split_files(files: Mapping[str, str]) -> Tuple[Dict[str, str], Dict[str, str]]:
    """``(non_test_files, test_suite_files)``."""
    tests = {rel: text for rel, text in files.items() if is_test_path(rel)}
    rest = {rel: text for rel, text in files.items() if rel not in tests}
    return rest, tests


# ------------------------------------------------------------------ AST helpers

def static_test_ids(files: Mapping[str, str]) -> List[str]:
    """Pytest node ids found by parsing test modules (no execution).

    Covers module-level ``test_*`` functions and ``test_*`` methods of ``Test*``
    classes. Parametrised tests are reported without their parameter suffix.
    """
    out: List[str] = []
    for rel in sorted(files):
        if not is_test_file(rel):
            continue
        try:
            tree = ast.parse(files[rel])
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                out.append(f"{rel}::{node.name}")
            elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                if any(isinstance(b, ast.FunctionDef) and b.name == "__init__" for b in node.body):
                    continue
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test"):
                        out.append(f"{rel}::{node.name}::{item.name}")
    return out


def function_spans(source: str) -> List[Tuple[str, int, int]]:
    """``(qualified_name, first_line, last_line)`` for every function / method, outermost first."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    spans: List[Tuple[str, int, int]] = []

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qual = f"{prefix}{child.name}"
                start = min([child.lineno] + [d.lineno for d in child.decorator_list])
                spans.append((qual, start, getattr(child, "end_lineno", child.lineno)))
                visit(child, qual + ".")
            elif isinstance(child, ast.ClassDef):
                visit(child, f"{prefix}{child.name}.")
            else:
                visit(child, prefix)

    visit(tree, "")
    return spans


def enclosing_function(spans: Sequence[Tuple[str, int, int]], lineno: int) -> Optional[str]:
    """Innermost function containing ``lineno``."""
    best: Optional[Tuple[str, int, int]] = None
    for span in spans:
        if span[1] <= lineno <= span[2] and (best is None or span[1] >= best[1]):
            best = span
    return best[0] if best else None


def humanize_test_name(nodeid: str) -> str:
    """``tests/test_cart.py::test_set_quantity_zero`` -> ``set quantity zero``."""
    name = nodeid.split("::")[-1]
    name = re.sub(r"\[.*\]$", "", name)
    if name.startswith("test_"):
        name = name[5:]
    elif name.startswith("test"):
        name = name[4:]
    return re.sub(r"\s+", " ", name.replace("_", " ")).strip()


# ------------------------------------------------------------------ filesystem

def _on_rm_error(func: Any, path: str, _exc: Any) -> None:  # pragma: no cover - platform dependent
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        func(path)
    except OSError:
        pass


def rmtree_robust(path: os.PathLike, attempts: int = 5) -> bool:
    """Delete a tree, clearing read-only bits (git objects on Windows) and retrying briefly."""
    target = str(path)
    for i in range(attempts):
        if not os.path.exists(target):
            return True
        try:
            if sys.version_info >= (3, 12):
                shutil.rmtree(target, onexc=_on_rm_error)
            else:  # pragma: no cover
                shutil.rmtree(target, onerror=_on_rm_error)
        except OSError:
            pass
        if not os.path.exists(target):
            return True
        time.sleep(0.05 * (2 ** i))
    shutil.rmtree(target, ignore_errors=True)
    return not os.path.exists(target)


def _write_tree(root: str, files: Mapping[str, str]) -> None:
    for rel, text in sorted(files.items()):
        parts = _parts(rel)
        if not parts or any(p in ("..", "") for p in parts) or PurePosixPath(rel).is_absolute():
            raise RepoError(f"unsafe path in workspace: {rel!r}")
        dest = os.path.join(root, *parts)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)


# --------------------------------------------------------- pytest batch driver

@dataclass
class Variant:
    """A workspace variant: files written over / deleted from the base workspace."""

    label: str
    write: Dict[str, str] = field(default_factory=dict)
    delete: List[str] = field(default_factory=list)
    select: List[str] = field(default_factory=list)   # node ids / paths to run (empty = whole suite)


@dataclass
class VariantResult:
    label: str
    outcomes: Dict[str, str] = field(default_factory=dict)      # node id -> passed|failed|error|skipped|xfail|xpass
    messages: Dict[str, str] = field(default_factory=dict)      # node id -> short crash message
    coverage: Dict[str, Dict[str, List[int]]] = field(default_factory=dict)  # node id -> {path: lines}
    collect_errors: Dict[str, str] = field(default_factory=dict)
    durations: Dict[str, float] = field(default_factory=dict)   # node id -> setup + call + teardown seconds
    exit_code: Optional[int] = None
    timed_out: bool = False
    crashed: bool = False
    duration_s: float = 0.0

    @property
    def passed(self) -> List[str]:
        return sorted(t for t, o in self.outcomes.items() if o in ("passed", "xfail"))

    @property
    def failed(self) -> List[str]:
        return sorted(t for t, o in self.outcomes.items() if o in ("failed", "error", "xpass"))

    @property
    def ok(self) -> bool:
        """Everything selected ran and nothing failed (pytest exit code 0)."""
        return self.exit_code == 0 and not self.timed_out and not self.crashed


_DRIVER_SOURCE = r'''
import _thread
import importlib
import json
import os
import sys
import threading
import time


def crash_message(report):
    try:
        longrepr = report.longrepr
        crash = getattr(longrepr, "reprcrash", None)
        if crash is not None and getattr(crash, "message", None):
            return str(crash.message)[:600]
        if isinstance(longrepr, tuple) and len(longrepr) == 3:
            return str(longrepr[2])[:600]
        lines = [line for line in str(longrepr).splitlines() if line.strip()]
        for line in reversed(lines):
            if line.startswith("E "):
                return line[1:].strip()[:600]
        return (lines[-1] if lines else "")[:600]
    except Exception as exc:
        return "<no message: %s>" % (exc,)


class Collector:
    def __init__(self, trace_files, trace):
        self.outcomes, self.messages, self.coverage, self.collect_errors = {}, {}, {}, {}
        self.durations = {}
        self.trace_files, self.trace = trace_files, trace
        self._cache, self._current = {}, None

    def _rel(self, filename):
        rel = self._cache.get(filename, 0)
        if rel == 0:
            rel = self.trace_files.get(os.path.normcase(os.path.abspath(filename)))
            self._cache[filename] = rel
        return rel

    def _tracer(self, frame, event, arg):
        rel = self._rel(frame.f_code.co_filename)
        if rel is None or self._current is None:
            return None
        lines = self._current.setdefault(rel, set())
        lines.add(frame.f_lineno)

        def local(frame, event, arg):
            if event == "line":
                lines.add(frame.f_lineno)
            return local
        return local

    def pytest_runtest_logstart(self, nodeid, location):
        if self.trace:
            self._current = {}
            sys.settrace(self._tracer)

    def pytest_runtest_logfinish(self, nodeid, location):
        if self.trace:
            sys.settrace(None)
            self.coverage[nodeid] = {k: sorted(v) for k, v in sorted((self._current or {}).items())}
            self._current = None

    def pytest_runtest_logreport(self, report):
        nid = report.nodeid
        self.durations[nid] = round(self.durations.get(nid, 0.0) + float(getattr(report, "duration", 0.0) or 0.0), 4)
        if report.when == "call":
            outcome = report.outcome
            if hasattr(report, "wasxfail"):
                outcome = "xfail" if report.skipped else "xpass"
            if self.outcomes.get(nid) != "error":
                self.outcomes[nid] = outcome
        elif report.failed:
            self.outcomes[nid] = "error"
        elif report.when == "setup" and report.skipped:
            self.outcomes[nid] = "skipped"
        if report.failed and nid not in self.messages:
            self.messages[nid] = crash_message(report)

    def pytest_collectreport(self, report):
        if report.failed:
            self.collect_errors[report.nodeid or "<session>"] = crash_message(report)


def apply_variant(ws, variant):
    undo, made_dirs = [], []
    for rel, text in sorted(variant.get("write", {}).items()):
        path = os.path.join(ws, *rel.split("/"))
        old = None
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8", newline="") as fh:
                old = fh.read()
        undo.append((path, old))
        parent = os.path.dirname(path)
        if not os.path.isdir(parent):
            os.makedirs(parent)
            made_dirs.append(parent)
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
    for rel in sorted(variant.get("delete", [])):
        path = os.path.join(ws, *rel.split("/"))
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8", newline="") as fh:
                undo.append((path, fh.read()))
            os.remove(path)
    return undo, made_dirs


def undo_variant(undo, made_dirs):
    for path, old in reversed(undo):
        if old is None:
            if os.path.exists(path):
                os.remove(path)
        else:
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(old)
    for d in reversed(made_dirs):
        try:
            os.removedirs(d)
        except OSError:
            pass


def purge_modules(ws_norm):
    for name, module in list(sys.modules.items()):
        if module is None:
            continue
        paths = []
        f = getattr(module, "__file__", None)
        if f:
            paths.append(f)
        try:
            paths.extend(list(getattr(module, "__path__", None) or []))
        except Exception:
            pass
        for p in paths:
            try:
                if os.path.normcase(os.path.abspath(p)).startswith(ws_norm):
                    del sys.modules[name]
                    break
            except Exception:
                pass
    importlib.invalidate_caches()


def main():
    with open(sys.argv[1], "r", encoding="utf-8") as fh:
        cfg = json.load(fh)
    ws = os.path.abspath(cfg["workspace"])
    ws_norm = os.path.normcase(ws) + os.sep
    os.chdir(ws)
    for extra in reversed([ws] + [os.path.join(ws, p) for p in cfg.get("sys_path", [])]):
        if extra not in sys.path:
            sys.path.insert(0, extra)
    import pytest
    trace_files = {os.path.normcase(os.path.join(ws, *rel.split("/"))): rel for rel in cfg.get("trace", [])}
    per_variant = float(cfg.get("variant_timeout", 60))
    base_args = ["-q", "-p", "no:cacheprovider", "--tb=short", "-o", "addopts=", "--rootdir", ws]
    base_args += list(cfg.get("args", []))
    variants = cfg["variants"]
    for index in range(int(cfg.get("start", 0)), len(variants)):
        variant = variants[index]
        undo, made_dirs = apply_variant(ws, variant)
        importlib.invalidate_caches()
        collector = Collector(trace_files, bool(cfg.get("trace")))
        state = {"fired": False}

        def fire():
            state["fired"] = True
            _thread.interrupt_main()

        timer = threading.Timer(per_variant, fire)
        timer.daemon = True
        exit_code, interrupted = None, False
        t0 = time.perf_counter()
        try:
            try:
                timer.start()
                exit_code = int(pytest.main(base_args + list(variant.get("select") or []), plugins=[collector]))
            finally:
                timer.cancel()
                timer.join()
                sys.settrace(None)
        except KeyboardInterrupt:
            interrupted = True
        if state["fired"]:
            interrupted = True
            try:
                for _ in range(200000):
                    pass
            except KeyboardInterrupt:
                pass
        duration = time.perf_counter() - t0
        undo_variant(undo, made_dirs)
        purge_modules(ws_norm)
        record = {"index": index, "label": variant.get("label", str(index)), "outcomes": collector.outcomes,
                  "messages": collector.messages, "coverage": collector.coverage,
                  "collect_errors": collector.collect_errors, "durations": collector.durations,
                  "exit_code": exit_code,
                  "timed_out": interrupted, "duration_s": round(duration, 3)}
        with open(cfg["results"], "a", encoding="utf-8") as out:
            out.write(json.dumps(record, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
'''


def _driver_env(home: str) -> Dict[str, str]:
    env: Dict[str, str] = {}
    passthrough = ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "NUMBER_OF_PROCESSORS",
                   "PROCESSOR_ARCHITECTURE", "OS", "LANG", "LC_ALL", "LC_CTYPE", "PATH")
    for key in passthrough:
        if os.environ.get(key):
            env[key] = os.environ[key]
    tmp = os.path.join(home, "tmp")
    os.makedirs(tmp, exist_ok=True)
    env.update({
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0", "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "PYTEST_ADDOPTS": "", "HOME": home, "USERPROFILE": home, "TMPDIR": tmp, "TEMP": tmp, "TMP": tmp,
        "TZ": "UTC", "NO_COLOR": "1", "FORGEBENCH_SANDBOX": "f3-driver",
    })
    return env


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        proc.kill()
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:  # pragma: no cover
        pass


def run_variants(base_files: Mapping[str, str], variants: Sequence[Variant], *, trace: Sequence[str] = (),
                 sys_path: Sequence[str] = (), args: Sequence[str] = (), variant_timeout_s: float = 60.0,
                 startup_timeout_s: float = 60.0, python: Optional[str] = None) -> List[VariantResult]:
    """Run pytest on ``base_files`` + each variant, all in one reusable subprocess.

    ``trace`` lists workspace paths whose executed lines are recorded per test.
    A variant that exceeds ``variant_timeout_s`` is interrupted (``timed_out``);
    if the driver process dies, the parent restarts it after the failed variant.
    Returns one :class:`VariantResult` per variant, in order.
    """
    results: List[Optional[VariantResult]] = [None] * len(variants)
    if not variants:
        return []
    base = tempfile.mkdtemp(prefix="fb_f3_")
    try:
        ws = os.path.join(base, "ws")
        home = os.path.join(base, "home")
        os.makedirs(ws)
        os.makedirs(home)
        _write_tree(ws, base_files)
        driver = os.path.join(base, "fb_f3_driver.py")
        with open(driver, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(_DRIVER_SOURCE)
        results_path = os.path.join(base, "results.jsonl")
        payload = [{"label": v.label, "write": dict(v.write), "delete": list(v.delete), "select": list(v.select)}
                   for v in variants]
        env = _driver_env(home)
        start = 0
        while start < len(variants):
            cfg = {"workspace": ws, "results": results_path, "variants": payload, "start": start,
                   "trace": sorted(trace), "sys_path": list(sys_path), "args": list(args),
                   "variant_timeout": variant_timeout_s}
            cfg_path = os.path.join(base, f"cfg_{start}.json")
            with open(cfg_path, "w", encoding="utf-8") as fh:
                json.dump(cfg, fh)
            budget = startup_timeout_s + (variant_timeout_s + 5.0) * (len(variants) - start)
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            with open(os.path.join(base, f"driver_{start}.log"), "wb") as log:
                proc = subprocess.Popen([python or sys.executable, driver, cfg_path], cwd=ws, env=env,
                                        stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                        creationflags=flags)
                _wait_driver(proc, results_path, budget, startup_timeout_s, variant_timeout_s)
            done = _read_results(results_path)
            for record in done:
                i = int(record["index"])
                if 0 <= i < len(results) and results[i] is None:
                    results[i] = VariantResult(
                        label=str(record.get("label", i)), outcomes=dict(record.get("outcomes", {})),
                        messages=dict(record.get("messages", {})), coverage=dict(record.get("coverage", {})),
                        collect_errors=dict(record.get("collect_errors", {})),
                        durations=dict(record.get("durations", {})), exit_code=record.get("exit_code"),
                        timed_out=bool(record.get("timed_out")), duration_s=float(record.get("duration_s", 0.0)))
            nxt = next((i for i in range(start, len(variants)) if results[i] is None), None)
            if nxt is None:
                break
            # the driver died (or hung) inside variant `nxt`: record it and resume after it
            results[nxt] = VariantResult(label=variants[nxt].label, crashed=True, timed_out=True)
            start = nxt + 1
        return [r if r is not None else VariantResult(label=v.label, crashed=True)
                for r, v in zip(results, variants)]
    finally:
        rmtree_robust(base)


def _count_lines(path: str) -> int:
    try:
        with open(path, "rb") as fh:
            return sum(1 for _ in fh)
    except OSError:
        return 0


def _wait_driver(proc: subprocess.Popen, results_path: str, budget: float, startup_timeout_s: float,
                 variant_timeout_s: float) -> None:
    """Wait for a driver; kill it once it stops making progress.

    The in-process watchdog cannot interrupt a hang inside C code (``list(itertools.count())`` after an injected
    bug), so the parent also watches the results file: no new variant record within ``variant_timeout_s`` + 10 s
    (plus the start-up allowance before the first record) means the driver is stuck. ``run_variants`` then
    records that variant as timed out and resumes after it, instead of waiting out the whole batch budget.
    """
    t0 = last = time.monotonic()
    seen = _count_lines(results_path)
    first = True
    while True:
        try:
            proc.wait(timeout=1.0)
            return
        except subprocess.TimeoutExpired:
            pass
        now = time.monotonic()
        count = _count_lines(results_path)
        if count != seen:
            seen, last, first = count, now, False
        stall = variant_timeout_s + 10.0 + (startup_timeout_s if first else 0.0)
        if now - last > stall or now - t0 > budget:
            _kill_tree(proc)
            return


def _task_pythonpath(task: Any) -> List[str]:
    cmd = list(task.tests.command)
    for i, item in enumerate(cmd[:-1]):
        if item == "-o" and cmd[i + 1].startswith("pythonpath="):
            return cmd[i + 1].split("=", 1)[1].split()
    return []


def _task_deselect(task: Any) -> List[str]:
    """The ``--deselect <id>`` pairs of a task's test command (quarantined tests of an outside repo)."""
    cmd = [str(c) for c in task.tests.command]
    out: List[str] = []
    for i, item in enumerate(cmd[:-1]):
        if item == "--deselect":
            out += ["--deselect", cmd[i + 1]]
    return out


def verify_tasks(tasks: Sequence[Any], *, variant_timeout_s: float = 60.0) -> List[Dict[str, Any]]:
    """:func:`verify_task` for many tasks; tasks sharing a workspace run in ONE driver process."""
    groups: Dict[Tuple[str, Tuple[str, ...]], List[int]] = {}
    for i, task in enumerate(tasks):
        base = {blob.path: blob.content for blob in task.workspace}
        groups.setdefault((content_digest(base), tuple(_task_pythonpath(task)), tuple(_task_deselect(task))),
                          []).append(i)
    reports: List[Dict[str, Any]] = [{} for _ in tasks]
    for (_digest, pythonpath, deselect), indexes in sorted(groups.items()):
        base = {blob.path: blob.content for blob in tasks[indexes[0]].workspace}
        variants: List[Variant] = []
        for i in indexes:
            hidden = {blob.path: blob.content for blob in tasks[i].tests.files}
            ref = {blob.path: blob.content for blob in tasks[i].reference_solution}
            variants += [Variant(f"original{i}", write=dict(hidden)), Variant(f"reference{i}", write={**hidden, **ref})]
        results = run_variants(base, variants, sys_path=list(pythonpath), args=list(deselect),
                               variant_timeout_s=variant_timeout_s)
        for k, i in enumerate(indexes):
            reports[i] = _judge(tasks[i], results[2 * k], results[2 * k + 1])
    return reports


def verify_task(task: Any, *, variant_timeout_s: float = 60.0) -> Dict[str, Any]:
    """Check a generated repo task for real (one driver subprocess, two variants).

    * ``original``  = workspace + hidden tests: every FAIL_TO_PASS test must fail and
      every PASS_TO_PASS test must pass;
    * ``reference`` = workspace + hidden tests + reference solution: everything passes.

    Returns ``{"ok", "problems", "original", "reference", "messages"}`` (outcome maps by test id).
    Works on any :class:`forgebench.models.Task` whose tests run with pytest.
    """
    return verify_tasks([task], variant_timeout_s=variant_timeout_s)[0]


def _judge(task: Any, original: VariantResult, reference: VariantResult) -> Dict[str, Any]:
    meta = getattr(task, "metadata", {}) or {}
    f2p = list(meta.get("fail_to_pass", []))
    p2p = list(meta.get("pass_to_pass", []))
    problems: List[str] = []
    if not f2p:
        problems.append("no FAIL_TO_PASS tests")
    for tid in f2p:
        if original.outcomes.get(tid) not in ("failed", "error"):
            problems.append(f"F2P {tid} does not fail before the fix ({original.outcomes.get(tid, 'not run')})")
        if reference.outcomes.get(tid) != "passed":
            problems.append(f"F2P {tid} does not pass with the reference ({reference.outcomes.get(tid, 'not run')})")
    for tid in p2p:
        if original.outcomes.get(tid) != "passed":
            problems.append(f"P2P {tid} fails before the fix ({original.outcomes.get(tid, 'not run')})")
        if reference.outcomes.get(tid) != "passed":
            problems.append(f"P2P {tid} fails with the reference ({reference.outcomes.get(tid, 'not run')})")
    for label, res in (("original", original), ("reference", reference)):
        if res.crashed or res.timed_out:
            problems.append(f"{label} run crashed or timed out")
        if res.collect_errors:
            problems.append(f"{label} collection errors: {sorted(res.collect_errors)[:3]}")
    if reference.exit_code not in (0,) and not problems:
        problems.append(f"reference suite exit code {reference.exit_code}: {reference.failed[:5]}")
    return {"ok": not problems, "problems": problems, "original": dict(sorted(original.outcomes.items())),
            "reference": dict(sorted(reference.outcomes.items())),
            "messages": {k: v for k, v in sorted(reference.messages.items())}}


# ------------------------------------------------------- behaviour probe

_PROBE_SOURCE = r'''
"""ForgeBench F3 call probe (pytest plugin, temporary)."""
import functools
import importlib
import inspect
import json
import os
import re

TARGETS = __TARGETS__
OUT_DIR = __OUT__
CALLS = []
_ADDR = re.compile(r" at 0x[0-9A-Fa-f]+")


def _safe(value):
    try:
        text = repr(value)
    except Exception as exc:
        text = "<unrepresentable %s>" % type(exc).__name__
    text = _ADDR.sub("", text)
    return text if len(text) <= 160 else text[:157] + "..."


def _wrap(orig, key, is_method):
    @functools.wraps(orig)
    def wrapper(*args, **kwargs):
        shown = args[1:] if is_method else args
        entry = {"t": key, "args": [_safe(a) for a in shown],
                 "kwargs": {k: _safe(v) for k, v in sorted(kwargs.items())}}
        try:
            result = orig(*args, **kwargs)
        except BaseException as exc:
            entry["raise"] = _ADDR.sub("", (type(exc).__name__ + ": " + str(exc)).splitlines()[0])[:160]
            if len(CALLS) < 400:
                CALLS.append(entry)
            raise
        entry["ret"] = _safe(result)
        if len(CALLS) < 400:
            CALLS.append(entry)
        return result
    return wrapper


def pytest_configure(config):
    for module_name, qual in TARGETS:
        try:
            owner = importlib.import_module(module_name)
            parts = qual.split(".")
            for part in parts[:-1]:
                owner = getattr(owner, part)
            raw = owner.__dict__[parts[-1]]
            if not inspect.isfunction(raw):
                continue
            is_method = inspect.isclass(owner)
            setattr(owner, parts[-1], _wrap(raw, module_name + ":" + qual, is_method))
        except Exception:
            continue


def pytest_sessionfinish(session, exitstatus):
    label = "unknown"
    if os.path.exists("fb_f3_probe_label.txt"):
        with open("fb_f3_probe_label.txt", "r", encoding="utf-8") as fh:
            label = fh.read().strip()
    with open(os.path.join(OUT_DIR, label + ".json"), "w", encoding="utf-8") as fh:
        json.dump(CALLS, fh)
'''


def module_name_for(path: str, pythonpath: Sequence[str] = ()) -> Optional[str]:
    """``pkg/mod.py`` -> ``pkg.mod`` (``src/`` style roots stripped); ``None`` for non-modules."""
    rel = path
    for root in pythonpath:
        if rel.startswith(root.rstrip("/") + "/"):
            rel = rel[len(root.rstrip("/")) + 1:]
    if not rel.endswith(".py"):
        return None
    parts = rel[:-3].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    if not parts or not all(p.isidentifier() for p in parts):
        return None
    return ".".join(parts)


def probe_divergence(base_files: Mapping[str, str], bad_write: Mapping[str, str], good_write: Mapping[str, str],
                     select: Sequence[str], targets: Sequence[Tuple[str, str]], *, sys_path: Sequence[str] = (),
                     variant_timeout_s: float = 60.0) -> Optional[Dict[str, Any]]:
    """Run ``select`` tests on the bad and the good code while recording calls of ``targets``
    (``(module, qualname)``); return the first call made with the same arguments in both runs whose
    outcome differs: ``{"target", "args", "kwargs", "bad", "good"}`` (outcomes are ``("ret"|"raise", repr)``)."""
    if not targets or not select:
        return None
    out_dir = tempfile.mkdtemp(prefix="fb_f3_probe_")
    try:
        probe = _PROBE_SOURCE.replace("__TARGETS__", repr([list(t) for t in targets])).replace("__OUT__", repr(out_dir))
        base = dict(base_files)
        base["fb_f3_probe.py"] = probe
        variants = [Variant("bad", write={**bad_write, "fb_f3_probe_label.txt": "bad"}, select=list(select)),
                    Variant("good", write={**good_write, "fb_f3_probe_label.txt": "good"}, select=list(select))]
        run_variants(base, variants, sys_path=sys_path, args=["-p", "fb_f3_probe"], variant_timeout_s=variant_timeout_s)
        calls = {}
        for label in ("bad", "good"):
            path = os.path.join(out_dir, label + ".json")
            if not os.path.exists(path):
                return None
            with open(path, "r", encoding="utf-8") as fh:
                calls[label] = json.load(fh)
    finally:
        rmtree_robust(out_dir)

    def key(entry: Dict[str, Any]) -> Tuple[str, str]:
        return entry["t"], json.dumps([entry["args"], entry["kwargs"]], sort_keys=True)

    def outcome(entry: Dict[str, Any]) -> Tuple[str, str]:
        return ("raise", entry["raise"]) if "raise" in entry else ("ret", entry.get("ret", ""))

    good_by_key: Dict[Tuple[str, str], List[Tuple[str, str]]] = {}
    for entry in calls["good"]:
        good_by_key.setdefault(key(entry), []).append(outcome(entry))
    order = {f"{m}:{q}": i for i, (m, q) in enumerate(targets)}
    found = []
    for position, entry in enumerate(calls["bad"]):
        goods = good_by_key.get(key(entry))
        if goods and outcome(entry) not in goods:
            found.append((order.get(entry["t"], len(order)), position, entry, goods[0]))
    if not found:
        return None
    _, _, entry, good = min(found, key=lambda item: (item[0], item[1]))
    return {"target": entry["t"], "args": entry["args"], "kwargs": entry["kwargs"], "bad": outcome(entry),
            "good": good}


def describe_divergence(div: Dict[str, Any]) -> str:
    """One sentence: ``Calling `f(1, 2)` returns `3`, but it should return `4`.``"""
    module, _, qual = div["target"].partition(":")
    args = ", ".join(list(div["args"]) + [f"{k}={v}" for k, v in div["kwargs"].items()])
    shown = qual.split(".")
    call = f"{qual}({args})"
    where = f" (module `{module}`)"
    if len(shown) > 1:
        where = f" (a `{shown[-2]}` method in `{module}`)"
    if len(shown) > 1 and shown[-1] == "__init__":
        good_kind = div["good"][0]
        bad_text = f"raises `{div['bad'][1]}`" if div["bad"][0] == "raise" else "succeeds"
        good_text = f"raise `{div['good'][1]}`" if good_kind == "raise" else "succeed"
        return f"Creating `{'.'.join(shown[:-1])}({args})` (module `{module}`) {bad_text}, but it should {good_text}."

    def say(outcome: Tuple[str, str]) -> str:
        kind, text = outcome
        return f"raises `{text}`" if kind == "raise" else f"returns `{text}`"

    bad, good = say(div["bad"]), say(div["good"])
    good = good.replace("returns", "return", 1).replace("raises", "raise", 1)
    return f"Calling `{call}`{where} {bad}, but it should {good}."


def _read_results(path: str) -> List[Dict[str, Any]]:
    if not os.path.exists(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


# --------------------------------------------------------------------- git

@dataclass(frozen=True)
class GitCommit:
    sha: str
    parents: Tuple[str, ...]
    subject: str
    body: str


def git_env(home: Optional[str] = None, date: Optional[str] = None) -> Dict[str, str]:
    """An isolated environment for git: no system/global config, no prompts, fixed dates if given."""
    env = dict(os.environ)
    for key in list(env):
        if key.startswith("GIT_"):
            del env[key]
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    if home:
        cfg = os.path.join(home, "gitconfig-empty")
        if not os.path.exists(cfg):
            with open(cfg, "w", encoding="utf-8") as fh:
                fh.write("")
        env["GIT_CONFIG_GLOBAL"] = cfg
        env["HOME"] = home
    if date:
        env["GIT_AUTHOR_DATE"] = date
        env["GIT_COMMITTER_DATE"] = date
    return env


_GIT_BASE = ["git", "-c", "core.quotepath=off", "-c", "core.autocrlf=false", "-c", "core.safecrlf=false",
             "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", "-c", "core.fsmonitor=false",
             "-c", "user.name=ForgeBench", "-c", "user.email=forgebench@example.invalid",
             "-c", "init.defaultBranch=main", "-c", "advice.detachedHead=false"]


class GitRepo:
    """Minimal read (and, for the bundled demo, write) access to a git repository."""

    def __init__(self, path: os.PathLike, env: Optional[Dict[str, str]] = None) -> None:
        self.path = str(Path(path).resolve())
        self.env = env if env is not None else git_env()

    def run(self, *args: str, input_bytes: Optional[bytes] = None, env: Optional[Dict[str, str]] = None,
            check: bool = True, timeout: float = 120.0) -> bytes:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        proc = subprocess.run(_GIT_BASE + ["-C", self.path] + list(args), input=input_bytes,
                              capture_output=True, env=env or self.env, timeout=timeout, creationflags=flags)
        if check and proc.returncode != 0:
            raise RepoError(f"git {' '.join(args[:3])} failed: {proc.stderr.decode('utf-8', 'replace').strip()[:300]}")
        return proc.stdout

    @staticmethod
    def available() -> bool:
        return shutil.which("git") is not None

    def is_repo(self) -> bool:
        try:
            return self.run("rev-parse", "--is-inside-work-tree", check=True).strip() == b"true"
        except (RepoError, OSError, subprocess.SubprocessError):
            return False

    def head(self) -> Optional[str]:
        try:
            return self.run("rev-parse", "HEAD").decode().strip()
        except RepoError:
            return None

    def log(self, max_count: int = 500, rev: str = "HEAD") -> List[GitCommit]:
        raw = self.run("log", "--no-merges", "--topo-order", f"--max-count={int(max_count)}",
                       "--format=%H%x00%P%x00%s%x00%b%x1e", rev)
        commits = []
        for chunk in raw.decode("utf-8", "replace").split("\x1e"):
            chunk = chunk.strip("\n")
            if not chunk.strip():
                continue
            fields = chunk.split("\x00")
            if len(fields) < 4:
                continue
            sha, parents, subject, body = fields[0].strip(), fields[1].split(), fields[2], fields[3]
            commits.append(GitCommit(sha, tuple(parents), subject.strip(), body.strip()))
        return commits

    def changed_files(self, sha: str) -> List[Tuple[str, str]]:
        """``[(status, path)]`` for a commit vs its first parent (A/M/D/T; renames as D+A)."""
        raw = self.run("diff-tree", "-r", "--no-commit-id", "--name-status", "--no-renames", "--root", "-z", sha)
        items = raw.decode("utf-8", "replace").split("\x00")
        out = []
        i = 0
        while i + 1 < len(items):
            status, path = items[i].strip(), items[i + 1]
            if status:
                out.append((status[0], path))
            i += 2
        return out

    def ls_tree(self, rev: str) -> List[str]:
        raw = self.run("ls-tree", "-r", "--name-only", "-z", rev)
        return sorted(p for p in raw.decode("utf-8", "replace").split("\x00") if p)

    def read_files(self, rev: str, paths: Sequence[str]) -> Dict[str, Optional[str]]:
        """Contents of ``paths`` at ``rev`` (``None`` for missing, binary or undecodable files)."""
        if not paths:
            return {}
        request = "".join(f"{rev}:{p}\n" for p in paths).encode("utf-8")
        raw = self.run("cat-file", "--batch", input_bytes=request)
        out: Dict[str, Optional[str]] = {}
        pos = 0
        for p in paths:
            nl = raw.index(b"\n", pos)
            header = raw[pos:nl].decode("utf-8", "replace")
            pos = nl + 1
            if header.endswith(" missing") or len(header.split()) < 3:
                out[p] = None
                continue
            size = int(header.split()[2])
            blob = raw[pos:pos + size]
            pos += size + 1
            if b"\0" in blob:
                out[p] = None
                continue
            try:
                out[p] = blob.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
            except UnicodeDecodeError:
                out[p] = None
        return out
