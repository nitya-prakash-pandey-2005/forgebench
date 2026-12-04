"""The ForgeBench proof gate: ``Validator(runner).validate(task) -> ValidationReport``.

Every task must *prove* it is a fair, reliable grading instrument before it
enters a dataset. The validator runs the task's hidden tests in the sandbox and
fills ``ValidationReport`` (same field meaning as the registry's
``FallbackValidator``) plus ``report.details`` (SPEC section 4):

=====================  =====================================================  ======
check                  meaning                                                gate
=====================  =====================================================  ======
reference_passes       workspace + reference passes every hidden test in      yes
                       ``reruns`` independent sandbox runs
not_flaky              identical per-test outcomes across the reruns and the   yes
                       stress reruns (reverse / shuffled order, in-process)
original_fails         the untouched workspace fails the hidden tests          yes
fail_to_pass           >= 1 test fails before and passes after the reference   yes*
declared_lists         metadata ``fail_to_pass`` / ``pass_to_pass`` agree      no
                       with the measured lists
ac_coverage            every requirement (``AC1: ...``) maps via               yes**
                       ``metadata.ac_to_tests`` to a FAIL_TO_PASS or
                       PASS_TO_PASS test; orphan tests are reported
mutation               mutation score >= ``min_mutation_score``                yes***
stub_probe             the reference with its changed functions replaced by    yes
                       ``raise NotImplementedError`` fails the tests
shortcut_probe         trivial bodies (``return None`` / type default) do not  no
                       pass the tests (information: weak-test signal)
leakage                no fix lines / hidden test names or asserts in the      yes
                       prompt, no hidden tests or VCS folders in the workspace
=====================  =====================================================  ======

``*`` only when per-test outcomes are available (pytest / node:test commands).
``**`` only when the task declares requirements. ``***`` only when
``min_mutation_score > 0`` and at least one mutant was evaluated.

Cost model: the reference reruns and the original run are independent sandbox
runs executed concurrently; stress reruns, stub probes and every mutant then
share ONE in-process pytest harness run (``VariantExecutor``), so validating a
task costs roughly ``reruns + 2`` interpreter start-ups.

``details["certificate"]`` is deterministic (content hashes, verdicts, runner
description, sandbox interpreter versions; no wall-clock values) and can be
re-checked with :func:`forgebench.validate.certificate.verify`.
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Sequence, Tuple

from forgebench.models import RunResult, Task, ValidationReport
from forgebench.sandbox import results as sres
from forgebench.validate import common, jssource, leakage, pysource
from forgebench.validate.executor import Variant, VariantResult
from forgebench.validate.mutation import MutationResult, MutationTester

__all__ = ["Validator", "CERT_SCHEME", "make_certificate", "certificate_digest", "requirement_ids"]

CERT_SCHEME = "forgebench-certificate/v1"
STRESS_ORDERS = ("reverse", "shuffle:1", "shuffle:2", "normal")
_AC_RE = re.compile(r"^\s*\[?((?:AC|R|REQ)[-_ ]?\d+[a-z]?)\]?\s*[:.)\-]", re.I)
_TIMING_RE = re.compile(r"\s*\bin\s+[\d.]+\s*m?s\b.*$")


# ----------------------------------------------------------------------------- helpers

def requirement_ids(requirements: Sequence[Any]) -> List[str]:
    """``["AC1: ...", "AC2: ..."]`` -> ``["AC1", "AC2"]`` (positional ``AC<n>`` when unlabelled)."""
    out: List[str] = []
    for i, req in enumerate(requirements or [], start=1):
        if isinstance(req, dict):
            rid = str(req.get("id") or f"AC{i}")
        else:
            m = _AC_RE.match(str(req))
            rid = m.group(1).replace(" ", "").replace("_", "").replace("-", "").upper() if m else f"AC{i}"
        out.append(rid)
    return out


def _norm_ac(key: str) -> str:
    return re.sub(r"[\s_\-]", "", str(key)).upper()


def certificate_digest(cert: Dict[str, Any]) -> str:
    body = {k: v for k, v in cert.items() if k != "certificate_sha256"}
    return common.sha256_text(json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")))


def make_certificate(task: Task, verdicts: Dict[str, Any], runner: Any, params: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministic validity certificate (content hashes + verdicts + environment)."""
    js = common.is_js(task)
    runtime = common.runtime_info(runner, need_node=js)
    cert: Dict[str, Any] = {
        "scheme": CERT_SCHEME,
        "task_id": task.task_id,
        "workspace_sha256": common.sha256_text(common.canonical_files(task.workspace)),
        "reference_sha256": common.sha256_text(common.canonical_files(task.reference_solution)),
        "tests_sha256": common.sha256_text(common.canonical_files(task.tests.files)),
        "command": [str(c) for c in task.tests.command],
        "framework": common.framework_of(task),
        "verdicts": verdicts,
        "runner": common.runner_label(runner),
        "python_version": runtime.get("python", "unknown"),
        # only the interpreters this task needs: the per-runner cache may also hold others
        "runtime": {k: runtime[k] for k in sorted(runtime)
                    if k in (("node", "platform") if js else ("python", "implementation", "platform", "pytest"))},
        "params": params,
    }
    cert["certificate_sha256"] = certificate_digest(cert)
    return cert


class _Obs:
    """One observed execution of the hidden tests (sandbox run or harness variant)."""

    def __init__(self, passed: bool, outcomes: Dict[str, str], duration_s: float, text: str, source: str) -> None:
        self.passed, self.outcomes, self.duration_s, self.text, self.source = passed, outcomes, duration_s, text, source

    @classmethod
    def of_run(cls, run: RunResult, fw: str) -> "_Obs":
        return cls(bool(run.passed), sres.test_results(run, fw), float(run.duration_s),
                   (run.stdout or "") + "\n" + (run.stderr or ""), sres.outcome_source(run))

    @classmethod
    def of_variant(cls, r: Optional[VariantResult], known: Dict[str, str]) -> Optional["_Obs"]:
        """Harness result -> observation; ``known`` = test ids of a sandbox run of the same suite.

        The harness reports every non-passing test plus a pass count; the full map is
        rebuilt over ``known`` and must reproduce that count, else None (not trusted).
        """
        if r is None or r.status != "ok":
            return None
        if r.outcomes is not None:
            return cls(r.passed, dict(r.outcomes), float(r.duration_s), r.tail or "", "harness")
        if r.npass is None:
            return None
        file_errors = {k for k in r.bad if "::" not in k}
        out: Dict[str, str] = {}
        for t in known:
            if t in r.bad:
                out[t] = r.bad[t]
            elif file_errors and (t.split("::")[0] in file_errors or not any(
                    t.startswith(f + "::") for f in file_errors if f.endswith((".py", ".js")))
                    and any(not f.endswith((".py", ".js")) for f in file_errors)):
                out[t] = sres.ERROR
            else:
                out[t] = sres.PASSED
        for k, v in r.bad.items():
            if "::" in k:
                out.setdefault(k, v)
        if sum(1 for v in out.values() if v == sres.PASSED) != r.npass:
            return None
        return cls(r.passed, out, float(r.duration_s), r.tail or "", "harness")


def _last_line(text: str) -> str:
    lines = [x for x in (text or "").strip().splitlines() if x.strip()]
    return _TIMING_RE.sub("", lines[-1].strip())[:160] if lines else ""


def _check(ok: Optional[bool], detail: str, gate: bool = True) -> Dict[str, Any]:
    return {"ok": ok, "detail": detail, "gate": gate}


# ----------------------------------------------------------------------------- validator

class Validator:
    """SPEC: ``Validator(runner, max_mutants=20, reruns=3, min_mutation_score=0.0).validate(task)``.

    Extra keyword arguments (all optional): ``stress_runs`` (in-process re-ordered
    reruns, default 4; JS uses 2 plain reruns), ``workers`` (parallel sandbox runs
    per task, default 4), ``mutation_tester`` (share a ``MutationTester`` and its
    cache), ``certificate`` (default True), ``strict_prompt_asserts`` (hidden asserts quoted
    in the prompt fail the leakage check; default False = reported warning). Unknown keywords are ignored so the
    pipeline can pass profile settings freely.
    """

    def __init__(self, runner: Any, max_mutants: int = 20, reruns: int = 3, min_mutation_score: float = 0.0,
                 stress_runs: int = 4, workers: int = 4, mutation_tester: Optional[MutationTester] = None,
                 certificate: bool = True, strict_prompt_asserts: bool = False, **_ignored: Any) -> None:
        self.runner = runner
        self.max_mutants = max(0, int(max_mutants or 0))
        self.reruns = max(1, int(reruns or 1))
        self.min_mutation_score = float(min_mutation_score or 0.0)
        self.stress_runs = max(0, int(stress_runs))
        self.workers = max(1, int(workers))
        self.mutation = mutation_tester if mutation_tester is not None else MutationTester(runner)
        self.executor = self.mutation.executor
        self.with_certificate = certificate
        self.strict_prompt_asserts = bool(strict_prompt_asserts)

    # ------------------------------------------------------------------ public
    def validate(self, task: Task) -> ValidationReport:
        fw = common.framework_of(task)
        js = common.is_js(task)
        checks: Dict[str, Dict[str, Any]] = {}
        details: Dict[str, Any] = {"checks": checks, "framework": fw}

        # 1. reference x reruns + original ------------------------------------------------
        # Python + pytest: ONE subprocess run of the reference (exact grading semantics)
        # overlaps ONE in-process harness run that holds the other reruns, the original
        # workspace, stress reruns, stub probes and every mutant. If the harness cannot
        # reproduce the subprocess verdict, reruns + original fall back to sandbox runs.
        stress = self._stress_variants(js)
        stubs, stubbed_funcs = self._stub_variants(task, js)
        mutants = self.mutation.mutants(task, self.max_mutants) if self.max_mutants else []
        rerun_ids = (["baseline"] + [f"rerun#{i}" for i in range(2, self.reruns)])[: self.reruns - 1]
        core_v = [Variant(vid, want_outcomes=True) for vid in (rerun_ids or ["baseline"])]
        core_v.append(Variant("original", self._original_delta(task), want_outcomes=True))
        batch = core_v + stress + stubs + [Variant(m.id, {m.path: m.source}, exitfirst=True) for m in mutants]
        spec_timeout = self.mutation.variant_timeout(0.4)
        spec = None
        core_source = "subprocess"
        if js or not self.executor.harness_ok(task):
            ref_runs, orig_run = self._core_runs(task)
            refs = [_Obs.of_run(r, fw) for r in ref_runs]
            orig = _Obs.of_run(orig_run, fw)
        else:
            with ThreadPoolExecutor(max_workers=1) as pool:
                fut = pool.submit(self.executor.run, task, batch, spec_timeout, None, "harness")
                ref1 = common.run(self.runner, common.run_files(task, task.reference_solution),
                                  task.tests.command, task.tests.timeout_s)
                spec = fut.result()
            hraw = spec[0]
            first = _Obs.of_run(ref1, fw)
            got = [_Obs.of_variant(hraw.get(vid), first.outcomes) for vid in rerun_ids + ["original"]]
            if spec[1].get("started") and first.outcomes and all(o is not None for o in got)                     and (not rerun_ids or got[0].passed == ref1.passed):
                refs = [first] + got[:-1]
                orig = got[-1]
                core_source = "subprocess+harness"
            else:
                more, orig_run = self._core_runs(task, reruns=self.reruns - 1)
                refs = [_Obs.of_run(r, fw) for r in [ref1] + more]
                orig = _Obs.of_run(orig_run, fw)
        ref_outs = [o.outcomes for o in refs]
        orig_out = orig.outcomes
        have_outcomes = any(ref_outs) or bool(orig_out)
        ref_ids = sorted(set().union(*[set(o) for o in ref_outs])) if ref_outs else []
        ref_ok = [o.passed for o in refs]
        reference_passes = all(ref_ok)
        if have_outcomes and not any(o for o in ref_outs if any(v != sres.SKIPPED for v in o.values())):
            reference_passes = False  # nothing actually ran
        original_fails = not orig.passed
        details["core_runs"] = core_source

        # 2. flakiness across reruns ---------------------------------------------------
        flaky_tests = sorted(t for t in ref_ids if len({o.get(t, "missing") for o in ref_outs}) > 1)
        flaky_signals: List[str] = []
        if len(set(ref_ok)) > 1:
            flaky_signals.append(f"reference verdict changed across {self.reruns} reruns ({sum(ref_ok)}/{self.reruns} passed)")
        if flaky_tests:
            flaky_signals.append("per-test outcome changed across reruns: " + ", ".join(flaky_tests[:5]))

        # 3. per-test F2P / P2P --------------------------------------------------------
        always_pass = [t for t in ref_ids if all(o.get(t) == sres.PASSED for o in ref_outs)]
        f2p = sorted(t for t in always_pass if orig_out.get(t) != sres.PASSED)
        p2p = sorted(t for t in always_pass if orig_out.get(t) == sres.PASSED)
        failing_after = sorted(t for t in ref_ids if any(o.get(t) in (sres.FAILED, sres.ERROR) for o in ref_outs))
        per_test = {t: ref_outs[0].get(t) == sres.PASSED for t in ref_ids
                    if ref_outs[0].get(t, sres.SKIPPED) != sres.SKIPPED}
        details.update(fail_to_pass=f2p, pass_to_pass=p2p, per_test=dict(sorted(per_test.items())))
        details["per_test_states"] = {t: {"before": orig_out.get(t, "missing"),
                                          "after": ref_outs[0].get(t, "missing")} for t in ref_ids}
        details["tests_failing_after_reference"] = failing_after
        details["outcome_source"] = refs[0].source

        # 4. one batch: stress reruns + stub probes + mutants --------------------------
        mut_result: Optional[MutationResult] = None
        raw: Dict[str, VariantResult] = {}
        batch_info: Dict[str, Any] = {}
        ref_dur = refs[0].duration_s
        proper_timeout = self.mutation.variant_timeout(ref_dur)
        if spec is not None:
            raw, batch_info = spec
            base = raw.get("baseline")
            if reference_passes and not flaky_signals and not (base is not None and base.passed):
                # harness unusable for this task (or flaky): redo everything as plain sandbox runs
                raw, batch_info = self.executor.run(task, batch[len(core_v):], proper_timeout, None, "subprocess")
                batch_info["harness_fallback_reason"] = "harness baseline did not pass"
            elif proper_timeout > spec_timeout:
                slow = [v for v in batch if raw.get(v.id) is not None and raw[v.id].status == "timeout"]
                if slow:  # the reference is slower than the speculative timeout assumed: re-run
                    again, _ = self.executor.run(task, slow, proper_timeout, None, str(batch_info.get("executor")))
                    raw.update(again)
        elif reference_passes and not flaky_signals:
            raw, batch_info = self.executor.run(task, batch[len(core_v):], proper_timeout, None, "subprocess")
        elif not flaky_signals and stress:
            raw, batch_info = self.executor.run(task, stress, proper_timeout, None, "subprocess")
        if reference_passes and not flaky_signals and raw:
            mut_result = MutationResult(mutants=list(mutants))
            self.mutation.classify(mut_result, raw, js)
            mut_result.executor = str(batch_info.get("executor", ""))
            if mutants:
                self.mutation.remember(task, self.max_mutants, mut_result)
        details["executor"] = batch_info.get("executor", "none")
        flaky_signals += self._stress_flakiness(raw, ref_ok, reference_passes)
        flaky = bool(flaky_signals)
        details["flaky_tests"] = flaky_tests
        details["flakiness"] = {"reruns": self.reruns, "stress_runs": len(stress), "signals": flaky_signals}

        # 5. checks ----------------------------------------------------------------------
        n_ref = len(per_test)
        if reference_passes:
            checks["reference_passes"] = _check(True, f"reference passes all {n_ref} hidden tests in "
                                                      f"{self.reruns}/{self.reruns} runs")
        else:
            why = ("failing: " + ", ".join(failing_after[:5])) if failing_after else _last_line(refs[0].text)
            checks["reference_passes"] = _check(False, f"reference fails in {self.reruns - sum(ref_ok)}/"
                                                       f"{self.reruns} runs ({why})")
        checks["not_flaky"] = _check(not flaky, "; ".join(flaky_signals) if flaky else
                                     f"identical outcomes in {self.reruns} reruns + {len(stress)} stress reruns")
        checks["original_fails"] = _check(original_fails, (
            f"untouched workspace fails {len([t for t in ref_ids if orig_out.get(t) != sres.PASSED])} hidden test(s)"
            if original_fails else "untouched workspace already passes every hidden test"))
        if have_outcomes:
            checks["fail_to_pass"] = _check(bool(f2p), f"{len(f2p)} FAIL_TO_PASS, {len(p2p)} PASS_TO_PASS"
                                            if f2p else "no test fails before and passes after the reference")
        else:
            checks["fail_to_pass"] = _check(None, "per-test outcomes unavailable for this test command", gate=False)
        checks["declared_lists"] = self._declared_check(task, f2p, p2p, have_outcomes)
        ac = self._ac_coverage(task, ref_ids, f2p, p2p)
        details["ac_coverage"] = ac
        checks["ac_coverage"] = _check(ac["ok"], ac["detail"], gate=ac["applicable"])

        # mutation
        killed = total = 0
        score: Optional[float] = None
        if mut_result is not None:
            killed, total = mut_result.killed, mut_result.total
            score = mut_result.score
            summary = mut_result.summary()
            summary.pop("duration_s", None)
            details["mutation"] = summary
        gate_mut = self.min_mutation_score > 0 and total > 0
        if score is None:
            checks["mutation"] = _check(None, "mutation testing not run (reference must pass and be stable)"
                                        if mut_result is None else "no applicable mutants", gate=False)
        else:
            checks["mutation"] = _check(score >= self.min_mutation_score if gate_mut else True,
                                        f"mutation score {score:.2f} ({killed}/{total} killed)"
                                        + (f", min {self.min_mutation_score:.2f}" if gate_mut else ""), gate=gate_mut)

        # stub + shortcut probes
        stub = self._stub_report(raw, stubbed_funcs, mut_result is not None)
        details["stub_probe"] = stub
        checks["stub_probe"] = _check(stub["ok"], stub["detail"], gate=stub["applicable"])
        checks["shortcut_probe"] = _check(stub["shortcut_ok"], stub["shortcut_detail"], gate=False)

        # leakage
        leak = leakage.analyze(task, f2p if have_outcomes else None, strict_prompt_asserts=self.strict_prompt_asserts)
        details["leakage"] = leak
        leak_reasons = leakage.describe(leak)
        checks["leakage"] = _check(bool(leak["ok"]), ("no leakage found" if not leak["warnings"] else
                                   f"no gating leakage; warning: {len(leak['warnings'])} hidden assertion(s) quoted "
                                   "in the prompt") if leak["ok"] else "; ".join(leak_reasons))

        # 6. verdict --------------------------------------------------------------------
        reasons: List[str] = []
        if not reference_passes:
            reasons.append(f"reference solution does not pass hidden tests ({checks['reference_passes']['detail']})")
        if not original_fails:
            reasons.append("untouched workspace already passes the tests (task is trivial)")
        if flaky:
            reasons.append(f"reference result changed across {self.reruns} reruns (flaky): {flaky_signals[0]}")
        if checks["fail_to_pass"]["gate"] and not checks["fail_to_pass"]["ok"] and reference_passes and original_fails:
            reasons.append("no FAIL_TO_PASS test: the tests never distinguish the starting state from the reference")
        if checks["ac_coverage"]["gate"] and not checks["ac_coverage"]["ok"]:
            reasons.append(f"acceptance criteria without a passing test: {', '.join(ac['uncovered'])}")
        if checks["mutation"]["gate"] and not checks["mutation"]["ok"]:
            reasons.append(f"weak tests: mutation score {score:.2f} < min {self.min_mutation_score:.2f}")
        if checks["stub_probe"]["gate"] and not checks["stub_probe"]["ok"]:
            reasons.append("stub probe: tests still pass when the changed functions raise NotImplementedError")
        reasons.extend(leak_reasons)
        valid = all(c["ok"] for c in checks.values() if c["gate"])
        if valid and reasons:  # defensive: a reason always means invalid
            valid = False

        verdicts = {
            "reference_passes": reference_passes, "original_fails": original_fails, "flaky": flaky, "valid": valid,
            "fail_to_pass": f2p, "pass_to_pass": p2p,
            "mutants_killed": killed, "mutants_total": total,
            "mutation_score": round(score, 4) if score is not None else None,
            "checks": {k: v["ok"] for k, v in sorted(checks.items())},
        }
        if self.with_certificate:
            details["certificate"] = make_certificate(task, verdicts, self.runner, {
                "reruns": self.reruns, "max_mutants": self.max_mutants,
                "min_mutation_score": self.min_mutation_score, "stress_runs": len(stress)})
        return ValidationReport(task_id=task.task_id, reference_passes=reference_passes,
                                original_fails=original_fails, flaky=flaky, mutation_score=score,
                                mutants_total=total, mutants_killed=killed, reasons=reasons, valid=valid,
                                details=details)

    # ------------------------------------------------------------------ runs
    def _core_runs(self, task: Task, reruns: Optional[int] = None) -> Tuple[List[RunResult], RunResult]:
        ref_files = common.run_files(task, task.reference_solution)
        orig_files = common.run_files(task, [])
        jobs = [ref_files] * (self.reruns if reruns is None else reruns) + [orig_files]

        def one(files):
            return common.run(self.runner, files, task.tests.command, task.tests.timeout_s)

        if self.workers <= 1:
            out = [one(f) for f in jobs]
        else:
            with ThreadPoolExecutor(max_workers=min(self.workers, len(jobs))) as pool:
                out = list(pool.map(one, jobs))
        return out[:-1], out[-1]

    @staticmethod
    def _original_delta(task: Task) -> Dict[str, Optional[str]]:
        """Files that turn reference + tests back into workspace + tests (None = delete)."""
        ws = common.as_map(task.workspace)
        tests = common.as_map(task.tests.files)
        out: Dict[str, Optional[str]] = {}
        for p, content in common.as_map(task.reference_solution).items():
            if p in tests or ws.get(p) == content:
                continue
            out[p] = ws.get(p)
        return dict(sorted(out.items()))

    def _stress_variants(self, js: bool) -> List[Variant]:
        if js:
            return [Variant(f"stress:rerun{i + 1}") for i in range(min(self.stress_runs, 2))]
        return [Variant(f"stress:{STRESS_ORDERS[i % len(STRESS_ORDERS)]}#{i + 1}",
                        order=STRESS_ORDERS[i % len(STRESS_ORDERS)]) for i in range(self.stress_runs)]

    def _stress_flakiness(self, raw: Dict[str, VariantResult], ref_ok: List[bool], reference_passes: bool) -> List[str]:
        """Compare stress reruns with each other / the baseline, per executor kind."""
        runs = {k: v for k, v in raw.items() if k.startswith(("stress:", "rerun#")) or k == "baseline"}
        if not runs:
            return []
        out: List[str] = []
        by_exec: Dict[str, List[Tuple[str, VariantResult]]] = {}
        for vid, r in sorted(runs.items()):
            if r.status in ("missing",):
                continue
            by_exec.setdefault(r.executor, []).append((vid, r))
        for kind, items in sorted(by_exec.items()):
            verdicts = {vid: r.passed for vid, r in items}
            sigs = {r.sig for _, r in items if r.status == "ok"}
            if kind == "subprocess":
                base = set(ref_ok) | set(verdicts.values())
            else:
                base = set(verdicts.values())
            if len(base) > 1:
                bad = sorted(v for v, ok in verdicts.items() if ok != reference_passes) or sorted(verdicts)
                out.append(f"stress reruns ({kind}) disagree: " + ", ".join(bad[:4]))
            elif len(sigs) > 1:
                ordered = [vid for vid, _ in items if not vid.endswith(("normal", "baseline"))]
                out.append(f"per-test outcomes depend on test order ({kind}): " + ", ".join(ordered[:4]))
            if any(r.status == "timeout" for _, r in items):
                out.append(f"stress rerun timed out ({kind})")
        return out

    # ------------------------------------------------------------------ stub probe
    def _stub_variants(self, task: Task, js: bool) -> Tuple[List[Variant], Dict[str, List[str]]]:
        changed = common.changed_source_files(task)
        ref = common.as_map(task.reference_solution)
        funcs: Dict[str, List[str]] = {}
        files_by_mode: Dict[str, Dict[str, Optional[str]]] = {}
        modes = ("raise", "none") if js else ("raise", "none", "default")
        for path, old in changed.items():
            new = ref[path]
            names = jssource.changed_functions(old, new) if js else pysource.outermost(pysource.changed_functions(old, new))
            if not names:
                continue
            funcs[path] = sorted(names)
            for mode in modes:
                stubbed = (jssource.stub_functions(new, names, mode) if js
                           else pysource.stub_functions(new, names, mode))
                if stubbed is not None and stubbed != new:
                    files_by_mode.setdefault(mode, {})[path] = stubbed
        variants = [Variant(f"stub:{mode}", files, exitfirst=True) for mode, files in sorted(files_by_mode.items())]
        return variants, funcs

    @staticmethod
    def _stub_report(raw: Dict[str, VariantResult], funcs: Dict[str, List[str]], ran: bool) -> Dict[str, Any]:
        probes: Dict[str, Any] = {}
        for vid, r in sorted(raw.items()):
            if not vid.startswith("stub:"):
                continue
            mode = vid.split(":", 1)[1]
            killed = r.status in ("timeout", "crash") or (r.status == "ok" and not r.passed)
            probes[mode] = {"killed": killed, "status": r.status, "failing_tests": sorted(r.bad)[:10]}
        out: Dict[str, Any] = {"functions": funcs, "probes": probes}
        if not funcs:
            out.update(applicable=False, ok=None, detail="no changed function to stub (module-level change)")
        elif not ran or "raise" not in probes:
            out.update(applicable=False, ok=None, detail="stub probe not run (reference must pass and be stable)")
        else:
            ok = bool(probes["raise"]["killed"])
            names = ", ".join(f"{p}:{n}" for p, ns in sorted(funcs.items()) for n in ns)
            out.update(applicable=True, ok=ok,
                       detail=(f"stubbed {names} -> {len(probes['raise']['failing_tests'])}+ test(s) fail"
                               if ok else f"tests still pass with {names} stubbed out"))
        shortcuts = sorted(m for m, p in probes.items() if m != "raise" and not p["killed"])
        out["shortcuts_passing"] = shortcuts
        out["shortcut_ok"] = None if not any(m != "raise" for m in probes) else not shortcuts
        out["shortcut_detail"] = ("no trivial implementation passes" if out["shortcut_ok"] else
                                  ("not run" if out["shortcut_ok"] is None else
                                   "a trivial body passes the tests (" + ", ".join(shortcuts) + "): tests are weak"))
        return out

    # ------------------------------------------------------------------ traceability
    @staticmethod
    def _declared_check(task: Task, f2p: List[str], p2p: List[str], have: bool) -> Dict[str, Any]:
        md = task.metadata or {}
        dec_f, dec_p = md.get("fail_to_pass"), md.get("pass_to_pass")
        if not have or not (isinstance(dec_f, list) or isinstance(dec_p, list)):
            return _check(None, "no declared FAIL_TO_PASS / PASS_TO_PASS lists to compare", gate=False)
        problems = []
        for name, declared, measured in (("FAIL_TO_PASS", dec_f, f2p), ("PASS_TO_PASS", dec_p, p2p)):
            if not isinstance(declared, list):
                continue
            missing = [d for d in declared if not common.match_test_ids(str(d), measured)]
            if missing:
                problems.append(f"declared {name} not measured as such: {', '.join(map(str, missing[:5]))}")
        return _check(not problems, "; ".join(problems) if problems else "declared lists match the measurement",
                      gate=False)

    @staticmethod
    def _ac_coverage(task: Task, ref_ids: List[str], f2p: List[str], p2p: List[str]) -> Dict[str, Any]:
        md = task.metadata or {}
        reqs = md.get("requirements") or []
        mapping = md.get("ac_to_tests") or {}
        if not isinstance(mapping, dict):
            mapping = {}
        norm_map: Dict[str, List[str]] = {}
        for k, v in mapping.items():
            norm_map.setdefault(_norm_ac(k), []).extend([str(x) for x in (v if isinstance(v, (list, tuple)) else [v])])
        good = set(f2p) | set(p2p)
        ids = requirement_ids(reqs)
        per_ac: Dict[str, Any] = {}
        mapped: set = set()
        unresolved: List[str] = []
        for rid in ids:
            declared = norm_map.get(_norm_ac(rid), [])
            resolved = sorted({a for d in declared for a in common.match_test_ids(d, ref_ids)})
            unresolved += [f"{rid}->{d}" for d in declared if not common.match_test_ids(d, ref_ids)]
            mapped.update(resolved)
            per_ac[rid] = {"tests": resolved, "covering": sorted(t for t in resolved if t in good)}
        for key, declared in norm_map.items():  # mapped tests of ACs not in the requirement list
            for d in declared:
                mapped.update(common.match_test_ids(d, ref_ids))
        uncovered = [rid for rid in ids if not per_ac[rid]["covering"]]
        orphans = sorted(t for t in ref_ids if t not in mapped and t not in set(p2p))
        extra = sorted(k for k in norm_map if k not in {_norm_ac(r) for r in ids})
        applicable = bool(ids)
        if not applicable:
            detail = "no acceptance criteria declared"
        elif uncovered:
            detail = f"{len(ids) - len(uncovered)}/{len(ids)} criteria covered; uncovered: {', '.join(uncovered)}"
        else:
            detail = f"{len(ids)}/{len(ids)} criteria covered by FAIL_TO_PASS / PASS_TO_PASS tests"
        if orphans and applicable:
            detail += f"; {len(orphans)} orphan test(s) map to no criterion"
        return {"applicable": applicable, "ok": (not uncovered) if applicable else None, "detail": detail,
                "requirements": len(ids), "covered": len(ids) - len(uncovered), "uncovered": uncovered,
                "per_ac": per_ac, "orphan_tests": orphans, "unresolved": unresolved[:20],
                "unknown_ac_ids": extra}
