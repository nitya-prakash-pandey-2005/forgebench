"""Pipeline configuration for ForgeBench.

Owned by F7 (core). A :class:`PipelineConfig` is built from defaults, an optional
*run profile* (``configs/<name>.json``), an optional config file (JSON or TOML) and
CLI flags - later sources override earlier ones::

    cfg = PipelineConfig.load(profile="demo", overrides={"seed": 7})
    cfg = PipelineConfig.load("my.json", overrides={"n_tasks": 10})

File format (JSON shown; TOML uses the same keys, optionally inside a ``[pipeline]``
table). Keys that start with ``_`` are comments and are ignored::

    {
      "description": "what this profile is for",
      "n_tasks": 50, "seed": 7,
      "generators": ["repo_feature", "synthetic", "spec", "repo_bug", "git_miner"],
      "runner": "subprocess",                  # subprocess | docker | auto
      "max_mutants": 20, "reruns": 3,
      "amplify": true, "amplify_target": 0.8,  # harden tests of tasks below this mutation score
      "variants_per_task": 3, "variation_tiers": ["surface", "structural", "semantic"],
      "solvers": ["null", "reference", "heuristic"], "samples": 1,
      "workers": 8
    }

JSON profiles keep the loader Python-3.10 compatible (``tomllib`` is 3.11+).
"""
from __future__ import annotations

import dataclasses
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from .models import Language, TaskKind

RUNNER_CHOICES = ("subprocess", "docker", "auto")
TIER_CHOICES = ("surface", "structural", "semantic")
DEFAULT_RUNS_DIR = os.path.join("out", "runs")
PROFILE_ENV = "FORGEBENCH_CONFIGS"
PACKAGE_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_ROOT.parent

# Friendly aliases accepted in config files, profiles and override dicts.
_ALIASES = {
    "n": "n_tasks",
    "num_tasks": "n_tasks",
    "variants": "variants_per_task",
    "k": "variants_per_task",
    "out": "out_dir",
    "output": "out_dir",
    "parallel": "workers",
    "jobs": "workers",
    "git_repo": "git_repos",
    "repo": "repo_paths",
    "repos": "repo_paths",
    "mutants": "max_mutants",
    "templates": "feature_templates",
    "tiers": "variation_tiers",
}

# Solver spec prefixes that call a language model (rate-limited by ``llm_max_tasks``).
LLM_SOLVER_PREFIXES = ("ollama", "openai", "litellm")


def _default_workers() -> int:
    return max(1, min(8, (os.cpu_count() or 2)))


def default_run_dir(base: str = DEFAULT_RUNS_DIR) -> str:
    """``out/runs/<UTC timestamp>`` (second resolution)."""
    return os.path.join(base, time.strftime("%Y%m%d-%H%M%S", time.gmtime()))


def is_llm_solver(spec: str) -> bool:
    return str(spec).split(":", 1)[0].strip().lower() in LLM_SOLVER_PREFIXES


class ConfigError(ValueError):
    """Raised for invalid configuration values or files."""


def _as_list(value: Any) -> List[str]:
    """Accept a list or a comma-separated string; drop blanks."""
    if value is None:
        return []
    if isinstance(value, str):
        items = value.split(",")
    elif isinstance(value, (list, tuple, set)):
        items = []
        for v in value:
            items.extend(str(v).split(","))
    else:
        raise ConfigError(f"expected a list or comma-separated string, got {type(value).__name__}")
    return [s.strip() for s in items if str(s).strip()]


@dataclass
class PipelineConfig:
    """All knobs for one pipeline run."""

    # --- generation
    n_tasks: int = 20                                   # base tasks to generate (before validation)
    seed: int = 0
    generators: List[str] = field(default_factory=lambda: ["synthetic", "spec"])
    kinds: List[str] = field(default_factory=list)      # TaskKind values to keep; empty = all
    languages: List[str] = field(default_factory=list)  # Language values to keep; empty = all
    git_repos: List[str] = field(default_factory=list)  # local git repos for git_miner (empty = bundled history)
    repo_paths: List[str] = field(default_factory=list)  # local Python codebases for repo_bug / repo_feature
    feature_templates: List[str] = field(default_factory=list)  # repo_feature templates; empty = all
    n_bugs: int = 1                                     # bugs per synthetic task (difficulty knob)
    oversample: float = 1.0                             # ask generators for n_tasks * oversample

    # --- sandbox / validation (proof gate)
    runner: str = "subprocess"                          # subprocess | docker | auto
    max_mutants: int = 20                               # 0 disables mutation testing
    reruns: int = 3                                     # reference reruns for the flakiness check
    min_mutation_score: float = 0.0                     # tasks below this are rejected (0 = off)
    timeout_s: Optional[int] = None                     # override per-task test timeout

    # --- mutation-guided test amplification
    amplify: bool = True                                # harden weak hidden tests, then re-validate
    amplify_target: float = 0.8                         # amplify valid tasks whose mutation score is below this
    amplify_max_new_tests: int = 12
    amplify_time_budget_s: float = 60.0
    amplify_max_tasks: int = 0                          # 0 = every weak task

    # --- variation
    variants_per_task: int = 2                          # 0 disables variation
    variators: List[str] = field(default_factory=list)  # empty = engine defaults
    variation_tiers: List[str] = field(default_factory=lambda: list(TIER_CHOICES))
    validate_variants: bool = True
    variant_max_mutants: Optional[int] = None           # mutation budget when re-validating variants (None = max_mutants)

    # --- calibration
    solvers: List[str] = field(default_factory=lambda: ["null", "reference", "heuristic"])
    samples: int = 1                                    # attempts per solver per task (pass@k)
    llm_max_tasks: int = 3                              # LLM solvers only run on the first N tasks
    calibrate: bool = True
    contamination: bool = True                          # MinHash check vs public benchmark signatures
    contamination_threshold: float = 0.8                # score >= threshold => contaminated
    drop_contaminated: bool = True                      # keep contaminated tasks out of the export

    # --- analysis post-passes (each optional; a missing module never breaks a run)
    irt: bool = True                                    # Rasch difficulty / solver ability
    memorization: bool = True                           # parent-vs-variant consistency probe
    report_card: bool = True                            # per-solver report card
    diversity: bool = True                              # MinHash / AST distance / near-dup rate
    evidence: bool = True                               # write EVIDENCE.md into the run folder

    # --- execution
    out_dir: str = ""                                   # empty => out/runs/<timestamp>
    workers: int = field(default_factory=_default_workers)
    allow_fallbacks: bool = True                        # use built-in stubs if a module is missing
    log_level: str = "INFO"
    profile: str = ""                                   # name of the run profile this config came from
    description: str = ""                               # free text (shown by the CLI)

    # ------------------------------------------------------------- helpers

    @classmethod
    def field_names(cls) -> List[str]:
        return [f.name for f in dataclasses.fields(cls)]

    def to_dict(self) -> Dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], strict: bool = True) -> "PipelineConfig":
        cfg = cls()
        cfg.update(data, strict=strict)
        return cfg

    def copy(self, **overrides: Any) -> "PipelineConfig":
        cfg = PipelineConfig.from_dict(self.to_dict())
        if overrides:
            cfg.update(overrides)
        return cfg

    def update(self, data: Mapping[str, Any], strict: bool = True) -> "PipelineConfig":
        """Apply overrides in place. ``None`` values are ignored (unset CLI flags)."""
        names = set(self.field_names())
        unknown = []
        for raw_key, value in dict(data).items():
            if str(raw_key).startswith("_"):
                continue  # comment keys in JSON profiles
            key = _ALIASES.get(raw_key, raw_key).replace("-", "_")
            key = _ALIASES.get(key, key)
            if key not in names:
                unknown.append(raw_key)
                continue
            if value is None:
                continue
            setattr(self, key, self._coerce(key, value))
        if unknown and strict:
            raise ConfigError(f"unknown config key(s): {', '.join(sorted(map(str, unknown)))}")
        return self

    def _coerce(self, key: str, value: Any) -> Any:
        kind = _FIELD_KINDS.get(key, "str")
        try:
            if kind == "list":
                return _as_list(value)
            if key == "timeout_s":
                return None if value in ("", 0, "0") else int(value)
            if kind == "bool":
                if isinstance(value, str):
                    return value.strip().lower() in ("1", "true", "yes", "on")
                return bool(value)
            if kind == "int":
                if isinstance(value, bool):
                    raise TypeError("bool is not an int")
                return int(value)
            if kind == "float":
                return float(value)
            return str(value)
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"bad value for {key!r}: {value!r} ({exc})") from exc

    def validate(self) -> "PipelineConfig":
        """Check ranges / enums; normalises case. Raises :class:`ConfigError`."""
        errs = []
        if self.n_tasks < 0:
            errs.append("n_tasks must be >= 0")
        if self.oversample < 1.0:
            errs.append("oversample must be >= 1.0")
        self.runner = self.runner.strip().lower()
        if self.runner not in RUNNER_CHOICES:
            errs.append(f"runner must be one of {RUNNER_CHOICES}, got {self.runner!r}")
        if self.variants_per_task < 0:
            errs.append("variants_per_task must be >= 0")
        if self.max_mutants < 0:
            errs.append("max_mutants must be >= 0")
        if self.reruns < 1:
            errs.append("reruns must be >= 1")
        if self.samples < 1:
            errs.append("samples must be >= 1")
        if self.llm_max_tasks < 0:
            errs.append("llm_max_tasks must be >= 0")
        if self.amplify_max_new_tests < 0 or self.amplify_max_tasks < 0:
            errs.append("amplify_max_new_tests / amplify_max_tasks must be >= 0")
        if self.amplify_time_budget_s <= 0:
            errs.append("amplify_time_budget_s must be > 0")
        if self.workers < 1:
            errs.append("workers must be >= 1")
        for name in ("min_mutation_score", "contamination_threshold", "amplify_target"):
            v = getattr(self, name)
            if not 0.0 <= v <= 1.0:
                errs.append(f"{name} must be in [0, 1], got {v}")
        kinds_ok = {k.value for k in TaskKind}
        self.kinds = [k.lower() for k in self.kinds]
        bad = [k for k in self.kinds if k not in kinds_ok]
        if bad:
            errs.append(f"unknown kind(s) {bad}; choose from {sorted(kinds_ok)}")
        langs_ok = {lang.value for lang in Language}
        self.languages = [x.lower() for x in self.languages]
        bad = [x for x in self.languages if x not in langs_ok]
        if bad:
            errs.append(f"unknown language(s) {bad}; choose from {sorted(langs_ok)}")
        self.variation_tiers = [t.lower() for t in self.variation_tiers]
        bad = [t for t in self.variation_tiers if t not in TIER_CHOICES]
        if bad:
            errs.append(f"unknown variation tier(s) {bad}; choose from {list(TIER_CHOICES)}")
        if not self.generators:
            errs.append("at least one generator is required")
        if errs:
            raise ConfigError("; ".join(errs))
        return self

    def resolved_out_dir(self) -> str:
        if not self.out_dir:
            self.out_dir = default_run_dir()
        return self.out_dir

    def llm_solvers(self) -> List[str]:
        return [s for s in self.solvers if is_llm_solver(s)]

    # ------------------------------------------------------------- loading

    @classmethod
    def load(
        cls,
        path: Optional[str] = None,
        overrides: Optional[Mapping[str, Any]] = None,
        profile: Optional[str] = None,
    ) -> "PipelineConfig":
        """Defaults <- profile (optional) <- file (optional) <- overrides (optional), then validate."""
        cfg = cls()
        if profile:
            data = load_profile(profile)
            cfg.update(data)
            cfg.profile = Path(profile).stem if profile.endswith(".json") else profile
        if path:
            cfg.update(load_config_file(path))
        if overrides:
            cfg.update(overrides)
        return cfg.validate()


# Kind of each field ("int" / "float" / "bool" / "str" / "list"), used to coerce
# strings from CLI flags and files. Annotations are strings (PEP 563).
def _field_kind(type_str: str) -> str:
    t = str(type_str).replace("typing.", "")
    if t.startswith("List[") or t.startswith("list["):
        return "list"
    if t.startswith("Optional["):
        t = t[len("Optional["):-1]
    return {"bool": "bool", "int": "int", "float": "float", "str": "str"}.get(t, "str")


_FIELD_KINDS: Dict[str, str] = {f.name: _field_kind(f.type) for f in dataclasses.fields(PipelineConfig)}


def load_config_file(path: str) -> Dict[str, Any]:
    """Read a ``.toml`` or ``.json`` config file into a flat dict."""
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"config file not found: {path}")
    suffix = p.suffix.lower()
    try:
        if suffix == ".toml":
            try:
                import tomllib  # type: ignore[import-not-found]  # Python 3.11+
            except ModuleNotFoundError:  # pragma: no cover - Python 3.10
                try:
                    import tomli as tomllib  # type: ignore[import-not-found,no-redef]
                except ModuleNotFoundError as exc:
                    raise ConfigError("TOML configs need Python 3.11+ (or `pip install tomli`); use JSON instead") from exc
            with open(p, "rb") as fh:
                data = tomllib.load(fh)
        elif suffix == ".json":
            with open(p, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        else:
            raise ConfigError(f"unsupported config format {suffix!r} (use .toml or .json)")
    except ConfigError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ConfigError(f"could not parse {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: top level must be a table/object")
    for table in ("pipeline", "forgebench"):
        if isinstance(data.get(table), dict):
            merged = {k: v for k, v in data.items() if k != table and not isinstance(v, dict)}
            merged.update(data[table])
            return merged
    return data


# ------------------------------------------------------------------ run profiles


def profile_dirs() -> List[Path]:
    """Where run profiles are looked up, in priority order."""
    dirs: List[Path] = []
    env = os.environ.get(PROFILE_ENV)
    if env:
        dirs.extend(Path(p) for p in env.split(os.pathsep) if p)
    dirs.append(PROJECT_ROOT / "configs")
    dirs.append(Path.cwd() / "configs")
    out: List[Path] = []
    for d in dirs:
        try:
            r = d.resolve()
        except OSError:
            continue
        if r not in out:
            out.append(r)
    return out


def find_profile(name: str) -> Path:
    """Path of profile ``name`` (``demo``, ``full``, ``llm`` ...) or of an explicit ``.json`` path."""
    cand = Path(name)
    if cand.suffix.lower() == ".json" and cand.is_file():
        return cand
    for d in profile_dirs():
        p = d / f"{name}.json"
        if p.is_file():
            return p
    known = sorted(list_profiles())
    raise ConfigError(f"unknown profile {name!r}; available: {', '.join(known) or 'none (no configs/ folder found)'}")


def load_profile(name: str) -> Dict[str, Any]:
    return load_config_file(str(find_profile(name)))


def list_profiles() -> Dict[str, str]:
    """``{name: description}`` for every profile found in :func:`profile_dirs`."""
    out: Dict[str, str] = {}
    for d in profile_dirs():
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.json")):
            if p.stem in out:
                continue
            try:
                data = load_config_file(str(p))
                out[p.stem] = str(data.get("description", ""))
            except ConfigError:
                out[p.stem] = "(unreadable)"
    return out
