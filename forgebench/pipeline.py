"""End-to-end ForgeBench pipeline orchestration.

Owned by F7 (core)::

    from forgebench.config import PipelineConfig
    from forgebench.pipeline import Pipeline

    run_dir = Pipeline(PipelineConfig.load(profile="demo")).run()

Stages (SPEC section 2)::

    generate -> proof gate (validate) -> amplify weak tests -> re-validate
             -> vary -> re-validate variants -> calibrate (solver ladder, pass@k,
             contamination, control gate) -> analyse (IRT, memorisation probe,
             report card, diversity) -> export (+ EVIDENCE.md, datacard, SWE-bench)

Each stage method can also be called on its own.

Resilience rules
----------------
* Every per-task call (validate, amplify, vary, calibrate) is wrapped: a task that
  crashes is rejected with a reason, the run continues.
* A whole stage that crashes is recorded in the manifest and the run continues
  with what it has (e.g. no variants), so the run folder is always populated.
* Optional components (amplifier, IRT, memorisation, report card, diversity)
  are looked up through the registry; a missing one is recorded as
  ``unavailable`` and its stage is skipped - never faked.
* ``run_manifest.json`` is written even when the run fails or is interrupted.

Determinism
-----------
``tasks.jsonl`` is a pure function of (seed, code): tasks are sorted by
``(family, base-before-variant, tier, task_id)``, task ids are content hashes,
per-task metadata never holds wall-clock values (a guard strips known volatile
keys such as ``duration_s``), and ``summary.json["determinism"]`` publishes
``{seed, tasks_sha256, code_fingerprint}``. ``forgebench verify-repro`` checks it.

Progress events
---------------
Pass ``on_event=callable`` to receive plain dicts (``run_start``, ``stage_start``,
``progress``, ``stage_end``, ``run_end``) for live terminal rendering. Events are
emitted from the calling thread; a failing listener never breaks a run.

Run folder layout::

    <out_dir>/
      tasks.jsonl  validation.jsonl  calibration.jsonl  summary.json  (exporter)
      swebench_format.jsonl  datacard.md  EVIDENCE.md
      irt.json  memorization.json  report_card.json  diversity.json   (analysis)
      run_manifest.json        config, timings, counts per stage, components, provenance
      pipeline.log             full log of the run
      stages/generated.jsonl   every base task produced by the generators
      stages/amplified.jsonl   before/after record of every amplification attempt
      stages/variants.jsonl    every variant produced by the variation engine
      stages/rejected.jsonl    {task_id, stage, reasons} for every dropped task
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import logging
import math
import platform
import time
import traceback
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, TypeVar

from . import io as fio
from .config import PipelineConfig, is_llm_solver
from .models import CalibrationResult, Origin, Task, ValidationReport
from .registry import (
    GENERATOR_ALIASES,
    ComponentError,
    Registry,
    call_with_supported,
    fallback_export_dataset,
)

log = logging.getLogger("forgebench.pipeline")

T = TypeVar("T")
R = TypeVar("R")

MANIFEST_NAME = "run_manifest.json"
LOG_NAME = "pipeline.log"
STAGES_DIR = "stages"
ANALYSIS_FILES = {
    "irt": "irt.json",
    "memorization": "memorization.json",
    "report_card": "report_card.json",
    "diversity": "diversity.json",
}
TIER_ORDER = {"surface": 0, "structural": 1, "semantic": 2}
CONTROL_SOLVERS = ("null", "reference")
# Keys that hold wall-clock / timing values; stripped from Task.metadata so that
# tasks.jsonl stays byte-identical across runs with the same seed.
VOLATILE_KEYS = frozenset({
    "duration_s", "elapsed_s", "wall_s", "wall_time_s", "time_s", "runtime_s", "timings_s",
    "timestamp", "started_at", "finished_at", "generated_at",
})
STAGE_ORDER = ("generate", "validate", "amplify", "vary", "validate_variants", "calibrate", "analyse", "export")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _short(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:300]


def _reason_key(reason: str) -> str:
    """Bucket free-text reasons for the manifest histogram (drop details in parens / after colon)."""
    key = reason.split("(")[0].split(":")[0].strip()
    return key[:80] or "unspecified"


def code_fingerprint() -> str:
    """sha256 over the forgebench package sources: a git-free code version."""
    root = Path(__file__).resolve().parent
    h = hashlib.sha256()
    for p in sorted(root.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        h.update(p.relative_to(root).as_posix().encode())
        h.update(b"\0")
        try:
            h.update(p.read_bytes().replace(b"\r\n", b"\n"))
        except OSError:
            pass
    return h.hexdigest()


def _package_version() -> str:
    try:
        from importlib.metadata import version

        return version("forgebench")
    except Exception:  # noqa: BLE001
        return "0.2.0"


def scrub_volatile(obj: Any) -> int:
    """Remove :data:`VOLATILE_KEYS` from nested dicts in place; returns how many were removed."""
    removed = 0
    if isinstance(obj, dict):
        for key in [k for k in obj if k in VOLATILE_KEYS]:
            del obj[key]
            removed += 1
        for v in obj.values():
            removed += scrub_volatile(v)
    elif isinstance(obj, list):
        for v in obj:
            removed += scrub_volatile(v)
    return removed


def tier_of(task: Task) -> Optional[str]:
    var = task.metadata.get("variation")
    if isinstance(var, dict) and var.get("tier"):
        return str(var["tier"])
    for tag in task.tags:
        if str(tag).startswith("tier:"):
            return str(tag)[5:]
    return None


def mutation_of(report: Optional[ValidationReport]) -> Optional[float]:
    if report is None:
        return None
    if report.mutation_score is not None:
        return float(report.mutation_score)
    if report.mutants_total:
        return report.mutants_killed / report.mutants_total
    return None


def _measured_lists(report: ValidationReport) -> Tuple[Optional[List[str]], Optional[List[str]]]:
    d = report.details or {}
    f2p, p2p = d.get("fail_to_pass"), d.get("pass_to_pass")
    if isinstance(f2p, list):
        return [str(x) for x in f2p], [str(x) for x in (p2p or [])]
    return None, None


class Pipeline:
    """Orchestrates one ForgeBench run. Components are built lazily via the registry."""

    def __init__(self, config: Optional[PipelineConfig] = None, registry: Optional[Registry] = None,
                 on_event: Optional[Callable[[Dict[str, Any]], None]] = None) -> None:
        self.config = (config or PipelineConfig()).validate()
        self.registry = registry or Registry(allow_fallbacks=self.config.allow_fallbacks)
        self.on_event = on_event
        self.stages: Dict[str, Dict[str, Any]] = {}
        self.rejected: List[Dict[str, Any]] = []
        self.errors: List[str] = []
        self.manifest: Dict[str, Any] = {}
        self.summary: Dict[str, Any] = {}
        self.analysis: Dict[str, Any] = {}
        self.amplification_log: List[Dict[str, Any]] = []
        self.final_tasks: List[Task] = []
        self.llm_task_ids: List[str] = []
        self.scrubbed_keys = 0
        self._runner: Any = None
        self._validator: Any = None
        self._mutation_tester: Any = None
        self._mutation_unavailable = False
        self._calibrators: Optional[Tuple[Any, Any]] = None
        self._contamination: Any = None
        self._contamination_unavailable = False

    # ------------------------------------------------------------ components

    @property
    def runner(self) -> Any:
        if self._runner is None:
            self._runner = self.registry.runner(self.config.runner)
            log.info("runner: %s", self.registry.components.get("runner"))
        return self._runner

    @property
    def validator(self) -> Any:
        if self._validator is None:
            cfg = self.config
            self._validator = self.registry.validator(self.runner, max_mutants=cfg.max_mutants, reruns=cfg.reruns,
                                                      min_mutation_score=cfg.min_mutation_score)
        return self._validator

    @property
    def mutation_tester(self) -> Any:
        if self._mutation_tester is None and not self._mutation_unavailable:
            try:
                self._mutation_tester = self.registry.mutation_tester(self.runner)
            except ComponentError as exc:
                self._mutation_unavailable = True
                self._error(f"mutation tester unavailable: {exc}")
        return self._mutation_tester

    @property
    def calibrator(self) -> Any:
        """Offline calibrator (control + offline solvers) - kept for API compatibility."""
        return self._build_calibrators()[0]

    def _build_calibrators(self) -> Tuple[Any, Any]:
        """``(offline_calibrator, llm_calibrator_or_None)``.

        LLM solvers (ollama / openai / litellm) are expensive, so they only see the
        first ``llm_max_tasks`` tasks; every task gets the offline ladder.
        """
        if self._calibrators is None:
            cfg = self.config
            offline_specs = [s for s in cfg.solvers if not is_llm_solver(s)]
            llm_specs = [s for s in cfg.solvers if is_llm_solver(s)]
            offline = self.registry.solvers(offline_specs)
            llm = self.registry.solvers(llm_specs) if (llm_specs and cfg.llm_max_tasks > 0) else []
            if not offline and not llm:
                raise ComponentError(f"no usable solvers among {cfg.solvers}")
            base = self.registry.calibrator(self.runner, offline or llm, samples=cfg.samples)
            full = None
            if llm and offline:
                full = self.registry.calibrator(self.runner, offline + llm, role="calibrator:llm", samples=cfg.samples)
            elif llm:
                full = base
            self._calibrators = (base, full)
        return self._calibrators

    @property
    def contamination(self) -> Any:
        if self._contamination is None and not self._contamination_unavailable:
            if not self.config.contamination:
                self._contamination_unavailable = True
                return None
            try:
                self._contamination = self.registry.contamination_checker(
                    threshold=self.config.contamination_threshold)
            except ComponentError as exc:
                self._contamination_unavailable = True
                self._error(f"contamination checker unavailable: {exc}")
        return self._contamination

    # ------------------------------------------------------------- utilities

    def emit(self, kind: str, **data: Any) -> None:
        if self.on_event is None:
            return
        try:
            self.on_event(dict(type=kind, **data))
        except Exception as exc:  # noqa: BLE001 - a UI bug must never kill a run
            log.debug("event listener failed: %s", exc)

    def _error(self, msg: str) -> None:
        self.errors.append(msg)
        log.error(msg)

    def _task_event(self, task: Task, stage: str, **data: Any) -> None:
        """Per-task ``task`` event for live views (only built when a listener is attached)."""
        if self.on_event is None:
            return
        event = dict(type="task", stage=stage, task_id=task.task_id, title=task.title,
                     kind=getattr(task.kind, "value", task.kind),
                     language=getattr(task.language, "value", task.language),
                     origin=getattr(task.origin, "value", task.origin), parent_id=task.parent_id,
                     generator=task.source.get("generator"), **data)
        try:
            self.on_event(event)
        except Exception as exc:  # noqa: BLE001 - a UI bug must never kill a run
            log.debug("event listener failed: %s", exc)

    def _reject(self, task: Task, stage: str, reasons: Sequence[str]) -> None:
        self.rejected.append({
            "task_id": task.task_id, "stage": stage, "kind": getattr(task.kind, "value", task.kind),
            "origin": getattr(task.origin, "value", task.origin), "parent_id": task.parent_id,
            "generator": task.source.get("generator"), "title": task.title,
            "reasons": list(reasons) or ["unspecified"],
        })

    def _parallel(self, fn: Callable[[T], R], items: Sequence[T], stage: str,
                  ok: Optional[Callable[[R], bool]] = None,
                  on_item: Optional[Callable[[T, Optional[R]], None]] = None) -> List[Optional[R]]:
        """Run ``fn`` over ``items`` with a thread pool, preserving input order.

        ``fn`` is expected to handle its own errors; anything that still escapes is
        logged and yields ``None`` for that item. Emits ``progress`` events (about
        10 per second) so a terminal UI can animate. ``on_item(item, result)`` is
        called from this (the calling) thread as each item finishes, only when an
        event listener is attached.
        """
        total = len(items)
        results: List[Optional[R]] = [None] * total
        if not total:
            return results
        step = max(1, total // 10)
        start = time.perf_counter()
        workers = max(1, min(self.config.workers, total))
        done = good = 0
        self.emit("progress", stage=stage, done=0, total=total, ok=0, elapsed_s=0.0)
        pool = cf.ThreadPoolExecutor(max_workers=workers, thread_name_prefix=f"fb-{stage}")
        interrupted = False
        try:
            futures = {pool.submit(fn, item): i for i, item in enumerate(items)}
            pending = set(futures)
            while pending:
                finished, pending = cf.wait(pending, timeout=0.1, return_when=cf.FIRST_COMPLETED)
                for fut in sorted(finished, key=lambda f: futures[f]):
                    i = futures[fut]
                    try:
                        results[i] = fut.result()
                    except Exception as exc:  # noqa: BLE001 - never kill the run for one task
                        self._error(f"[{stage}] item {i} crashed: {_short(exc)}")
                    done += 1
                    if ok is not None and results[i] is not None:
                        try:
                            good += 1 if ok(results[i]) else 0  # type: ignore[arg-type]
                        except Exception:  # noqa: BLE001
                            pass
                    if on_item is not None and self.on_event is not None:
                        try:
                            on_item(items[i], results[i])
                        except Exception as exc:  # noqa: BLE001 - a progress hook never breaks a run
                            log.debug("[%s] on_item hook failed: %s", stage, exc)
                    if done % step == 0 or done == total:
                        log.info("[%s] %d/%d ok=%d (%.1fs)", stage, done, total, good, time.perf_counter() - start)
                self.emit("progress", stage=stage, done=done, total=total, ok=good,
                          elapsed_s=round(time.perf_counter() - start, 2))
        except KeyboardInterrupt:
            interrupted = True
            pool.shutdown(wait=False, cancel_futures=True)
            raise
        finally:
            if not interrupted:
                pool.shutdown(wait=True)
        return results

    def _apply_overrides(self, task: Task) -> Task:
        fio.ensure_task_id(task)
        if self.config.timeout_s:
            task.tests.timeout_s = int(self.config.timeout_s)
        return task

    # ----------------------------------------------------------------- stages

    def _generator_names(self) -> List[str]:
        names = list(dict.fromkeys(GENERATOR_ALIASES.get(g.lower(), g.lower()) if ":" not in g else g
                                   for g in self.config.generators))
        if self.config.git_repos and "git_miner" not in names:
            names.append("git_miner")
        if self.config.repo_paths and "repo_bug" not in names:
            names.append("repo_bug")
        return names

    def _generator_kwargs(self, name: str) -> Dict[str, Any]:
        cfg = self.config
        langs = list(cfg.languages) or None
        if name == "synthetic":
            return {"languages": langs, "n_bugs": max(1, int(getattr(cfg, "n_bugs", 1) or 1))}
        if name == "spec":
            return {"languages": langs}
        if name == "repo_feature":
            kw: Dict[str, Any] = {"templates": list(cfg.feature_templates) or None}
            if cfg.repo_paths:
                kw["repos"] = list(cfg.repo_paths)
            return kw
        if name == "repo_bug":
            return {"repo_paths": list(cfg.repo_paths) or None}
        if name == "git_miner":
            return {"repo_paths": list(cfg.git_repos) or None}
        return {}

    def _build_generators(self) -> List[Tuple[str, Any]]:
        gens: List[Tuple[str, Any]] = []
        for name in self._generator_names():
            try:
                gens.append((name, self.registry.generator(name, **self._generator_kwargs(name))))
            except ComponentError as exc:
                self._error(f"generator {name} unavailable: {exc}")
                self.registry._unavailable(f"generator:{name}", str(exc))
        return gens

    def generate(self) -> List[Task]:
        """Ask every generator for its share of ``n_tasks``; filter, dedupe, top up, cap."""
        cfg = self.config
        t0 = time.perf_counter()
        target = int(math.ceil(cfg.n_tasks * cfg.oversample))
        stats: Dict[str, Any] = {"requested": target, "per_generator": {}, "errors": []}
        gens = self._build_generators()
        if not gens or target == 0:
            stats.update(generated=0, kept=0, duration_s=round(time.perf_counter() - t0, 3))
            self.stages["generate"] = stats
            if not gens:
                self._error("no generators available")
            return []
        kinds, langs = set(cfg.kinds), set(cfg.languages)
        seen: set = set()
        buckets: Dict[str, List[Task]] = {name: [] for name, _ in gens}
        asked: Dict[str, int] = {name: 0 for name, _ in gens}
        gen_time: Dict[str, float] = {name: 0.0 for name, _ in gens}
        filtered = dupes = 0

        def pull(name: str, gen: Any, n: int) -> int:
            nonlocal filtered, dupes
            asked[name] = n
            g0 = time.perf_counter()
            try:
                produced = list(gen.generate(n, seed=cfg.seed) or [])
            except Exception as exc:  # noqa: BLE001
                msg = f"generator {name} crashed: {_short(exc)}"
                stats["errors"].append(msg)
                self._error(msg)
                log.debug("%s", traceback.format_exc())
                return 0
            finally:
                gen_time[name] += time.perf_counter() - g0
            added = 0
            for task in produced:
                try:
                    self._apply_overrides(task)
                except Exception as exc:  # noqa: BLE001
                    stats["errors"].append(f"{name}: malformed task skipped ({_short(exc)})")
                    continue
                if (kinds and task.kind.value not in kinds) or (langs and task.language.value not in langs):
                    filtered += 1
                    continue
                if task.task_id in seen:
                    dupes += 1
                    continue
                seen.add(task.task_id)
                task.source.setdefault("generator", name)
                task.source.setdefault("license", "unspecified")
                buckets[name].append(task)
                added += 1
            return added

        quota = max(1, math.ceil(target / len(gens)))
        for i, (name, gen) in enumerate(gens):
            got = pull(name, gen, quota)
            log.info("[generate] %s -> %d task(s)", name, got)
            self.emit("progress", stage="generate", done=i + 1, total=len(gens), ok=sum(map(len, buckets.values())),
                      detail=f"{name} {got}", elapsed_s=round(time.perf_counter() - t0, 2))
        # top-up rounds: re-ask generators that are still productive (generators are
        # deterministic per seed, so asking for more returns a superset)
        for _ in range(3):
            have = sum(len(b) for b in buckets.values())
            if have >= target:
                break
            productive = [(n, g) for n, g in gens if buckets[n] and len(buckets[n]) >= asked[n] * 0.5]
            if not productive:
                break
            deficit = target - have
            for name, gen in productive:
                before = len(buckets[name])
                pull(name, gen, asked[name] + deficit)
                if len(buckets[name]) == before:  # exhausted
                    asked[name] = 10 ** 9
        # round-robin across generators so the cap keeps a balanced mix
        tasks: List[Task] = []
        queues = [list(b) for b in buckets.values()]
        while len(tasks) < target and any(queues):
            for q in queues:
                if q and len(tasks) < target:
                    tasks.append(q.pop(0))
        kept_by_gen = Counter(str(t.source.get("generator")) for t in tasks)
        stats["per_generator"] = {n: kept_by_gen.get(n, 0) for n in buckets}
        stats["available_per_generator"] = {n: len(b) for n, b in buckets.items()}
        stats["generator_time_s"] = {n: round(v, 3) for n, v in gen_time.items()}
        stats.update(generated=sum(len(b) for b in buckets.values()) + filtered + dupes, filtered_out=filtered,
                     duplicates=dupes, kept=len(tasks), by_kind=dict(Counter(t.kind.value for t in tasks)),
                     by_language=dict(Counter(t.language.value for t in tasks)),
                     duration_s=round(time.perf_counter() - t0, 3))
        if len(tasks) < target:
            log.warning("[generate] only %d/%d tasks available from %s", len(tasks), target, [n for n, _ in gens])
        self.stages["generate"] = stats
        for task in tasks:
            self._task_event(task, "generate")
        return tasks

    @property
    def variant_validator(self) -> Any:
        """Proof gate for variants: same checks, optionally a smaller mutation budget
        (``variant_max_mutants``); the variation engine has already executed every variant once."""
        cfg = self.config
        if cfg.variant_max_mutants is None or cfg.variant_max_mutants == cfg.max_mutants:
            return self.validator
        if getattr(self, "_variant_validator", None) is None:
            self._variant_validator = self.registry.validator(
                self.runner, max_mutants=cfg.variant_max_mutants, reruns=cfg.reruns,
                min_mutation_score=cfg.min_mutation_score)
        return self._variant_validator

    def _validate_one_variant(self, task: Task) -> ValidationReport:
        return self._validate_one(task, validator=self.variant_validator)

    def _validate_one(self, task: Task, validator: Any = None) -> ValidationReport:
        try:
            report = (validator or self.validator).validate(task)
            if not isinstance(report, ValidationReport):
                raise TypeError(f"validator returned {type(report).__name__}, expected ValidationReport")
        except Exception as exc:  # noqa: BLE001
            return ValidationReport(task_id=task.task_id, reference_passes=False, original_fails=False, flaky=False,
                                    reasons=[f"validator crashed: {_short(exc)}"], valid=False)
        report.task_id = task.task_id
        report.reasons = list(report.reasons or [])
        if report.details is None:
            report.details = {}
        if (self.config.max_mutants > 0 and report.mutation_score is None and report.reference_passes
                and report.original_fails and not report.flaky and self.mutation_tester is not None):
            try:
                killed, total = self.mutation_tester.score(task, max_mutants=self.config.max_mutants)
                report.mutants_killed, report.mutants_total = int(killed), int(total)
                report.mutation_score = (killed / total) if total else None
            except Exception as exc:  # noqa: BLE001
                report.reasons.append(f"mutation testing crashed: {_short(exc)}")
        floor = self.config.min_mutation_score
        if floor > 0 and report.valid and report.mutation_score is not None and report.mutation_score < floor:
            report.valid = False
            report.reasons.append(f"weak tests: mutation score {report.mutation_score:.2f} < min {floor:.2f}")
        if not report.valid and not report.reasons:
            report.reasons.append("validator marked task invalid")
        return report

    def _record_validation(self, task: Task, report: ValidationReport) -> None:
        """Copy the proof facts that belong to the task record into ``task.metadata``."""
        task.metadata["validation"] = {
            "mutation_score": report.mutation_score, "mutants_killed": report.mutants_killed,
            "mutants_total": report.mutants_total,
        }
        f2p, p2p = _measured_lists(report)
        if f2p is not None:
            declared_f2p, declared_p2p = task.metadata.get("fail_to_pass"), task.metadata.get("pass_to_pass")
            if isinstance(declared_f2p, list) and sorted(map(str, declared_f2p)) != sorted(f2p):
                task.metadata["declared_fail_to_pass"] = declared_f2p
            if isinstance(declared_p2p, list) and sorted(map(str, declared_p2p)) != sorted(p2p or []):
                task.metadata["declared_pass_to_pass"] = declared_p2p
            task.metadata["fail_to_pass"] = f2p
            task.metadata["pass_to_pass"] = p2p or []

    def validate(self, tasks: Sequence[Task], stage: str = "validate") -> Tuple[List[Task], List[ValidationReport]]:
        """Validate tasks in parallel. Returns ``(valid_tasks, all_reports)``; invalid ones go to ``rejected``."""
        t0 = time.perf_counter()
        one = self._validate_one_variant if stage == "validate_variants" else self._validate_one

        def proved(task: Task, report: Optional[ValidationReport]) -> None:
            if report is None:
                self._task_event(task, stage, valid=False, reasons=["validation did not complete"])
                return
            f2p, p2p = _measured_lists(report)
            cert = (report.details or {}).get("certificate")
            self._task_event(task, stage, valid=bool(report.valid), reasons=list(report.reasons or [])[:6],
                             mutation_score=mutation_of(report), mutants_killed=report.mutants_killed,
                             mutants_total=report.mutants_total, flaky=bool(report.flaky),
                             fail_to_pass=len(f2p) if f2p is not None else None,
                             pass_to_pass=len(p2p) if p2p is not None else None,
                             certificate_sha256=cert.get("certificate_sha256") if isinstance(cert, dict) else None)

        results = self._parallel(one, list(tasks), stage, ok=lambda r: bool(r.valid), on_item=proved)
        valid: List[Task] = []
        reports: List[ValidationReport] = []
        reasons: Counter = Counter()
        for task, report in zip(tasks, results):
            if report is None:
                report = ValidationReport(task_id=task.task_id, reference_passes=False, original_fails=False,
                                          flaky=False, reasons=["validation did not complete"], valid=False)
            reports.append(report)
            if report.valid:
                self._record_validation(task, report)
                valid.append(task)
            else:
                reasons.update(_reason_key(r) for r in report.reasons)
                self._reject(task, stage, report.reasons)
        scores = [s for s in (mutation_of(r) for r in reports if r.valid) if s is not None]
        f2p = sum(len((r.details or {}).get("fail_to_pass") or []) for r in reports if r.valid)
        p2p = sum(len((r.details or {}).get("pass_to_pass") or []) for r in reports if r.valid)
        self.stages[stage] = {
            "input": len(tasks), "valid": len(valid), "invalid": len(tasks) - len(valid),
            "flaky": sum(bool(r.flaky) for r in reports),
            "reference_passes": sum(bool(r.reference_passes) for r in reports),
            "original_fails": sum(bool(r.original_fails) for r in reports),
            "mean_mutation_score": round(sum(scores) / len(scores), 4) if scores else None,
            "fail_to_pass_tests": f2p, "pass_to_pass_tests": p2p,
            "rejection_reasons": dict(reasons.most_common()),
            "duration_s": round(time.perf_counter() - t0, 3),
        }
        return valid, reports

    # ------------------------------------------------------------ amplification

    def _amplify_candidates(self, tasks: Sequence[Task], reports: Mapping[str, ValidationReport]) -> List[Task]:
        target = self.config.amplify_target
        weak = []
        for t in tasks:
            score = mutation_of(reports.get(t.task_id))
            rep = reports.get(t.task_id)
            if score is not None and rep is not None and rep.mutants_total and score < target:
                weak.append((score, t.task_id, t))
        weak.sort(key=lambda x: (x[0], x[1]))  # weakest first, deterministic
        chosen = [t for _, _, t in weak]
        if self.config.amplify_max_tasks:
            chosen = chosen[: self.config.amplify_max_tasks]
        return chosen

    def amplify(self, tasks: List[Task], reports: List[ValidationReport]) -> Tuple[List[Task], List[ValidationReport]]:
        """Mutation-guided test amplification for weak valid tasks, then re-validation.

        Returns ``(tasks, reports)`` with every successfully hardened task replaced
        by its amplified version (new content hash -> new task id) and its new
        report; both mutation scores are kept (``metadata["amplification"]`` and
        ``report.details["amplification"]``). Failed attempts keep the original.
        """
        cfg = self.config
        t0 = time.perf_counter()
        by_id = {r.task_id: r for r in reports}
        candidates = self._amplify_candidates(tasks, by_id) if cfg.amplify else []
        stats: Dict[str, Any] = {"target": cfg.amplify_target, "candidates": len(candidates), "hardened": 0,
                                 "failed": 0, "unchanged": 0}
        if not cfg.amplify:
            stats["skipped"] = "disabled in config"
        elif not candidates:
            stats["skipped"] = "no valid task below the target mutation score"
        amplifier = None
        if candidates:
            amplifier = self.registry.amplifier(self.runner, max_new_tests=cfg.amplify_max_new_tests,
                                                time_budget_s=cfg.amplify_time_budget_s,
                                                max_mutants=cfg.max_mutants)
            if amplifier is None:
                stats["skipped"] = "amplifier unavailable"
                candidates = []

        def one(task: Task) -> Dict[str, Any]:
            before = by_id[task.task_id]
            rec: Dict[str, Any] = {"task_id": task.task_id, "before": mutation_of(before),
                                   "mutants_before": [before.mutants_killed, before.mutants_total]}
            try:
                out = amplifier.amplify(task)
                new_task, info = (out if isinstance(out, tuple) else (out, {}))
                info = dict(info or {})
            except Exception as exc:  # noqa: BLE001
                rec.update(status="failed", reason=f"amplifier crashed: {_short(exc)}")
                return rec
            rec["amplifier_report"] = fio.to_jsonable(info)
            added = info.get("added_tests")
            n_added = len(added) if isinstance(added, (list, tuple)) else int(added or 0)
            if new_task is None or n_added == 0:
                rec.update(status="unchanged", reason=str(info.get("reason") or "no new killing tests found"))
                return rec
            new_task.task_id = ""
            new_task.parent_id = task.parent_id
            fio.ensure_task_id(new_task)
            if new_task.task_id == task.task_id:
                rec.update(status="unchanged", reason="amplified task has identical content")
                return rec
            new_report = self._validate_one(new_task)
            after = mutation_of(new_report)
            rec.update(new_task_id=new_task.task_id, after=after, added_tests=n_added,
                       mutants_after=[new_report.mutants_killed, new_report.mutants_total],
                       valid_after=bool(new_report.valid))
            if not new_report.valid:
                rec.update(status="failed", reason="amplified task failed re-validation: "
                           + "; ".join(new_report.reasons[:3]))
            elif after is not None and rec["before"] is not None and after < rec["before"]:
                rec.update(status="failed", reason=f"mutation score dropped {rec['before']:.2f} -> {after:.2f}")
            else:
                rec.update(status="hardened")
                rec["_task"], rec["_report"] = new_task, new_report
            return rec

        def amplified(task: Task, rec: Optional[Dict[str, Any]]) -> None:
            rec = rec or {}
            self._task_event(task, "amplify", status=rec.get("status") or "failed", before=rec.get("before"),
                             after=rec.get("after"), added_tests=rec.get("added_tests"),
                             new_task_id=rec.get("new_task_id"), reason=rec.get("reason"))

        results = self._parallel(one, candidates, "amplify", ok=lambda r: r.get("status") == "hardened",
                                 on_item=amplified) if candidates else []
        replace: Dict[str, Tuple[Task, ValidationReport]] = {}
        gains: List[float] = []
        for task, rec in zip(candidates, results):
            rec = rec or {"task_id": task.task_id, "status": "failed", "reason": "amplification did not complete"}
            status = rec.get("status")
            stats[{"hardened": "hardened", "unchanged": "unchanged"}.get(status, "failed")] += 1
            if status == "hardened":
                new_task, new_report = rec.pop("_task"), rec.pop("_report")
                block = {
                    "before": rec.get("before"), "after": rec.get("after"),
                    "mutants_before": rec.get("mutants_before"), "mutants_after": rec.get("mutants_after"),
                    "added_tests": rec.get("amplifier_report", {}).get("added_tests", rec.get("added_tests")),
                    "file": rec.get("amplifier_report", {}).get("file"),
                    "from_task_id": task.task_id,
                }
                new_task.metadata["amplification"] = fio.to_jsonable(block)
                new_report.details = dict(new_report.details or {})
                new_report.details["amplification"] = fio.to_jsonable(dict(block, report=rec.get("amplifier_report")))
                self._record_validation(new_task, new_report)
                replace[task.task_id] = (new_task, new_report)
                if rec.get("after") is not None and rec.get("before") is not None:
                    gains.append(rec["after"] - rec["before"])
            self.amplification_log.append(fio.to_jsonable(rec))
        out_tasks: List[Task] = []
        out_reports: List[ValidationReport] = []
        for t in tasks:
            if t.task_id in replace:
                out_tasks.append(replace[t.task_id][0])
            else:
                out_tasks.append(t)
        for r in reports:
            if r.task_id in replace:
                out_reports.append(replace[r.task_id][1])
            else:
                out_reports.append(r)
        stats.update(
            mean_gain=round(sum(gains) / len(gains), 4) if gains else None,
            records=[{k: v for k, v in rec.items() if k in ("task_id", "new_task_id", "status", "before", "after",
                                                             "added_tests", "reason")}
                     for rec in self.amplification_log],
            duration_s=round(time.perf_counter() - t0, 3),
        )
        self.stages["amplify"] = stats
        return out_tasks, out_reports

    # --------------------------------------------------------------- variation

    def _variant_seed(self, task: Task) -> int:
        return (int(hashlib.sha1(task.task_id.encode()).hexdigest()[:8], 16) ^ self.config.seed) & 0x7FFFFFFF

    def vary(self, tasks: Sequence[Task]) -> List[Task]:
        """``k`` variants per task via the variation engine (errors per task are tolerated)."""
        t0 = time.perf_counter()
        k = self.config.variants_per_task
        stats: Dict[str, Any] = {"input": len(tasks), "k": k, "errors": 0}
        if k <= 0 or not tasks:
            stats.update(variants=0, duration_s=0.0, skipped="variants_per_task = 0" if k <= 0 else "no valid parents")
            self.stages["vary"] = stats
            return []
        engine = self.registry.variation_engine(self.config.variators or None,
                                                tiers=tuple(self.config.variation_tiers))
        parent_ids = {t.task_id for t in tasks}
        seen: set = set(parent_ids)
        variators: Counter = Counter()
        tiers: Counter = Counter()

        def one(task: Task) -> List[Task]:
            return list(engine.expand(task, k=k, seed=self._variant_seed(task)) or [])

        out: List[Task] = []
        results = self._parallel(one, list(tasks), "vary", ok=lambda r: bool(r))
        for task, children in zip(tasks, results):
            if children is None:
                stats["errors"] += 1
                continue
            for child in children[:k]:
                try:
                    child.origin = Origin.VARIANT
                    child.parent_id = child.parent_id or task.task_id
                    child.difficulty = None
                    if not child.task_id or child.task_id == task.task_id:
                        child.task_id = ""
                    self._apply_overrides(child)
                    child.metadata.pop("amplification", None)  # belongs to the parent's record
                    child.metadata.pop("validation", None)
                    if task.metadata.get("amplification"):
                        child.metadata["amplified_parent"] = True
                    child.metadata["family_id"] = task.metadata.get("family_id") or task.task_id
                    tier = tier_of(child)
                    if tier and f"tier:{tier}" not in child.tags:
                        child.tags.append(f"tier:{tier}")
                    child.source.setdefault("license", task.source.get("license", "unspecified"))
                except Exception as exc:  # noqa: BLE001
                    stats["errors"] += 1
                    self._error(f"[vary] malformed variant of {task.task_id}: {_short(exc)}")
                    continue
                if child.task_id in seen:
                    continue
                seen.add(child.task_id)
                var = child.metadata.get("variation") if isinstance(child.metadata.get("variation"), dict) else {}
                variators[str(var.get("variator") or child.source.get("variator")
                              or child.metadata.get("variator") or "unknown")] += 1
                tiers[tier_of(child) or "untiered"] += 1
                out.append(child)
                self._task_event(child, "vary", variator=str(var.get("variator") or child.source.get("variator")
                                                             or "unknown"), tier=tier_of(child))
        stats.update(variants=len(out), by_variator=dict(sorted(variators.items())), by_tier=dict(sorted(tiers.items())),
                     duration_s=round(time.perf_counter() - t0, 3))
        self.stages["vary"] = stats
        return out

    # ------------------------------------------------------------- calibration

    def _control_violations(self, result: CalibrationResult) -> List[str]:
        """Harness sanity: the null solver must never pass, the reference must always pass."""
        problems = []
        for a in result.attempts:
            base = str(a.solver).split(":", 1)[0].lower()
            if base == "null" and a.passed:
                problems.append("control violated: null solver passed (task is trivially solvable)")
            if base == "reference" and not a.passed:
                problems.append("control violated: reference solver failed in calibration ("
                                + str(a.error or "tests failed")[:120] + ")")
        return sorted(set(problems))

    def _calibrate_one(self, item: Tuple[Task, bool]) -> Tuple[Optional[CalibrationResult], Optional[str]]:
        task, use_llm = item
        base, full = self._build_calibrators()
        cal = full if (use_llm and full is not None) else base
        try:
            result = cal.calibrate(task)
            if not isinstance(result, CalibrationResult):
                raise TypeError(f"calibrator returned {type(result).__name__}, expected CalibrationResult")
        except Exception as exc:  # noqa: BLE001
            return None, f"calibration crashed: {_short(exc)}"
        result.task_id = task.task_id
        if result.details is None:
            result.details = {}
        result.details.setdefault("solver_set", sorted({a.solver for a in result.attempts}))
        if self.config.llm_solvers() and not use_llm:
            result.details["llm_skipped"] = f"llm_max_tasks={self.config.llm_max_tasks}"
        checker = self.contamination
        if checker is not None:
            try:
                result.contamination_score = max(float(result.contamination_score or 0.0), float(checker.score(task)))
                nearest = getattr(checker, "nearest", None)
                if callable(nearest) and "contamination_match" not in result.details:
                    result.details["contamination_match"] = fio.to_jsonable(nearest(task))
            except Exception as exc:  # noqa: BLE001
                log.warning("[calibrate] contamination check failed for %s: %s", task.task_id, _short(exc))
        result.contaminated = bool(result.contaminated) or (
            result.contamination_score >= self.config.contamination_threshold)
        return result, None

    def _llm_selection(self, tasks: Sequence[Task]) -> List[str]:
        """Ids of the tasks the LLM solvers may attempt: first ``llm_max_tasks`` base tasks, then variants."""
        if not self.config.llm_solvers() or self.config.llm_max_tasks <= 0:
            return []
        ordered = [t for t in tasks if t.origin != Origin.VARIANT] + [t for t in tasks if t.origin == Origin.VARIANT]
        return [t.task_id for t in ordered[: self.config.llm_max_tasks]]

    def calibrate(self, tasks: Sequence[Task]) -> Tuple[List[Task], List[CalibrationResult]]:
        """Run the solver ladder + contamination check + control gate. Returns ``(kept_tasks, results)``.

        Tasks whose calibration crashes are kept with ``difficulty=None`` (tag
        ``uncalibrated``); contaminated tasks are dropped when ``drop_contaminated``;
        tasks that violate a control (null passes / reference fails) are dropped.
        """
        t0 = time.perf_counter()
        stats: Dict[str, Any] = {"input": len(tasks), "samples": self.config.samples}
        if not tasks:
            stats.update(calibrated=0, duration_s=0.0)
            self.stages["calibrate"] = stats
            return [], []
        self._build_calibrators()  # build once up front (raises ComponentError if nothing usable)
        _ = self.contamination
        self.llm_task_ids = self._llm_selection(tasks)
        llm_ids = set(self.llm_task_ids)
        items = [(t, t.task_id in llm_ids) for t in tasks]
        def calibrated(item: Tuple[Task, bool], pair: Optional[Tuple[Optional[CalibrationResult], Optional[str]]]) -> None:
            result, err = pair if pair is not None else (None, "calibration did not complete")
            if result is None:
                self._task_event(item[0], "calibrate", ok=False, error=err)
                return
            problems = self._control_violations(result)
            self._task_event(item[0], "calibrate", ok=not problems, problems=problems,
                             difficulty=getattr(result.difficulty, "value", result.difficulty),
                             pass_rate=result.pass_rate, contaminated=bool(result.contaminated),
                             solvers={str(a.solver): bool(a.passed) for a in result.attempts})

        results = self._parallel(self._calibrate_one, items, "calibrate", ok=lambda r: r[0] is not None,
                                 on_item=calibrated)
        kept: List[Task] = []
        calibrations: List[CalibrationResult] = []
        failures = contaminated = violations = 0
        for task, pair in zip(tasks, results):
            result, err = pair if pair is not None else (None, "calibration did not complete")
            if result is None:
                failures += 1
                task.difficulty = None
                if "uncalibrated" not in task.tags:
                    task.tags.append("uncalibrated")
                task.metadata["calibration"] = {"status": "failed"}
                self._error(f"[calibrate] {task.task_id}: {err}")
                kept.append(task)
                continue
            calibrations.append(result)
            problems = self._control_violations(result)
            if problems:
                violations += 1
                result.details["control_violations"] = problems
                self._reject(task, "calibrate", problems)
                continue
            task.difficulty = result.difficulty
            per_solver: Dict[str, List[bool]] = {}
            for a in result.attempts:
                per_solver.setdefault(a.solver, []).append(bool(a.passed))
            task.metadata["calibration"] = {
                "pass_rate": result.pass_rate,
                "solvers": {name: (all(v) if len(v) == 1 else round(sum(v) / len(v), 4))
                            for name, v in sorted(per_solver.items())},
                "contamination_score": round(float(result.contamination_score or 0.0), 4),
            }
            if result.contaminated:
                contaminated += 1
                if "contaminated" not in task.tags:
                    task.tags.append("contaminated")
                if self.config.drop_contaminated:
                    self._reject(task, "contamination", [
                        f"contamination score {result.contamination_score:.2f} >= {self.config.contamination_threshold:.2f}"])
                    continue
            kept.append(task)
        solver_stats: Dict[str, Dict[str, int]] = {}
        for c in calibrations:
            for a in c.attempts:
                s = solver_stats.setdefault(a.solver, {"attempts": 0, "passed": 0})
                s["attempts"] += 1
                s["passed"] += int(bool(a.passed))
        stats.update(
            calibrated=len(calibrations), failures=failures, contaminated=contaminated,
            control_violations=violations, kept=len(kept), llm_tasks=list(self.llm_task_ids),
            by_difficulty=dict(sorted(Counter(c.difficulty.value for c in calibrations).items())),
            mean_pass_rate=round(sum(c.pass_rate for c in calibrations) / len(calibrations), 4) if calibrations else None,
            solvers=dict(sorted(solver_stats.items())),
            duration_s=round(time.perf_counter() - t0, 3),
        )
        self.stages["calibrate"] = stats
        return kept, calibrations

    # ----------------------------------------------------------------- analysis

    def analyse(self, tasks: List[Task], reports: List[ValidationReport],
                calibrations: List[CalibrationResult]) -> Dict[str, Any]:
        """Optional post-passes: IRT, memorisation probe, report card, diversity.

        Each one is looked up through the registry; a missing module is recorded
        as ``unavailable`` and a crash as ``error`` - neither stops the run.
        """
        cfg = self.config
        t0 = time.perf_counter()
        status: Dict[str, str] = {}
        out: Dict[str, Any] = {}
        plan = [("irt", cfg.irt and bool(calibrations)), ("memorization", cfg.memorization and bool(calibrations)),
                ("diversity", cfg.diversity and bool(tasks)), ("report_card", cfg.report_card)]
        for i, (name, enabled) in enumerate(plan):
            self.emit("progress", stage="analyse", done=i, total=len(plan), ok=len(out), detail=name,
                      elapsed_s=round(time.perf_counter() - t0, 2))
            if not enabled:
                status[name] = "skipped"
                continue
            fn = self.registry.analysis(name)
            if fn is None:
                status[name] = "unavailable"
                continue
            p0 = time.perf_counter()
            try:
                if name == "irt":
                    res = call_with_supported(fn, calibrations)
                elif name == "memorization":
                    res = call_with_supported(fn, tasks, calibrations)
                elif name == "report_card":
                    res = call_with_supported(fn, tasks, reports, calibrations, irt=out.get("irt"),
                                              memorization=out.get("memorization"), diversity=out.get("diversity"))
                else:
                    res = call_with_supported(fn, tasks)
                out[name] = fio.to_jsonable(res)
                status[name] = "ok"
            except Exception as exc:  # noqa: BLE001
                status[name] = f"error: {_short(exc)}"
                self._error(f"[analyse] {name} crashed: {_short(exc)}")
                log.debug("%s", traceback.format_exc())
            status[f"{name}_s"] = f"{time.perf_counter() - p0:.2f}"
        self.emit("progress", stage="analyse", done=len(plan), total=len(plan), ok=len(out),
                  elapsed_s=round(time.perf_counter() - t0, 2))
        self._attach_analysis(out, calibrations)
        self.analysis = out
        self.stages["analyse"] = {"status": {k: v for k, v in status.items() if not k.endswith("_s")},
                                  "timings_s": {k[:-2]: float(v) for k, v in status.items() if k.endswith("_s")},
                                  "duration_s": round(time.perf_counter() - t0, 3)}
        return out

    @staticmethod
    def _attach_analysis(out: Dict[str, Any], calibrations: List[CalibrationResult]) -> None:
        """Copy per-task analysis values into ``CalibrationResult.details``."""
        by_id = {c.task_id: c for c in calibrations}
        irt = out.get("irt")
        if isinstance(irt, dict):
            diff = irt.get("task_difficulty") or {}
            if isinstance(diff, dict):
                for tid, value in diff.items():
                    if tid in by_id:
                        by_id[tid].details["irt_difficulty"] = value
        mem = out.get("memorization")
        if isinstance(mem, dict):
            for key in ("per_task", "tasks", "flags", "by_task"):
                per = mem.get(key)
                if isinstance(per, dict):
                    for tid, value in per.items():
                        if tid in by_id:
                            by_id[tid].details["robustness"] = value
                    break
                if isinstance(per, list):
                    for row in per:
                        if isinstance(row, dict):
                            tid = row.get("task_id") or row.get("variant_id") or row.get("parent_id")
                            if tid in by_id:
                                by_id[tid].details.setdefault("robustness", []).append(row)
                    break

    # --------------------------------------------------------------- finalise

    def finalize(self, tasks: List[Task]) -> List[Task]:
        """Family ids, tier tags, volatile-key guard and the deterministic export order."""
        family: Dict[str, str] = {}
        for t in tasks:
            if t.origin != Origin.VARIANT:
                family[t.task_id] = str(t.metadata.get("family_id") or t.task_id)
        for t in tasks:
            if t.origin != Origin.VARIANT:
                t.metadata["family_id"] = family[t.task_id]
            else:
                fam = family.get(t.parent_id or "") or t.metadata.get("family_id") or t.parent_id or t.task_id
                t.metadata["family_id"] = fam
                tier = tier_of(t)
                if tier and f"tier:{tier}" not in t.tags:
                    t.tags.append(f"tier:{tier}")
            self.scrubbed_keys += scrub_volatile(t.metadata)

        def key(t: Task) -> Tuple[str, int, int, str]:
            is_var = 1 if t.origin == Origin.VARIANT else 0
            return (str(t.metadata.get("family_id") or t.task_id), is_var, TIER_ORDER.get(tier_of(t) or "", 9),
                    t.task_id)

        return sorted(tasks, key=key)

    def export(self, tasks: List[Task], reports: List[ValidationReport],
               calibrations: List[CalibrationResult], out_dir: str,
               run_meta: Optional[Dict[str, Any]] = None, extras: Optional[Dict[str, Any]] = None) -> Any:
        """Real exporter if available; falls back to the built-in one if it is missing or crashes."""
        t0 = time.perf_counter()
        stats: Dict[str, Any] = {"tasks": len(tasks), "reports": len(reports), "calibrations": len(calibrations)}
        try:
            exporter = self.registry.exporter()
        except ComponentError as exc:
            self._error(f"exporter unavailable: {exc}")
            exporter = fallback_export_dataset
        kwargs = {"run_meta": run_meta or {}, "extras": extras or {}, "rejected": self.rejected,
                  "contamination_threshold": self.config.contamination_threshold}
        try:
            result = call_with_supported(exporter, tasks, reports, calibrations, out_dir, **kwargs)
        except Exception as exc:  # noqa: BLE001
            if exporter is fallback_export_dataset:
                raise
            self._error(f"exporter crashed ({_short(exc)}); writing built-in export instead")
            log.debug("%s", traceback.format_exc())
            result = fallback_export_dataset(tasks, reports, calibrations, out_dir)
            self.registry.components["exporter"] += " -> crashed, used fallback"
        stats["duration_s"] = round(time.perf_counter() - t0, 3)
        self.stages["export"] = stats
        return result

    # -------------------------------------------------------------------- run

    def _run_meta(self, out: Path) -> Dict[str, Any]:
        cfg = self.config
        return {
            "run_id": out.name, "profile": cfg.profile or None, "seed": cfg.seed, "n_tasks": cfg.n_tasks,
            "generators": list(cfg.generators), "solvers": list(cfg.solvers), "samples": cfg.samples,
            "variants_per_task": cfg.variants_per_task, "variation_tiers": list(cfg.variation_tiers),
            "max_mutants": cfg.max_mutants, "reruns": cfg.reruns, "amplify": cfg.amplify,
            "amplify_target": cfg.amplify_target, "contamination_threshold": cfg.contamination_threshold,
            "runner": self.registry.components.get("runner", cfg.runner),
            "forgebench_version": _package_version(), "python": platform.python_version(),
            "code_fingerprint": code_fingerprint(),
        }

    def run(self) -> Path:
        """Run every stage and return the run folder."""
        cfg = self.config
        out = Path(cfg.resolved_out_dir())
        (out / STAGES_DIR).mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(out / LOG_NAME, mode="w", encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root_logger = logging.getLogger("forgebench")
        root_logger.addHandler(handler)
        if root_logger.level == logging.NOTSET or root_logger.level > logging.INFO:
            root_logger.setLevel(logging.INFO)
        started, t0 = _now_iso(), time.perf_counter()
        status = "failed"
        counts: Dict[str, int] = {}
        reports: List[ValidationReport] = []
        calibrations: List[CalibrationResult] = []
        final: List[Task] = []
        log.info("ForgeBench run -> %s (profile=%s, n=%d, seed=%d, workers=%d)", out, cfg.profile or "-",
                 cfg.n_tasks, cfg.seed, cfg.workers)
        self.emit("run_start", out_dir=str(out), config=cfg.to_dict())
        try:
            base = self._stage("generate", self.generate, default=[])
            fio.save_tasks(out / STAGES_DIR / "generated.jsonl", base)
            counts["generated"] = len(base)

            valid_base, base_reports = self._stage("validate", lambda: self.validate(base, "validate"),
                                                   default=([], []))
            counts["valid_base"] = len(valid_base)

            valid_base, base_reports = self._stage("amplify", lambda: self.amplify(valid_base, base_reports),
                                                   default=(valid_base, base_reports))
            reports.extend(base_reports)
            fio.write_jsonl(out / STAGES_DIR / "amplified.jsonl", self.amplification_log)
            counts["amplified"] = int(self.stages.get("amplify", {}).get("hardened", 0) or 0)

            variants = self._stage("vary", lambda: self.vary(valid_base), default=[])
            fio.save_tasks(out / STAGES_DIR / "variants.jsonl", variants)
            counts["variants"] = len(variants)

            if variants and cfg.validate_variants:
                valid_variants, var_reports = self._stage(
                    "validate_variants", lambda: self.validate(variants, "validate_variants"), default=([], []))
                reports.extend(var_reports)
            else:
                valid_variants = variants
            counts["valid_variants"] = len(valid_variants)

            pool = valid_base + valid_variants
            if cfg.calibrate:
                final, calibrations = self._stage("calibrate", lambda: self.calibrate(pool), default=(pool, []))
            else:
                final = pool
            counts["calibrated"] = len(calibrations)
            counts["contaminated"] = sum(bool(c.contaminated) for c in calibrations)
            counts["control_violations"] = int(self.stages.get("calibrate", {}).get("control_violations", 0) or 0)

            final = self.finalize(final)
            self._stage("analyse", lambda: self.analyse(final, reports, calibrations), default={})
            for name, payload in self.analysis.items():
                if name in ANALYSIS_FILES:
                    fio.write_json(out / ANALYSIS_FILES[name], payload)

            self.final_tasks = final
            extras = {
                "stages": self.stages, "funnel_counts": dict(counts), "analysis": self.analysis,
                "components": self.registry.status(), "llm_task_ids": list(self.llm_task_ids),
                "amplification_log": self.amplification_log,
                "determinism_guard": {"sorted": True, "volatile_keys_removed": self.scrubbed_keys},
            }
            self.summary = self._stage("export", lambda: self.export(final, reports, calibrations, str(out),
                                                                     run_meta=self._run_meta(out), extras=extras),
                                       default=None) or {}
            if self.stages.get("export", {}).get("crashed"):
                raise RuntimeError(f"export failed: {self.stages['export']['crashed']}")
            counts["exported"] = len(final)
            status = "completed"
        except KeyboardInterrupt:
            status = "interrupted"
            self._error("run interrupted by user")
            raise
        except Exception as exc:  # noqa: BLE001
            self._error(f"run failed: {_short(exc)}")
            log.error("%s", traceback.format_exc())
            raise
        finally:
            try:
                fio.write_jsonl(out / STAGES_DIR / "rejected.jsonl", self.rejected)
                self.manifest = self._manifest(out, status, started, time.perf_counter() - t0, counts, final)
                fio.write_json(out / MANIFEST_NAME, self.manifest)
                if status == "completed" and cfg.evidence:
                    self._write_evidence(out)
                    self.manifest["files"] = self._file_hashes(out)
                    fio.write_json(out / MANIFEST_NAME, self.manifest)
                log.info("run %s in %.1fs: %s", status, time.perf_counter() - t0, counts)
            finally:
                root_logger.removeHandler(handler)
                handler.close()
                self.emit("run_end", status=status, out_dir=str(out), counts=dict(counts),
                          duration_s=round(time.perf_counter() - t0, 3),
                          tasks_sha256=((self.manifest or {}).get("determinism") or {}).get("tasks_sha256"))
        return out

    def _write_evidence(self, out: Path) -> None:
        t0 = time.perf_counter()
        fn = self.registry.analysis("evidence")
        if fn is None:
            return
        try:
            fn(out)
        except Exception as exc:  # noqa: BLE001
            self._error(f"EVIDENCE.md failed: {_short(exc)}")
            log.debug("%s", traceback.format_exc())
        self.stages.setdefault("export", {})["evidence_s"] = round(time.perf_counter() - t0, 3)

    def _stage(self, name: str, fn: Callable[[], Any], default: Any) -> Any:
        """Run a whole stage; if it raises, record it and continue with ``default``."""
        log.info("== stage: %s", name)
        self.emit("stage_start", stage=name)
        t0 = time.perf_counter()
        status = "crashed"
        try:
            result = fn()
            status = "skipped" if self.stages.get(name, {}).get("skipped") else "ok"
            return result
        except KeyboardInterrupt:
            status = "interrupted"
            raise
        except Exception as exc:  # noqa: BLE001
            self._error(f"stage {name} crashed: {_short(exc)}")
            log.debug("%s", traceback.format_exc())
            self.stages.setdefault(name, {})["crashed"] = _short(exc)
            return default
        finally:
            self.emit("stage_end", stage=name, status=status, stats=dict(self.stages.get(name, {})),
                      duration_s=round(time.perf_counter() - t0, 3))

    @staticmethod
    def _file_hashes(out: Path) -> Dict[str, Dict[str, Any]]:
        files = {}
        for name in ("tasks.jsonl", "validation.jsonl", "calibration.jsonl", "summary.json", "swebench_format.jsonl",
                     "datacard.md", "EVIDENCE.md", *ANALYSIS_FILES.values(),
                     f"{STAGES_DIR}/generated.jsonl", f"{STAGES_DIR}/amplified.jsonl",
                     f"{STAGES_DIR}/variants.jsonl", f"{STAGES_DIR}/rejected.jsonl"):
            digest = fio.file_sha256(out / name)
            if digest:
                files[name] = {"sha256": digest, "bytes": (out / name).stat().st_size}
        return files

    def _manifest(self, out: Path, status: str, started: str, duration: float,
                  counts: Dict[str, int], final: List[Task]) -> Dict[str, Any]:
        files = self._file_hashes(out)
        comp_status = self.registry.status()
        fallbacks = sorted(role for role, state in comp_status.items() if state == "fallback")
        unavailable = sorted(role for role, state in comp_status.items() if state == "unavailable")
        tasks_sha = files.get("tasks.jsonl", {}).get("sha256")
        return {
            "manifest_version": 2,
            "run_id": out.name,
            "status": status,
            "started_at": started,
            "finished_at": _now_iso(),
            "duration_s": round(duration, 3),
            "config": self.config.to_dict(),
            "counts": counts,
            "timings_s": {name: self.stages[name].get("duration_s") for name in STAGE_ORDER if name in self.stages},
            "dataset": {
                "by_kind": dict(Counter(t.kind.value for t in final)),
                "by_language": dict(Counter(t.language.value for t in final)),
                "by_origin": dict(Counter(t.origin.value for t in final)),
                "by_difficulty": dict(Counter((t.difficulty.value if t.difficulty else "uncalibrated") for t in final)),
            },
            "stages": self.stages,
            "components": dict(sorted(self.registry.components.items())),
            "component_status": comp_status,
            "component_counts": self.registry.status_counts(),
            "fallbacks_used": fallbacks,
            "unavailable": unavailable,
            "llm_task_ids": list(self.llm_task_ids),
            "warnings": list(self.registry.warnings),
            "errors": list(self.errors),
            "rejected": len(self.rejected),
            "determinism": {
                "seed": self.config.seed,
                "tasks_sha256": tasks_sha,
                "code_fingerprint": code_fingerprint(),
                "volatile_keys_removed": self.scrubbed_keys,
            },
            "provenance": {
                "forgebench_version": _package_version(),
                "code_sha256": code_fingerprint(),
                "python": platform.python_version(),
                "implementation": platform.python_implementation(),
                "platform": platform.platform(terse=True),
                "seed": self.config.seed,
                "generated_tasks_sha256": files.get(f"{STAGES_DIR}/generated.jsonl", {}).get("sha256"),
                "files": files,
            },
            "files": files,
        }


def run_pipeline(config: Optional[PipelineConfig] = None, **overrides: Any) -> Path:
    """Convenience wrapper: ``run_pipeline(n_tasks=5, out_dir="out/runs/x")``."""
    cfg = config or PipelineConfig()
    if overrides:
        cfg.update(overrides)
    return Pipeline(cfg).run()
