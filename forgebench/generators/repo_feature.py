"""Repository-level FEATURE tasks generated from an existing codebase (owner: F3).

This is the organisers' worked example made executable: *"a shopping app must add
discount codes -> generate the requirements, implement the feature, test it"*.

A **feature template** ("feature pack") lives next to the codebase it extends,
in ``generators/seeds/repos/<repo>/features/<name>.py``. Given parameters drawn
from ``random.Random(seed)`` (codes, percentages, thresholds, dates, policy
choices) a pack renders a :class:`FeatureSpec`:

* product-manager style requirements with numbered acceptance criteria;
* the exact public API the hidden tests call (signatures shown in the prompt);
* a reference implementation as a realistic multi-file change (new modules +
  edits of existing ones, applied to the base files with anchored replacements);
* hidden tests named after the criteria (``test_ac1_...``) so every criterion maps
  to at least one test (``metadata.ac_to_tests``).

The task workspace is the base repository *without* the feature, including its
existing test-suite, which becomes PASS_TO_PASS (``metadata.pass_to_pass``,
computed by running the suite once per repository); every hidden test is
FAIL_TO_PASS (each test imports the new API lazily, so on the base workspace it
fails individually instead of breaking collection).

Public API (SPEC section 6)::

    gen = RepoFeatureGenerator()              # bundled ShopCart + LendLib templates
    gen.templates()                           # ['discount_codes', ...]
    gen.make_task("discount_codes", {"stacking": "best"}, seed=3)
    gen.generate(n=10, seed=0)                # deterministic for a seed

Helpers for F5's requirement variator: :meth:`RepoFeatureGenerator.param_space`,
:meth:`RepoFeatureGenerator.vary_params`; every task stores ``metadata.template``
and ``metadata.params`` so a variant can be re-rendered with changed parameters.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import logging
import random
import re
import sys
import textwrap
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from types import ModuleType
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

from ..io import stable_task_id
from ..models import FileBlob, Language, Origin, Task, TaskKind, TestSpec
from .repo_utils import (
    SEEDS_REPOS_DIR,
    RepoSnapshot,
    Variant,
    bundled_repo,
    bundled_repo_paths,
    load_repo,
    run_variants,
    static_test_ids,
)

__all__ = [
    "RepoFeatureGenerator", "FeatureSpec", "Criterion", "TestCase", "FeatureTemplate", "FeatureTemplateError",
    "replace_once", "insert_after", "insert_before", "dec", "q", "pct_of", "money_text", "dt_literal",
    "py", "TEMPLATE_ORDER", "load_templates", "baseline_pass_to_pass",
]

GENERATOR_NAME = "repo_feature"

#: Presentation order: the flagship first, then the two repos interleaved so a
#: small ``n`` already covers several domains. Unknown packs follow, sorted.
TEMPLATE_ORDER = [
    "discount_codes", "fine_caps", "free_shipping", "renewal_limits", "loyalty_points", "hold_priority",
    "bulk_pricing", "low_stock_alerts", "regional_tax",
]


class FeatureTemplateError(RuntimeError):
    """A feature pack is malformed or does not apply to the base files."""


# --------------------------------------------------------------- spec objects

@dataclass
class TestCase:
    """One hidden test: ``name`` is the suffix after ``test_acN_``; ``body`` is dedented source;
    ``args`` lists the pytest fixtures the test takes (e.g. ``"clock, catalog"``)."""

    name: str
    body: str
    args: str = ""


@dataclass
class Criterion:
    """One acceptance criterion and the hidden tests that check it."""

    text: str
    tests: List[TestCase]
    key: str = ""


@dataclass
class FeatureSpec:
    """Everything a template renders for one parameter set."""

    title: str
    summary: str
    criteria: List[Criterion]
    api: str
    reference: Dict[str, str]
    test_header: str
    notes: List[str] = field(default_factory=list)
    test_path: str = ""
    tags: List[str] = field(default_factory=list)
    knobs: Dict[str, Any] = field(default_factory=dict)
    entrypoint: str = ""
    #: existing test ids (``tests/test_x.py::test_y``) whose documented behaviour the feature changes on
    #: purpose; they are dropped from an updated copy of their file (shipped with the hidden tests) and
    #: from PASS_TO_PASS.
    superseded: List[str] = field(default_factory=list)
    #: existing test ids (``tests/test_x.py::test_y``) whose documented behaviour the feature changes on
    #: purpose; they are dropped from an updated copy of their file (shipped with the hidden tests) and
    #: from PASS_TO_PASS.
    superseded: List[str] = field(default_factory=list)


# ------------------------------------------------------------- pack helpers

def replace_once(text: str, old: str, new: str, *, where: str = "") -> str:
    """Replace exactly one occurrence of ``old`` (raises if it occurs 0 or 2+ times)."""
    count = text.count(old)
    if count != 1:
        snippet = old.strip().splitlines()[0][:80] if old.strip() else "<blank>"
        raise FeatureTemplateError(f"{where or 'file'}: anchor {snippet!r} found {count} times (need exactly 1)")
    return text.replace(old, new, 1)


def insert_after(text: str, anchor: str, addition: str, *, where: str = "") -> str:
    return replace_once(text, anchor, anchor + addition, where=where)


def insert_before(text: str, anchor: str, addition: str, *, where: str = "") -> str:
    return replace_once(text, anchor, addition + anchor, where=where)


CENT = Decimal("0.01")


def q(value: Union[int, str, Decimal]) -> Decimal:
    """Oracle helper: Decimal rounded half-up to cents."""
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def pct_of(amount: Union[str, Decimal], percent: Union[int, str, Decimal]) -> Decimal:
    return q(Decimal(str(amount)) * Decimal(str(percent)) / Decimal(100))


def money_text(value: Union[int, str, Decimal]) -> str:
    return f"{q(value):.2f}"


def dec(value: Union[int, str, Decimal]) -> str:
    """Source text of a Decimal literal: ``dec("12.5") -> 'Decimal("12.50")'`` (money)."""
    return f'Decimal("{money_text(value)}")'


def py(value: Any) -> str:
    """Python source literal for simple values."""
    return repr(value)


def dt_literal(moment: datetime) -> str:
    """``utc(2026, 3, 1, 9, 30)`` style source for a UTC datetime."""
    return f"utc({moment.year}, {moment.month}, {moment.day}, {moment.hour}, {moment.minute})"


def _indent_body(body: str) -> str:
    text = textwrap.dedent(body).strip("\n")
    return textwrap.indent(text, "    ")


# ---------------------------------------------------------------- templates

@dataclass
class FeatureTemplate:
    """A loaded feature pack."""

    name: str
    repo: str
    title: str
    domain: str
    module: ModuleType
    path: str

    def sample_params(self, rng: random.Random) -> Dict[str, Any]:
        return dict(self.module.sample_params(rng))

    def normalise(self, params: Mapping[str, Any]) -> Dict[str, Any]:
        fn = getattr(self.module, "normalise_params", None)
        return dict(fn(dict(params))) if callable(fn) else dict(params)

    def param_space(self) -> Dict[str, List[Any]]:
        return copy.deepcopy(dict(getattr(self.module, "PARAM_SPACE", {})))

    def render(self, params: Mapping[str, Any], files: Mapping[str, str]) -> FeatureSpec:
        spec = self.module.render(dict(params), dict(files))
        if not isinstance(spec, FeatureSpec):
            raise FeatureTemplateError(f"{self.name}: render() must return a FeatureSpec")
        return spec


_PACK_CACHE: Dict[str, FeatureTemplate] = {}
#: feature-pack path -> load error, for packs skipped by :func:`load_templates`.
LOAD_ERRORS: Dict[str, str] = {}
_LOG = logging.getLogger(__name__)


def _load_pack(path: Path, repo: str, domain: str) -> FeatureTemplate:
    key = str(path.resolve())
    if key in _PACK_CACHE:
        return _PACK_CACHE[key]
    mod_name = f"forgebench_feature_pack_{repo}_{path.stem}"
    spec = importlib.util.spec_from_file_location(mod_name, str(path))
    if spec is None or spec.loader is None:
        raise FeatureTemplateError(f"cannot load feature pack {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:  # noqa: BLE001
        sys.modules.pop(mod_name, None)
        raise FeatureTemplateError(f"feature pack {path.name} failed to import: {type(exc).__name__}: {exc}") from exc
    for attr in ("NAME", "TITLE", "sample_params", "render"):
        if not hasattr(module, attr):
            raise FeatureTemplateError(f"feature pack {path.name} lacks {attr}")
    template = FeatureTemplate(name=str(module.NAME), repo=str(getattr(module, "REPO", repo)),
                               title=str(module.TITLE), domain=str(getattr(module, "DOMAIN", domain)),
                               module=module, path=str(path))
    _PACK_CACHE[key] = template
    return template


def load_templates(repo_dirs: Optional[Sequence[Path]] = None) -> Dict[str, Tuple[FeatureTemplate, Path]]:
    """name -> (template, repo dir) for every feature pack under the given repo dirs."""
    found: Dict[str, Tuple[FeatureTemplate, Path]] = {}
    for repo_dir in (repo_dirs if repo_dirs is not None else bundled_repo_paths()):
        repo_dir = Path(repo_dir)
        features = repo_dir / "features"
        if not features.is_dir():
            continue
        manifest = {}
        try:
            manifest = json.loads((repo_dir / "forgebench_repo.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        repo_name = str(manifest.get("name", repo_dir.name))
        domain = str(manifest.get("domain", "software"))
        for path in sorted(features.glob("*.py")):
            if path.name.startswith("_"):
                continue
            try:
                template = _load_pack(path, repo_name, domain)
            except FeatureTemplateError as exc:
                # one broken pack must never break the generator: record it and carry on
                LOAD_ERRORS[str(path)] = str(exc)
                _LOG.warning("skipping feature pack %s: %s", path.name, exc)
                continue
            if template.name in found:
                raise FeatureTemplateError(f"duplicate feature template name {template.name!r}")
            found[template.name] = (template, repo_dir)
    return found


# ------------------------------------------------------------- P2P baseline

_BASELINE_CACHE: Dict[str, List[str]] = {}


def baseline_pass_to_pass(snapshot: RepoSnapshot, *, run: bool = True) -> Tuple[List[str], str]:
    """Test ids of the existing suite that pass on the base repo, and how they were obtained.

    Runs the suite once per repository content (cached); falls back to static
    AST enumeration if running is disabled or fails.
    """
    digest = snapshot.digest
    if run:
        if digest not in _BASELINE_CACHE:
            try:
                result = run_variants(snapshot.files, [Variant("baseline")], sys_path=snapshot.pythonpath)[0]
                _BASELINE_CACHE[digest] = result.passed if result.outcomes else []
            except Exception:  # noqa: BLE001 - fall back to static enumeration
                _BASELINE_CACHE[digest] = []
        if _BASELINE_CACHE[digest]:
            return list(_BASELINE_CACHE[digest]), "executed"
    return static_test_ids(snapshot.files), "static"


# ------------------------------------------------------------------ generator

def _derive_seed(seed: int, *parts: Any) -> int:
    text = json.dumps([seed, *parts], sort_keys=True, default=str)
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:12], 16)


def _canonical(params: Mapping[str, Any]) -> str:
    return json.dumps(params, sort_keys=True, default=str)


class RepoFeatureGenerator:
    """Feature tasks ("add discount codes to the shop") from bundled or user-supplied codebases.

    Parameters
    ----------
    repos: names of bundled repos (``"shopcart"``) and/or paths of repo dirs that
        contain a ``features/`` folder with feature packs. ``None`` = all bundled repos.
    templates: restrict to these template names (``None`` = all found).
    compute_p2p: run each base suite once to record PASS_TO_PASS ids (default True).
    """

    name = GENERATOR_NAME

    def __init__(self, repos: Optional[Sequence[Union[str, Path]]] = None,
                 templates: Optional[Sequence[str]] = None, *, compute_p2p: bool = True) -> None:
        dirs: List[Path] = []
        if repos is None:
            dirs = bundled_repo_paths()
        else:
            for item in repos:
                candidate = Path(item)
                if not candidate.is_dir():
                    candidate = SEEDS_REPOS_DIR / str(item)
                if not candidate.is_dir():
                    raise FeatureTemplateError(f"unknown repo {item!r}")
                dirs.append(candidate)
        found = load_templates(dirs)
        if templates is not None:
            missing = [t for t in templates if t not in found]
            if missing:
                raise FeatureTemplateError(f"unknown template(s) {missing}; known: {sorted(found)}")
            found = {t: found[t] for t in templates}
        order = [t for t in TEMPLATE_ORDER if t in found] + sorted(t for t in found if t not in TEMPLATE_ORDER)
        self._templates: Dict[str, Tuple[FeatureTemplate, Path]] = {t: found[t] for t in order}
        self.compute_p2p = compute_p2p
        self._snapshots: Dict[str, RepoSnapshot] = {}

    # ----------------------------------------------------------- introspection
    def templates(self) -> List[str]:
        return list(self._templates)

    def template(self, name: str) -> FeatureTemplate:
        try:
            return self._templates[name][0]
        except KeyError:
            raise FeatureTemplateError(f"unknown template {name!r}; known: {self.templates()}") from None

    def param_space(self, template: str) -> Dict[str, List[Any]]:
        """Semantic knobs of a template: param name -> allowed values (for variators)."""
        return self.template(template).param_space()

    def sample_params(self, template: str, seed: int = 0) -> Dict[str, Any]:
        tpl = self.template(template)
        return tpl.normalise(tpl.sample_params(random.Random(seed)))

    def vary_params(self, template: str, params: Mapping[str, Any], seed: int = 0) -> Optional[Dict[str, Any]]:
        """A semantically different, valid parameter set (one knob changed), or None."""
        tpl = self.template(template)
        space = tpl.param_space()
        rng = random.Random(seed)
        knobs = sorted(space)
        rng.shuffle(knobs)
        for knob in knobs:
            options = [v for v in space[knob] if _canonical({"v": v}) != _canonical({"v": params.get(knob)})]
            if not options:
                continue
            changed = dict(params)
            changed[knob] = rng.choice(options)
            try:
                normalised = tpl.normalise(changed)
            except Exception:  # noqa: BLE001 - try another knob
                continue
            if _canonical(normalised) != _canonical(tpl.normalise(dict(params))):
                return normalised
        return None

    def snapshot(self, template: str) -> RepoSnapshot:
        tpl, repo_dir = self._templates[template]
        key = str(repo_dir)
        if key not in self._snapshots:
            if (repo_dir.parent.resolve() == SEEDS_REPOS_DIR.resolve()):
                self._snapshots[key] = bundled_repo(repo_dir.name)
            else:
                self._snapshots[key] = load_repo(repo_dir)
        return self._snapshots[key]

    # ------------------------------------------------------------------ tasks
    def make_task(self, template: str, params: Optional[Mapping[str, Any]] = None, seed: int = 0) -> Task:
        """Render one task. Missing params are drawn from ``random.Random(seed)``."""
        tpl = self.template(template)
        full = tpl.sample_params(random.Random(seed))
        full.update(dict(params or {}))
        full = tpl.normalise(full)
        snap = self.snapshot(template)
        spec = tpl.render(full, snap.files)
        return self._build_task(tpl, full, seed, spec, snap)

    def generate(self, n: int, seed: int = 0) -> List[Task]:
        """``n`` tasks, round-robin over templates; ``generate(n)`` is a prefix of ``generate(n + k)``."""
        names = self.templates()
        if n <= 0 or not names:
            return []
        tasks: List[Task] = []
        seen: set = set()
        for i in range(n):
            name = names[i % len(names)]
            round_index = i // len(names)
            task_seed = _derive_seed(seed, name, round_index)
            tpl = self.template(name)
            params = None
            canonical = getattr(tpl.module, "CANONICAL_PARAMS", None)
            if round_index == 0 and canonical:
                # round 0 of a pack with a showcase configuration (e.g. the flagship SPRING20 code)
                candidate = tpl.normalise(dict(canonical))
                if (name, _canonical(candidate)) not in seen:
                    params = candidate
                    seen.add((name, _canonical(candidate)))
            for attempt in range(8 if params is None else 0):
                rng = random.Random(_derive_seed(task_seed, attempt))
                candidate = tpl.normalise(tpl.sample_params(rng))
                key = (name, _canonical(candidate))
                if key not in seen:
                    params = candidate
                    seen.add(key)
                    break
            if params is None:
                continue
            tasks.append(self.make_task(name, params, seed=task_seed))
        return tasks

    # ---------------------------------------------------------------- building
    def _build_task(self, tpl: FeatureTemplate, params: Dict[str, Any], seed: int, spec: FeatureSpec,
                    snap: RepoSnapshot) -> Task:
        if not spec.criteria:
            raise FeatureTemplateError(f"{tpl.name}: no acceptance criteria rendered")
        test_path = spec.test_path or f"tests/test_feature_{tpl.name}.py"
        if test_path in snap.files:
            raise FeatureTemplateError(f"{tpl.name}: hidden test path {test_path} already exists in the repo")
        requirements: List[str] = []
        ac_to_tests: Dict[str, List[str]] = {}
        functions: List[str] = []
        used_names: set = set()
        for index, criterion in enumerate(spec.criteria, start=1):
            ac = f"AC{index}"
            requirements.append(f"{ac}: {criterion.text}")
            if not criterion.tests:
                raise FeatureTemplateError(f"{tpl.name}: {ac} has no test")
            ids = []
            for case in criterion.tests:
                slug = re.sub(r"[^0-9a-zA-Z_]+", "_", case.name).strip("_").lower()
                fn = f"test_ac{index}_{slug}"
                if fn in used_names:
                    raise FeatureTemplateError(f"{tpl.name}: duplicate test name {fn}")
                used_names.add(fn)
                functions.append(f"def {fn}({case.args}):\n{_indent_body(case.body)}\n")
                ids.append(f"{test_path}::{fn}")
            ac_to_tests[ac] = ids
        module = textwrap.dedent(spec.test_header).strip("\n") + "\n\n\n" + "\n\n".join(functions)
        updated_tests: Dict[str, str] = {}
        by_file: Dict[str, List[str]] = {}
        for tid in spec.superseded:
            path, _, name = tid.partition("::")
            if path not in snap.files or not name:
                raise FeatureTemplateError(f"{tpl.name}: superseded test {tid} is not in the repo")
            by_file.setdefault(path, []).append(name)
        for path, names in sorted(by_file.items()):
            updated_tests[path] = _drop_tests(snap.files[path], names)
        reference = {path: text for path, text in sorted(spec.reference.items())}
        for path, text in reference.items():
            if snap.files.get(path) == text:
                raise FeatureTemplateError(f"{tpl.name}: reference file {path} is unchanged")
        fail_to_pass = [tid for ids in ac_to_tests.values() for tid in ids]
        pass_to_pass, p2p_method = baseline_pass_to_pass(snap, run=self.compute_p2p)
        pass_to_pass = [tid for tid in pass_to_pass if tid not in set(spec.superseded)]
        pass_to_pass = [tid for tid in pass_to_pass if tid not in set(spec.superseded)]
        new_files = sorted(p for p in reference if p not in snap.files)
        changed_files = sorted(p for p in reference if p in snap.files)
        prompt = _render_prompt(tpl, spec, snap, requirements)
        tags = [f"repo:{snap.name}", tpl.domain, "kind:feature", f"template:{tpl.name}", "repo-level"]
        if len(reference) > 1:
            tags.append("multi-file")
        tags += [t for t in spec.tags if t not in tags]
        task = Task(
            task_id="",
            kind=TaskKind.FEATURE,
            language=Language.PYTHON,
            origin=Origin.SYNTHETIC,
            title=f"[{snap.name}] {spec.title}",
            prompt=prompt,
            workspace=[FileBlob(path, text) for path, text in sorted(snap.files.items())],
            reference_solution=[FileBlob(path, text) for path, text in reference.items()],
            tests=TestSpec(framework="pytest",
                           files=[FileBlob(test_path, module)] + [FileBlob(path, text) for path, text
                                                                  in sorted(updated_tests.items())],
                           command=list(snap.test_command), timeout_s=120),
            tags=tags,
            source={
                "generator": GENERATOR_NAME,
                "seed": int(seed),
                "repo": snap.name,
                "path": test_path,
                "commit": None,
                "license": snap.license or "unknown",
                "template": tpl.name,
                "bundled": snap.bundled,
                "repo_digest": snap.digest[:16],
            },
            metadata={
                "requirements": requirements,
                "ac_to_tests": ac_to_tests,
                "fail_to_pass": fail_to_pass,
                "pass_to_pass": pass_to_pass,
                "pass_to_pass_method": p2p_method,
                "template": tpl.name,
                "params": json.loads(_canonical(params)),
                "domain": tpl.domain,
                "files_touched": sorted(reference),
                "files_added": new_files,
                "files_changed": changed_files,
                "entrypoint": spec.entrypoint,
                "difficulty_knobs": dict(spec.knobs, criteria=len(spec.criteria), files_touched=len(reference)),
                "api": spec.api.strip("\n"),
                "superseded_tests": sorted(spec.superseded),
            },
        )
        task.task_id = stable_task_id(task)
        return task


def _drop_tests(source: str, names: Sequence[str]) -> str:
    """``source`` without the module-level test functions ``names`` (decorators included)."""
    import ast as _ast
    tree = _ast.parse(source)
    lines = source.splitlines(keepends=True)
    cut: List[Tuple[int, int]] = []
    for node in tree.body:
        if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)) and node.name in names:
            start = min([node.lineno] + [d.lineno for d in node.decorator_list]) - 1
            cut.append((start, node.end_lineno))
    if len(cut) != len(set(names)):
        raise FeatureTemplateError(f"superseded tests not found: {sorted(names)}")
    for start, end in sorted(cut, reverse=True):
        while end < len(lines) and not lines[end].strip():
            end += 1
        del lines[start:end]
    return "".join(lines)


def _drop_tests(source: str, names: Sequence[str]) -> str:
    """``source`` without the module-level test functions ``names`` (decorators included)."""
    import ast as _ast
    tree = _ast.parse(source)
    lines = source.splitlines(keepends=True)
    cut: List[Tuple[int, int]] = []
    for node in tree.body:
        if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)) and node.name in names:
            start = min([node.lineno] + [d.lineno for d in node.decorator_list]) - 1
            cut.append((start, node.end_lineno))
    if len(cut) != len(set(names)):
        raise FeatureTemplateError(f"superseded tests not found: {sorted(names)}")
    for start, end in sorted(cut, reverse=True):
        while end < len(lines) and not lines[end].strip():
            end += 1
        del lines[start:end]
    return "".join(lines)


def _render_prompt(tpl: FeatureTemplate, spec: FeatureSpec, snap: RepoSnapshot, requirements: List[str]) -> str:
    lines = [f"# Feature request: {spec.title}", ""]
    if snap.description:
        lines += [f"**Codebase:** `{snap.name}` - {snap.description}", ""]
    lines += ["## Background", textwrap.dedent(spec.summary).strip(), "", "## Acceptance criteria"]
    lines += [f"- **{req.split(':', 1)[0]}**:{req.split(':', 1)[1]}" for req in requirements]
    lines += ["", "## Public API", "The acceptance tests import and call exactly these names:", "", "```python",
              textwrap.dedent(spec.api).strip("\n"), "```", "", "## Notes"]
    notes = list(spec.notes) + [
        "Keep every existing test passing; existing public signatures may only gain optional parameters.",
        "Hidden acceptance tests are named after the criteria (`test_ac1_...`).",
    ]
    lines += [f"- {note}" for note in notes]
    return "\n".join(lines).strip() + "\n"
