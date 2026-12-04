"""Name -> component registry with lazy imports and graceful fallbacks.

Owned by F7 (core). Every pipeline component is looked up by name and imported
lazily from the paths fixed in SPEC.md section 6, so a missing or half-written
sibling module never breaks ``import forgebench``.

Three outcomes are recorded per component *role* in :attr:`Registry.components`
(and copied into ``run_manifest.json``):

* ``real``        - the sibling module was imported and constructed;
* ``fallback``    - the real module is missing / broken and ``allow_fallbacks`` is
                    on, so a *minimal built-in stand-in* from the "FALLBACKS"
                    section at the bottom of this file was used;
* ``unavailable`` - an optional component (amplifier, IRT, memorisation probe,
                    report card, ...) could not be loaded and its stage was skipped.

Fallbacks exist only so ``python -m forgebench run`` works end-to-end while the
team builds the real modules; the manifest says exactly which ones were used.
"""
from __future__ import annotations

import ast
import importlib
import inspect
import logging
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from .models import (
    CalibrationResult,
    Difficulty,
    FileBlob,
    Language,
    Origin,
    RunResult,
    SolverAttempt,
    Task,
    TaskKind,
    TestSpec,
    ValidationReport,
)

log = logging.getLogger("forgebench.registry")

# ----------------------------------------------------------- import paths
# Mirrors SPEC.md section 6 "Interfaces".

GENERATOR_PATHS: Dict[str, str] = {
    "synthetic": "forgebench.generators.synthetic:SyntheticBugGenerator",
    "spec": "forgebench.generators.spec:SpecFeatureGenerator",
    "repo_feature": "forgebench.generators.repo_feature:RepoFeatureGenerator",
    "repo_bug": "forgebench.generators.repo_bug:RepoBugGenerator",
    "git_miner": "forgebench.generators.git_miner:GitMinerGenerator",
}
GENERATOR_ALIASES: Dict[str, str] = {
    "bug": "synthetic", "bugs": "synthetic", "synthetic_bug": "synthetic", "bug_fix": "synthetic",
    "functions": "synthetic",
    "feature": "spec", "spec_feature": "spec",
    "repo-feature": "repo_feature", "repofeature": "repo_feature", "feature_repo": "repo_feature",
    "codebase_feature": "repo_feature", "shopcart": "repo_feature",
    "repo-bug": "repo_bug", "repobug": "repo_bug", "codebase": "repo_bug", "codebase_bug": "repo_bug",
    "git": "git_miner", "gitminer": "git_miner", "mined": "git_miner", "git-miner": "git_miner",
}
RUNNER_PATHS: Dict[str, str] = {
    "subprocess": "forgebench.sandbox.runner:SubprocessRunner",
    "docker": "forgebench.sandbox.docker_runner:DockerRunner",
}
MAKE_SOLVER_PATH = "forgebench.calibrate.solvers:make_solver"
SOLVER_PATHS: Dict[str, str] = {
    "null": "forgebench.calibrate.solvers:NullSolver",
    "reference": "forgebench.calibrate.solvers:ReferenceSolver",
    "heuristic": "forgebench.calibrate.solvers:HeuristicSolver",
    "ollama": "forgebench.calibrate.solvers:OllamaSolver",
    "openai": "forgebench.calibrate.solvers:OpenAICompatSolver",
    "litellm": "forgebench.calibrate.solvers:LiteLLMSolver",
}
OVERLAY_PATH = "forgebench.sandbox.runner:overlay"
VALIDATOR_PATH = "forgebench.validate.validator:Validator"
MUTATION_PATH = "forgebench.validate.mutation:MutationTester"
AMPLIFIER_PATH = "forgebench.validate.amplify:TestAmplifier"
CERTIFICATE_VERIFY_PATH = "forgebench.validate.certificate:verify"
VARIATION_ENGINE_PATH = "forgebench.variation.engine:VariationEngine"
VARIATORS_MODULE = "forgebench.variation.variators"
DIVERSITY_PATH = "forgebench.variation.diversity:diversity_report"
CALIBRATOR_PATH = "forgebench.calibrate.calibrator:Calibrator"
CONTAMINATION_PATH = "forgebench.calibrate.contamination:ContaminationChecker"
IRT_PATH = "forgebench.calibrate.irt:fit_from_calibrations"
MEMORIZATION_PATH = "forgebench.calibrate.memorization:probe"
REPORT_CARD_PATH = "forgebench.calibrate.report_card:build"
EXPORT_PATH = "forgebench.report.export:export_dataset"
EVIDENCE_PATH = "forgebench.report.evidence:write_evidence"
HF_EXPORT_PATH = "forgebench.report.hf_export:export_hf"
DASHBOARD_SERVE_PATH = "dashboard.app:serve"
DASHBOARD_APP_PATH = "dashboard.app:create_app"

# Optional analysis components: role -> import path.
ANALYSIS_PATHS: Dict[str, str] = {
    "amplifier": AMPLIFIER_PATH,
    "certificate_verify": CERTIFICATE_VERIFY_PATH,
    "irt": IRT_PATH,
    "memorization": MEMORIZATION_PATH,
    "report_card": REPORT_CARD_PATH,
    "diversity": DIVERSITY_PATH,
    "evidence": EVIDENCE_PATH,
    "hf_export": HF_EXPORT_PATH,
}


# ------------------------------------------------------------------ errors


class ComponentError(ImportError):
    """A component could not be loaded or constructed."""


class ComponentMissing(ComponentError):
    """The module / attribute does not exist (yet)."""


class ComponentBroken(ComponentError):
    """The module exists but raised while importing or constructing."""


# --------------------------------------------------------------- loading


def _ensure_project_root_on_path() -> None:
    """Make the top-level ``dashboard`` package importable when run from anywhere."""
    root = str(Path(__file__).resolve().parent.parent)
    if root not in sys.path:
        sys.path.append(root)


def load_object(path: str) -> Any:
    """Import ``"pkg.module:Attr"`` (or ``"pkg.module.Attr"``) lazily."""
    if ":" in path:
        mod_name, attr = path.split(":", 1)
    else:
        mod_name, _, attr = path.rpartition(".")
    if mod_name.split(".")[0] == "dashboard":
        _ensure_project_root_on_path()
    try:
        module = importlib.import_module(mod_name)
    except ModuleNotFoundError as exc:
        missing = exc.name or ""
        if missing and (mod_name == missing or mod_name.startswith(missing + ".")):
            raise ComponentMissing(f"module {mod_name!r} not found") from exc
        raise ComponentBroken(f"{mod_name!r} needs missing dependency {missing!r}") from exc
    except Exception as exc:  # noqa: BLE001 - syntax errors etc. in a sibling module
        raise ComponentBroken(f"importing {mod_name!r} failed: {type(exc).__name__}: {exc}") from exc
    try:
        return getattr(module, attr)
    except AttributeError as exc:
        raise ComponentMissing(f"{mod_name!r} has no attribute {attr!r}") from exc


def is_available(path: str) -> bool:
    try:
        load_object(path)
        return True
    except ComponentError:
        return False


def instantiate(factory: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Call ``factory`` passing only the keyword arguments its signature accepts."""
    try:
        sig = inspect.signature(factory)
    except (TypeError, ValueError):
        return factory(*args)
    params = sig.parameters.values()
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params):
        return factory(*args, **kwargs)
    accepted = {p.name for p in params if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)}
    return factory(*args, **{k: v for k, v in kwargs.items() if k in accepted})


def call_with_supported(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Like :func:`instantiate` but for plain functions / methods."""
    return instantiate(fn, *args, **kwargs)


def is_fallback(obj: Any) -> bool:
    return bool(getattr(obj, "_forgebench_fallback", False))


def qualname(obj: Any) -> str:
    """Dotted name of a class / function, or of an instance's class."""
    target = obj if (isinstance(obj, type) or inspect.isfunction(obj) or inspect.ismethod(obj)) else type(obj)
    return f"{getattr(target, '__module__', '?')}.{getattr(target, '__qualname__', getattr(target, '__name__', '?'))}"


def component_state(label: str) -> str:
    """``real`` / ``fallback`` / ``unavailable`` from a :attr:`Registry.components` label."""
    if label.startswith("fallback:") or "used fallback" in label:
        return "fallback"
    if label.startswith("unavailable"):
        return "unavailable"
    return "real"


def _docker_usable(timeout_s: float = 8.0) -> bool:
    exe = shutil.which("docker")
    if not exe:
        return False
    try:
        proc = subprocess.run([exe, "info", "--format", "{{.ServerVersion}}"], capture_output=True,
                              text=True, timeout=timeout_s)
        return proc.returncode == 0 and bool(proc.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return False


# ---------------------------------------------------------------- registry


class Registry:
    """Resolves component names to objects and records what was used.

    ``components`` maps a role (``"runner"``, ``"generator:synthetic"`` ...) to the
    dotted class name that was used, prefixed ``fallback:`` for built-in stubs and
    ``unavailable:`` for optional components whose stage was skipped.
    """

    def __init__(self, allow_fallbacks: bool = True) -> None:
        self.allow_fallbacks = allow_fallbacks
        self.components: Dict[str, str] = {}
        self.warnings: List[str] = []

    # -- internals
    def _note(self, role: str, obj: Any, reason: Optional[str] = None) -> Any:
        label = qualname(obj)
        if is_fallback(obj):
            label = f"fallback:{label}"
            if reason:
                label += f" ({reason})"
        self.components[role] = label
        return obj

    def _unavailable(self, role: str, reason: str) -> None:
        self.components[role] = f"unavailable: {reason}"[:300]

    def _warn(self, msg: str) -> None:
        self.warnings.append(msg)
        log.warning(msg)

    def _resolve(self, role: str, path: str, fallback: Optional[Callable[[], Any]],
                 args: Sequence[Any] = (), kwargs: Optional[Dict[str, Any]] = None,
                 construct: bool = True) -> Any:
        kwargs = kwargs or {}
        try:
            target = load_object(path)
            if not construct:
                return self._note(role, target)
            try:
                obj = instantiate(target, *args, **kwargs)
            except Exception as exc:  # noqa: BLE001
                raise ComponentBroken(f"constructing {path} failed: {type(exc).__name__}: {exc}") from exc
            return self._note(role, obj)
        except ComponentError as exc:
            if not self.allow_fallbacks or fallback is None:
                raise
            self._warn(f"{role}: {exc}; using built-in fallback")
            return self._note(role, fallback(), reason=str(exc))

    # -- status
    def status(self) -> Dict[str, str]:
        """``{role: real|fallback|unavailable}`` for every component touched so far."""
        return {role: component_state(label) for role, label in sorted(self.components.items())}

    def status_counts(self) -> Dict[str, int]:
        counts = {"real": 0, "fallback": 0, "unavailable": 0}
        for state in self.status().values():
            counts[state] = counts.get(state, 0) + 1
        return counts

    # -- public API
    def overlay(self) -> Callable[[List[FileBlob], List[FileBlob]], List[FileBlob]]:
        """``overlay(workspace, patch) -> files`` from the sandbox, or the local copy."""
        try:
            return load_object(OVERLAY_PATH)
        except ComponentError:
            return fallback_overlay

    def generator(self, name: str, **kwargs: Any) -> Any:
        key = GENERATOR_ALIASES.get(name.lower(), name.lower())
        path = GENERATOR_PATHS.get(key)
        role_key = key
        if path is None:
            path = name if ":" in name else ""
            role_key = name
            if not path:
                raise ComponentMissing(f"unknown generator {name!r}; known: {sorted(GENERATOR_PATHS)}")
        fb = None
        if key == "synthetic":
            fb = lambda: FallbackSeedGenerator(mode="bug")  # noqa: E731
        elif key == "spec":
            fb = lambda: FallbackSeedGenerator(mode="spec")  # noqa: E731
        return self._resolve(f"generator:{role_key}", path, fb, kwargs=kwargs)

    def runner(self, name: str = "subprocess", **kwargs: Any) -> Any:
        name = (name or "subprocess").lower()
        if name in ("auto", "docker"):
            try:
                cls = load_object(RUNNER_PATHS["docker"])
                if self._docker_ok(cls):
                    return self._note("runner", instantiate(cls, **kwargs))
                reason = "docker daemon not available"
            except ComponentError as exc:
                reason = str(exc)
            except Exception as exc:  # noqa: BLE001
                reason = f"DockerRunner failed: {type(exc).__name__}: {exc}"
            if name == "docker":
                if not self.allow_fallbacks:
                    raise ComponentMissing(f"docker runner requested but {reason}")
                self._warn(f"runner: docker requested but {reason}; using subprocess runner")
            else:
                log.info("runner auto: %s -> subprocess", reason)
        elif name != "subprocess":
            raise ComponentMissing(f"unknown runner {name!r}; choose subprocess|docker|auto")
        return self._resolve("runner", RUNNER_PATHS["subprocess"], FallbackSubprocessRunner, kwargs=kwargs)

    @staticmethod
    def _docker_ok(cls: Any) -> bool:
        for attr in ("available", "is_available"):
            fn = getattr(cls, attr, None)
            if callable(fn):
                try:
                    return bool(fn())
                except TypeError:
                    pass
                except Exception:  # noqa: BLE001
                    return False
        return _docker_usable()

    def solver(self, spec: str) -> Any:
        """``"null"``, ``"heuristic"``, ``"ollama:qwen2.5:7b"``, ``"litellm:gpt-4o-mini"`` ...

        Prefers F6's ``make_solver(spec)``; falls back to the class paths, then to
        the built-in null / reference stand-ins.
        """
        spec = spec.strip()
        base, _, arg = spec.partition(":")
        base = base.strip().lower()
        role = f"solver:{spec}"
        reason = ""
        try:
            make = load_object(MAKE_SOLVER_PATH)
        except ComponentError as exc:
            make, reason = None, str(exc)
        if make is not None:
            try:
                return self._note(role, make(spec))
            except Exception as exc:  # noqa: BLE001
                reason = f"make_solver({spec!r}) failed: {type(exc).__name__}: {exc}"
                if base not in SOLVER_PATHS:
                    raise ComponentBroken(reason) from exc
        path = SOLVER_PATHS.get(base)
        if path is None:
            raise ComponentMissing(f"unknown solver {spec!r}; known: {sorted(SOLVER_PATHS)}")
        fb = {"null": FallbackNullSolver, "reference": FallbackReferenceSolver}.get(base)
        kwargs = {"model": arg} if arg else {}
        try:
            return self._resolve(role, path, fb, kwargs=kwargs)
        except ComponentError as exc:
            raise ComponentMissing(f"{exc}" + (f"; {reason}" if reason else "")) from exc

    def solvers(self, specs: Iterable[str]) -> List[Any]:
        out = []
        for spec in specs:
            try:
                out.append(self.solver(spec))
            except ComponentError as exc:
                self._warn(f"solver {spec!r} skipped: {exc}")
                self._unavailable(f"solver:{spec}", str(exc))
        return out

    def validator(self, runner: Any, **kwargs: Any) -> Any:
        return self._resolve("validator", VALIDATOR_PATH, lambda: FallbackValidator(runner, self.overlay()),
                             args=(runner,), kwargs=kwargs)

    def mutation_tester(self, runner: Any, **kwargs: Any) -> Any:
        return self._resolve("mutation_tester", MUTATION_PATH,
                             lambda: FallbackMutationTester(runner, self.overlay()), args=(runner,), kwargs=kwargs)

    def amplifier(self, runner: Any, **kwargs: Any) -> Optional[Any]:
        """F4's ``TestAmplifier`` or ``None`` (amplification is skipped, never faked)."""
        try:
            return self._resolve("amplifier", AMPLIFIER_PATH, None, args=(runner,), kwargs=kwargs)
        except ComponentError as exc:
            self._unavailable("amplifier", str(exc))
            self._warn(f"amplifier unavailable ({exc}); weak tests will not be hardened")
            return None

    def variation_engine(self, variator_names: Optional[Sequence[str]] = None, **kwargs: Any) -> Any:
        variators = None
        if variator_names:
            variators = self._variators(variator_names)
        kw = dict(kwargs)
        if variators:
            kw["variators"] = variators
        return self._resolve("variation_engine", VARIATION_ENGINE_PATH, FallbackVariationEngine, kwargs=kw)

    def _variators(self, names: Sequence[str]) -> Optional[List[Any]]:
        try:
            module = importlib.import_module(VARIATORS_MODULE)
        except Exception as exc:  # noqa: BLE001
            self._warn(f"variators module unavailable ({exc}); using engine defaults")
            return None
        found: Dict[str, Any] = {}
        for attr in dir(module):
            obj = getattr(module, attr)
            if isinstance(obj, type) and callable(getattr(obj, "vary", None)):
                for key in {attr.lower(), str(getattr(obj, "name", "")).lower()}:
                    if key:
                        found[key] = obj
        chosen = []
        for name in names:
            cls = found.get(name.lower()) or found.get(name.lower() + "variator")
            if cls is None:
                self._warn(f"variator {name!r} not found; known: {sorted(k for k in found if k)}")
                continue
            try:
                chosen.append(cls())
            except Exception as exc:  # noqa: BLE001
                self._warn(f"variator {name!r} failed to construct: {exc}")
        return chosen or None

    def calibrator(self, runner: Any, solvers: List[Any], role: str = "calibrator", **kwargs: Any) -> Any:
        return self._resolve(role, CALIBRATOR_PATH,
                             lambda: FallbackCalibrator(runner, solvers, self.overlay()),
                             args=(runner, solvers), kwargs=kwargs)

    def contamination_checker(self, **kwargs: Any) -> Any:
        return self._resolve("contamination_checker", CONTAMINATION_PATH, FallbackContaminationChecker, kwargs=kwargs)

    def exporter(self) -> Callable[..., Any]:
        return self._resolve("exporter", EXPORT_PATH, lambda: fallback_export_dataset, construct=False)

    def analysis(self, role: str) -> Optional[Callable[..., Any]]:
        """Optional function / class from :data:`ANALYSIS_PATHS`, or ``None`` (recorded as unavailable).

        ``diversity`` and ``certificate_verify`` have small, clearly-labelled
        built-in fallbacks; the others are skipped when missing.
        """
        path = ANALYSIS_PATHS[role]
        fb = {"diversity": lambda: fallback_diversity_report,
              "certificate_verify": lambda: fallback_certificate_verify}.get(role)
        try:
            return self._resolve(role, path, fb, construct=False)
        except ComponentError as exc:
            self._unavailable(role, str(exc))
            return None

    def dashboard_serve(self) -> Optional[Callable[..., Any]]:
        try:
            return self._resolve("dashboard", DASHBOARD_SERVE_PATH, None, construct=False)
        except ComponentError as exc:
            self._unavailable("dashboard", str(exc))
            return None


def describe_components() -> Dict[str, str]:
    """Which real modules are importable right now (``ok`` / reason)."""
    paths = {f"generator:{k}": v for k, v in GENERATOR_PATHS.items()}
    paths.update({f"runner:{k}": v for k, v in RUNNER_PATHS.items()})
    paths["solver:make_solver"] = MAKE_SOLVER_PATH
    paths.update({f"solver:{k}": v for k, v in SOLVER_PATHS.items()})
    paths.update({
        "overlay": OVERLAY_PATH, "validator": VALIDATOR_PATH, "mutation_tester": MUTATION_PATH,
        "variation_engine": VARIATION_ENGINE_PATH, "calibrator": CALIBRATOR_PATH,
        "contamination_checker": CONTAMINATION_PATH, "exporter": EXPORT_PATH,
        "dashboard": DASHBOARD_SERVE_PATH,
    })
    paths.update(ANALYSIS_PATHS)
    out = {}
    for role, path in sorted(paths.items()):
        try:
            load_object(path)
            out[role] = "ok"
        except ComponentError as exc:
            out[role] = f"unavailable: {exc}"
    return out


# =========================================================================
# FALLBACKS - minimal stand-ins used ONLY when the real module is missing.
# They are deliberately small; the real implementations live in the sibling
# packages (generators / sandbox / validate / variation / calibrate / report).
# =========================================================================


def fallback_overlay(workspace: List[FileBlob], patch: List[FileBlob]) -> List[FileBlob]:
    """FALLBACK: files of ``workspace`` with ``patch`` files replacing / adding by path."""
    merged: Dict[str, FileBlob] = {b.path: b for b in workspace}
    for b in patch or []:
        merged[b.path] = b
    return list(merged.values())


def _python_command(command: List[str]) -> List[str]:
    cmd = list(command)
    if cmd and cmd[0] in ("python", "python3", "py"):
        cmd[0] = sys.executable
    return cmd


_PYTEST_COUNTS = re.compile(r"(\d+) (passed|failed|error|errors)")


class FallbackSubprocessRunner:
    """FALLBACK runner: temp dir + subprocess + timeout, scrubbed environment."""

    name = "fallback-subprocess"
    _forgebench_fallback = True

    def run(self, files: List[FileBlob], command: List[str], timeout_s: int) -> RunResult:
        start = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="fb-run-") as tmp:
            root = Path(tmp)
            for blob in files:
                target = (root / blob.path).resolve()
                if root.resolve() not in target.parents:
                    return RunResult(False, -1, 0.0, stderr=f"refusing path outside workspace: {blob.path}")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(blob.content, encoding="utf-8", newline="\n")
            env = {k: v for k, v in os.environ.items()
                   if k.upper() in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE", "COMSPEC", "PATHEXT", "LANG")}
            env.update({"PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0", "PYTHONIOENCODING": "utf-8",
                        "PYTEST_ADDOPTS": "-p no:cacheprovider"})
            try:
                proc = subprocess.run(_python_command(command), cwd=tmp, env=env, capture_output=True,
                                      text=True, encoding="utf-8", errors="replace", timeout=timeout_s)
            except subprocess.TimeoutExpired as exc:
                return RunResult(False, -1, time.perf_counter() - start, stdout=str(exc.stdout or "")[-4000:],
                                 stderr="timeout", timed_out=True)
            except OSError as exc:
                return RunResult(False, -1, time.perf_counter() - start, stderr=str(exc))
        out = proc.stdout or ""
        passed = failed = 0
        for num, word in _PYTEST_COUNTS.findall(out):
            if word == "passed":
                passed = int(num)
            else:
                failed += int(num)
        return RunResult(passed=proc.returncode == 0, exit_code=proc.returncode,
                         duration_s=time.perf_counter() - start, stdout=out[-4000:],
                         stderr=(proc.stderr or "")[-4000:], tests_passed=passed, tests_failed=failed)


def _run_task(runner: Any, overlay: Callable, task: Task, patch: List[FileBlob]) -> RunResult:
    files = overlay(task.workspace, patch) + list(task.tests.files)
    return runner.run(files, list(task.tests.command), int(task.tests.timeout_s))


class FallbackValidator:
    """FALLBACK validator: reference passes, original fails, 3x rerun flakiness."""

    _forgebench_fallback = True

    def __init__(self, runner: Any, overlay: Callable = fallback_overlay, reruns: int = 3) -> None:
        self.runner, self.overlay, self.reruns = runner, overlay, reruns

    def validate(self, task: Task) -> ValidationReport:
        reasons: List[str] = []
        ref_runs = [_run_task(self.runner, self.overlay, task, task.reference_solution) for _ in range(self.reruns)]
        ref_ok = [r.passed for r in ref_runs]
        reference_passes = all(ref_ok)
        flaky = len(set(ref_ok)) > 1
        orig = _run_task(self.runner, self.overlay, task, [])
        original_fails = not orig.passed
        if not reference_passes:
            tail = (ref_runs[0].stdout or ref_runs[0].stderr).strip().splitlines()[-1:] or [""]
            reasons.append(f"reference solution does not pass hidden tests ({tail[0][:160]})")
        if not original_fails:
            reasons.append("untouched workspace already passes the tests (task is trivial)")
        if flaky:
            reasons.append(f"reference result changed across {self.reruns} reruns (flaky)")
        return ValidationReport(task_id=task.task_id, reference_passes=reference_passes, original_fails=original_fails,
                                flaky=flaky, reasons=reasons, valid=reference_passes and original_fails and not flaky)


# ---- tiny AST mutation helpers shared by the fallback generator + mutation tester

_CMP_SWAP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq}
_BIN_SWAP = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.FloorDiv, ast.FloorDiv: ast.Mult, ast.Mod: ast.FloorDiv}
_BUG_TAG = {ast.Lt: "boundary", ast.LtE: "boundary", ast.Gt: "boundary", ast.GtE: "boundary",
            ast.Eq: "wrong-comparison", ast.NotEq: "wrong-comparison", ast.Add: "wrong-operator",
            ast.Sub: "wrong-operator", ast.Mult: "wrong-operator", ast.FloorDiv: "wrong-operator", ast.Mod: "wrong-operator"}


def _single_op_mutants(source: str) -> List[Tuple[str, str]]:
    """All sources obtained by swapping exactly one comparison / arithmetic operator."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    sites = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            for i, op in enumerate(node.ops):
                if type(op) in _CMP_SWAP:
                    sites.append((node, i, type(op)))
        elif isinstance(node, (ast.BinOp, ast.AugAssign)) and type(node.op) in _BIN_SWAP:
            sites.append((node, None, type(node.op)))
    out = []
    for node, i, op_type in sites:
        if i is None:
            old = node.op
            node.op = _BIN_SWAP[op_type]()
            out.append((ast.unparse(tree) + "\n", _BUG_TAG[op_type]))
            node.op = old
        else:
            old = node.ops[i]
            node.ops[i] = _CMP_SWAP[op_type]()
            out.append((ast.unparse(tree) + "\n", _BUG_TAG[op_type]))
            node.ops[i] = old
    return out


class FallbackMutationTester:
    """FALLBACK mutation tester: single-operator mutants of the reference .py files."""

    _forgebench_fallback = True

    def __init__(self, runner: Any, overlay: Callable = fallback_overlay) -> None:
        self.runner, self.overlay = runner, overlay

    def score(self, task: Task, max_mutants: int = 20) -> Tuple[int, int]:
        mutants: List[List[FileBlob]] = []
        for blob in task.reference_solution:
            if blob.path.endswith(".py"):
                for src, _ in _single_op_mutants(blob.content):
                    if src.strip() != blob.content.strip():
                        mutants.append([FileBlob(blob.path, src)])
        mutants = mutants[:max_mutants]
        killed = 0
        for patch in mutants:
            merged = self.overlay(task.reference_solution, patch)
            if not _run_task(self.runner, self.overlay, task, merged).passed:
                killed += 1
        return killed, len(mutants)


# ---- fallback seed corpus: small, original, MIT-style snippets written for ForgeBench

_SEEDS: List[Dict[str, str]] = [
    {"module": "clamp", "func": "clamp", "doc": "Clamp x into the closed interval [lo, hi].",
     "src": "def clamp(x, lo, hi):\n    \"\"\"Clamp x into the closed interval [lo, hi].\"\"\"\n    if x < lo:\n        return lo\n    if x > hi:\n        return hi\n    return x\n",
     "tests": "from clamp import clamp\n\ndef test_inside():\n    assert clamp(5, 0, 10) == 5\n\ndef test_below():\n    assert clamp(-3, 0, 10) == 0\n\ndef test_above():\n    assert clamp(42, 0, 10) == 10\n\ndef test_edges():\n    assert clamp(0, 0, 10) == 0\n    assert clamp(10, 0, 10) == 10\n"},
    {"module": "search", "func": "binary_search", "doc": "Return the index of target in sorted list xs, or -1.",
     "src": "def binary_search(xs, target):\n    \"\"\"Return the index of target in sorted list xs, or -1.\"\"\"\n    lo, hi = 0, len(xs) - 1\n    while lo <= hi:\n        mid = (lo + hi) // 2\n        if xs[mid] == target:\n            return mid\n        if xs[mid] < target:\n            lo = mid + 1\n        else:\n            hi = mid - 1\n    return -1\n",
     "tests": "from search import binary_search\n\ndef test_found():\n    xs = [1, 3, 5, 7, 9, 11]\n    for i, x in enumerate(xs):\n        assert binary_search(xs, x) == i\n\ndef test_missing():\n    assert binary_search([1, 3, 5], 4) == -1\n    assert binary_search([], 1) == -1\n\ndef test_single():\n    assert binary_search([2], 2) == 0\n"},
    {"module": "textstats", "func": "count_vowels", "doc": "Count vowels (a, e, i, o, u; any case) in text.",
     "src": "def count_vowels(text):\n    \"\"\"Count vowels (a, e, i, o, u; any case) in text.\"\"\"\n    total = 0\n    for ch in text.lower():\n        if ch in 'aeiou':\n            total += 1\n    return total\n",
     "tests": "from textstats import count_vowels\n\ndef test_basic():\n    assert count_vowels('hello') == 2\n\ndef test_case():\n    assert count_vowels('AEIOU') == 5\n\ndef test_none():\n    assert count_vowels('rhythm') == 0\n    assert count_vowels('') == 0\n"},
    {"module": "mathx", "func": "gcd", "doc": "Greatest common divisor of two non-negative ints (Euclid).",
     "src": "def gcd(a, b):\n    \"\"\"Greatest common divisor of two non-negative ints (Euclid).\"\"\"\n    while b != 0:\n        a, b = b, a % b\n    return a\n",
     "tests": "from mathx import gcd\n\ndef test_basic():\n    assert gcd(12, 18) == 6\n    assert gcd(17, 5) == 1\n\ndef test_zero():\n    assert gcd(0, 7) == 7\n    assert gcd(9, 0) == 9\n"},
    {"module": "seqs", "func": "running_total", "doc": "Return the list of prefix sums of xs.",
     "src": "def running_total(xs):\n    \"\"\"Return the list of prefix sums of xs.\"\"\"\n    out = []\n    acc = 0\n    for x in xs:\n        acc = acc + x\n        out.append(acc)\n    return out\n",
     "tests": "from seqs import running_total\n\ndef test_basic():\n    assert running_total([1, 2, 3, 4]) == [1, 3, 6, 10]\n\ndef test_empty():\n    assert running_total([]) == []\n\ndef test_negative():\n    assert running_total([5, -2, -3]) == [5, 3, 0]\n"},
    {"module": "fizz", "func": "fizzbuzz", "doc": "Return 'Fizz', 'Buzz', 'FizzBuzz' or str(n) for n >= 1.",
     "src": "def fizzbuzz(n):\n    \"\"\"Return 'Fizz', 'Buzz', 'FizzBuzz' or str(n) for n >= 1.\"\"\"\n    if n % 15 == 0:\n        return 'FizzBuzz'\n    if n % 3 == 0:\n        return 'Fizz'\n    if n % 5 == 0:\n        return 'Buzz'\n    return str(n)\n",
     "tests": "from fizz import fizzbuzz\n\ndef test_plain():\n    assert fizzbuzz(1) == '1'\n    assert fizzbuzz(7) == '7'\n\ndef test_fizz_buzz():\n    assert fizzbuzz(9) == 'Fizz'\n    assert fizzbuzz(10) == 'Buzz'\n    assert fizzbuzz(30) == 'FizzBuzz'\n"},
]


class FallbackSeedGenerator:
    """FALLBACK generator over a tiny inline seed set.

    ``mode="bug"``: inject one operator swap (bug_fix task).
    ``mode="spec"``: replace the body with ``raise NotImplementedError`` (feature task).
    """

    _forgebench_fallback = True

    def __init__(self, mode: str = "bug") -> None:
        self.mode = mode
        self.name = f"fallback-{mode}"

    def _task(self, seed: Dict[str, str], workspace_src: str, bug_tag: str, k: int) -> Task:
        from .io import stable_task_id

        path = f"{seed['module']}.py"
        if self.mode == "bug":
            kind, title = TaskKind.BUG_FIX, f"Fix the bug in {seed['func']}()"
            prompt = (f"The function `{seed['func']}` in `{path}` has a bug. Its contract: {seed['doc']}\n"
                      f"Fix the implementation so it satisfies the contract. Do not change its signature.")
            tags = [bug_tag, "python", "fallback"]
        else:
            kind, title = TaskKind.FEATURE, f"Implement {seed['func']}()"
            prompt = (f"Implement `{seed['func']}` in `{path}`. Specification: {seed['doc']}\n"
                      f"Keep the existing signature.")
            tags = ["implement-function", "python", "fallback"]
        task = Task(
            task_id="", kind=kind, language=Language.PYTHON, origin=Origin.SYNTHETIC, title=title, prompt=prompt,
            workspace=[FileBlob(path, workspace_src)], reference_solution=[FileBlob(path, seed["src"])],
            tests=TestSpec(files=[FileBlob(f"test_{seed['module']}.py", seed["tests"])],
                           command=["python", "-m", "pytest", "-q"], timeout_s=60),
            tags=tags, source={"generator": self.name, "seed": seed["module"], "variant_index": k,
                               "license": "MIT (ForgeBench built-in fallback seed)"},
        )
        task.task_id = stable_task_id(task)
        return task

    def generate(self, n: int, seed: int = 0) -> List[Task]:
        rng = random.Random(seed)
        pool: List[Task] = []
        for s in _SEEDS:
            if self.mode == "bug":
                mutants = _single_op_mutants(s["src"])
                rng.shuffle(mutants)
                for k, (src, tag) in enumerate(mutants[:3]):
                    pool.append(self._task(s, src, tag, k))
            else:
                tree = ast.parse(s["src"])
                fn = tree.body[0]
                fn.body = [fn.body[0], ast.parse("raise NotImplementedError").body[0]]  # keep docstring
                pool.append(self._task(s, ast.unparse(tree) + "\n", "spec", 0))
        rng.shuffle(pool)
        # interleave seeds so small n still covers several functions
        by_seed: Dict[str, List[Task]] = {}
        for t in pool:
            by_seed.setdefault(t.source["seed"], []).append(t)
        ordered: List[Task] = []
        while any(by_seed.values()):
            for key in list(by_seed):
                if by_seed[key]:
                    ordered.append(by_seed[key].pop())
        return ordered[: max(0, n)]


_PARAPHRASES = [
    "Task: {title}.\n\n{prompt}\n\nAll hidden tests must pass.",
    "{prompt}\n\nYour change will be graded by a hidden test-suite; keep the public API unchanged.",
    "You are maintaining a small Python module. {prompt}",
]


class FallbackVariationEngine:
    """FALLBACK variation engine: prompt-paraphrase variants only."""

    _forgebench_fallback = True

    def __init__(self, variators: Optional[List[Any]] = None) -> None:
        self.variators = variators or []

    def expand(self, task: Task, k: int = 3, seed: int = 0) -> List[Task]:
        from .io import stable_task_id

        out: List[Task] = []
        for v in self.variators:  # honour explicitly requested real variators if any
            if len(out) >= k:
                break
            try:
                child = v.vary(task, seed=seed + len(out))
            except Exception:  # noqa: BLE001
                child = None
            if child is not None:
                out.append(child)
        i = 0
        while len(out) < k and i < len(_PARAPHRASES):
            template = _PARAPHRASES[(seed + i) % len(_PARAPHRASES)]
            i += 1
            child = Task.from_dict(task.to_dict())
            child.origin, child.parent_id, child.difficulty = Origin.VARIANT, task.task_id, None
            child.prompt = template.format(title=task.title, prompt=task.prompt)
            child.tags = list(task.tags) + ["variant:paraphrase"]
            child.source = dict(task.source, variator="fallback-paraphrase")
            child.task_id = stable_task_id(child)
            out.append(child)
        return out


class FallbackNullSolver:
    """FALLBACK solver that changes nothing (should never pass a valid task)."""

    name = "null"
    _forgebench_fallback = True

    def solve(self, task: Task) -> List[FileBlob]:
        return []


class FallbackReferenceSolver:
    """FALLBACK solver returning the reference solution (sanity upper bound)."""

    name = "reference"
    _forgebench_fallback = True

    def solve(self, task: Task) -> List[FileBlob]:
        return list(task.reference_solution)


_SANITY_SOLVERS = {"null", "reference"}


def difficulty_from_pass_rate(rate: float) -> Difficulty:
    if rate <= 0.0:
        return Difficulty.UNSOLVED
    if rate >= 0.67:
        return Difficulty.EASY
    if rate >= 0.34:
        return Difficulty.MEDIUM
    return Difficulty.HARD


class FallbackCalibrator:
    """FALLBACK calibrator: run every solver; pass rate over non-sanity solvers if any."""

    _forgebench_fallback = True

    def __init__(self, runner: Any, solvers: List[Any], overlay: Callable = fallback_overlay) -> None:
        self.runner, self.solvers, self.overlay = runner, solvers, overlay

    def calibrate(self, task: Task) -> CalibrationResult:
        attempts: List[SolverAttempt] = []
        for solver in self.solvers:
            name = str(getattr(solver, "name", type(solver).__name__))
            start = time.perf_counter()
            try:
                patch = solver.solve(task) or []
                passed = _run_task(self.runner, self.overlay, task, patch).passed
                attempts.append(SolverAttempt(name, passed, time.perf_counter() - start))
            except Exception as exc:  # noqa: BLE001
                attempts.append(SolverAttempt(name, False, time.perf_counter() - start, error=f"{type(exc).__name__}: {exc}"))
        graded = [a for a in attempts if a.solver not in _SANITY_SOLVERS] or attempts
        rate = sum(a.passed for a in graded) / len(graded) if graded else 0.0
        return CalibrationResult(task_id=task.task_id, attempts=attempts, pass_rate=rate,
                                 difficulty=difficulty_from_pass_rate(rate))


class FallbackContaminationChecker:
    """FALLBACK contamination checker: no corpus available, always 0.0."""

    _forgebench_fallback = True

    def score(self, task: Task) -> float:
        return 0.0


def fallback_export_dataset(tasks: List[Task], reports: List[ValidationReport],
                            calibrations: List[CalibrationResult], out_dir: str) -> Dict[str, Any]:
    """FALLBACK export: tasks/validation/calibration JSONL + a small summary.json."""
    from collections import Counter

    from .io import save_calibrations, save_reports, save_tasks, write_json

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    save_tasks(out / "tasks.jsonl", tasks)
    save_reports(out / "validation.jsonl", reports)
    save_calibrations(out / "calibration.jsonl", calibrations)
    scores = [r.mutation_score for r in reports if r.mutation_score is not None]
    summary = {
        "n_tasks": len(tasks),
        "by_kind": dict(Counter(t.kind.value for t in tasks)),
        "by_language": dict(Counter(t.language.value for t in tasks)),
        "by_origin": dict(Counter(t.origin.value for t in tasks)),
        "by_difficulty": dict(Counter((t.difficulty.value if t.difficulty else "uncalibrated") for t in tasks)),
        "validation": {"total": len(reports), "valid": sum(r.valid for r in reports)},
        "mean_mutation_score": round(sum(scores) / len(scores), 4) if scores else None,
        "exporter": "fallback",
    }
    write_json(out / "summary.json", summary)
    return summary


# ---- analysis fallbacks (small, real computations; labelled "fallback" in the manifest)

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+|[^\sA-Za-z0-9_]")


def _task_text(task: Any) -> str:
    if isinstance(task, Task):
        files = task.workspace
        return task.prompt + "\n" + "\n".join(b.content for b in files)
    d = dict(task)
    files = d.get("workspace") or []
    return str(d.get("prompt", "")) + "\n" + "\n".join(str(f.get("content", "")) for f in files)


def _shingle_set(text: str, k: int = 5) -> set:
    toks = _TOKEN_RE.findall(text)
    if len(toks) < k:
        return {" ".join(toks)} if toks else set()
    return {" ".join(toks[i:i + k]) for i in range(len(toks) - k + 1)}


def fallback_diversity_report(tasks: Sequence[Any]) -> Dict[str, Any]:
    """FALLBACK diversity report (exact token-5-gram Jaccard; used only if F5's module is missing)."""
    items = list(tasks)
    sets = [_shingle_set(_task_text(t)) for t in items]
    n = len(sets)
    sims: List[float] = []
    near_dups = 0
    for i in range(n):
        for j in range(i + 1, n):
            a, b = sets[i], sets[j]
            sim = (len(a & b) / len(a | b)) if (a or b) else 1.0
            sims.append(sim)
            if sim >= 0.9:
                near_dups += 1
    mean_sim = sum(sims) / len(sims) if sims else 0.0
    return {
        "method": "fallback:exact-token-5gram-jaccard",
        "n_tasks": n,
        "pairs": len(sims),
        "mean_pairwise_distance": round(1.0 - mean_sim, 4),
        "near_duplicate_pairs": near_dups,
        "near_dup_rate": round(near_dups / len(sims), 4) if sims else 0.0,
    }


fallback_diversity_report._forgebench_fallback = True  # type: ignore[attr-defined]


def fallback_certificate_verify(task: Task, report: ValidationReport, runner: Any) -> Tuple[bool, List[str]]:
    """FALLBACK certificate check: recompute content hashes (if certified) and re-run the two core checks."""
    import hashlib
    import json

    problems: List[str] = []
    cert = (report.details or {}).get("certificate") if report is not None else None

    def digest(blobs: Sequence[FileBlob]) -> str:
        payload = json.dumps(sorted([b.path, b.content] for b in blobs), ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    if isinstance(cert, dict):
        for key, blobs in (("workspace_sha256", task.workspace), ("reference_sha256", task.reference_solution),
                           ("tests_sha256", task.tests.files)):
            want = cert.get(key)
            if want and want != digest(blobs):
                problems.append(f"{key} mismatch (fallback hash scheme may differ from the certifier's)")
    overlay = fallback_overlay
    try:
        overlay = load_object(OVERLAY_PATH)
    except ComponentError:
        pass
    ref = _run_task(runner, overlay, task, task.reference_solution)
    if not ref.passed:
        problems.append("reference solution no longer passes the hidden tests")
    orig = _run_task(runner, overlay, task, [])
    if orig.passed:
        problems.append("untouched workspace now passes the hidden tests")
    return (not problems), problems


fallback_certificate_verify._forgebench_fallback = True  # type: ignore[attr-defined]
