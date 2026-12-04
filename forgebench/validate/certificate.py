"""Re-check a task's validity certificate: ``verify(task, report, runner) -> (ok, problems)``.

What is checked (each failure adds one human-readable problem):

1. the certificate exists and its own ``certificate_sha256`` matches its body
   (an edited verdict / hash / runner field is detected);
2. the SHA-256 of the task's workspace, reference solution and hidden tests
   equal the certified hashes (an edited test, reference or workspace file is
   detected and named);
3. the certified verdicts agree with the report fields (``valid``,
   ``reference_passes``, ``original_fails``, ``flaky``, FAIL_TO_PASS list);
4. re-execution in the given runner: the reference still passes every hidden
   test, the untouched workspace still fails, and every certified FAIL_TO_PASS
   test still fails before / passes after the reference.

Re-execution uses two sandbox runs (reference, original) run concurrently.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any, List, Tuple

from forgebench.models import Task, ValidationReport
from forgebench.sandbox import results as sres
from forgebench.validate import common
from forgebench.validate.validator import CERT_SCHEME, certificate_digest

__all__ = ["verify", "check_hashes"]

_HASHED = (("workspace_sha256", "workspace"), ("reference_sha256", "reference solution"),
           ("tests_sha256", "hidden tests"))


def _digests(task: Task) -> dict:
    return {
        "workspace_sha256": common.sha256_text(common.canonical_files(task.workspace)),
        "reference_sha256": common.sha256_text(common.canonical_files(task.reference_solution)),
        "tests_sha256": common.sha256_text(common.canonical_files(task.tests.files)),
    }


def check_hashes(task: Task, cert: dict) -> List[str]:
    """Static part of :func:`verify` (no execution): certificate integrity + content hashes."""
    problems: List[str] = []
    if cert.get("scheme") != CERT_SCHEME:
        problems.append(f"unknown certificate scheme {cert.get('scheme')!r} (expected {CERT_SCHEME})")
    want = cert.get("certificate_sha256")
    if not want or want != certificate_digest(cert):
        problems.append("certificate body was modified (certificate_sha256 does not match its content)")
    have = _digests(task)
    for key, label in _HASHED:
        if cert.get(key) != have[key]:
            problems.append(f"{label} changed since certification ({key} mismatch)")
    if cert.get("task_id") and task.task_id and cert.get("task_id") != task.task_id:
        problems.append(f"certificate belongs to task {cert.get('task_id')}, not {task.task_id}")
    if [str(c) for c in task.tests.command] != list(cert.get("command") or []):
        problems.append("test command changed since certification")
    return problems


def verify(task: Task, report: ValidationReport, runner: Any) -> Tuple[bool, List[str]]:
    problems: List[str] = []
    cert = (report.details or {}).get("certificate") if report is not None else None
    if not isinstance(cert, dict):
        problems.append("report carries no validity certificate")
        cert = {}
    else:
        problems += check_hashes(task, cert)
        verdicts = cert.get("verdicts") or {}
        for field in ("valid", "reference_passes", "original_fails", "flaky"):
            if field in verdicts and bool(verdicts[field]) != bool(getattr(report, field)):
                problems.append(f"report field {field}={getattr(report, field)} contradicts the certificate")
        rep_f2p = (report.details or {}).get("fail_to_pass")
        if isinstance(rep_f2p, list) and sorted(map(str, rep_f2p)) != sorted(map(str, verdicts.get("fail_to_pass") or [])):
            problems.append("report FAIL_TO_PASS list contradicts the certificate")
        if not verdicts.get("valid", report.valid):
            problems.append("certificate records the task as INVALID")

    # re-execution -------------------------------------------------------------------
    fw = common.framework_of(task)
    jobs = [common.run_files(task, task.reference_solution), common.run_files(task, [])]
    with ThreadPoolExecutor(max_workers=2) as pool:
        ref, orig = list(pool.map(lambda f: common.run(runner, f, task.tests.command, task.tests.timeout_s), jobs))
    if not ref.passed:
        bad = sorted(t for t, o in sres.test_results(ref, fw).items() if o in (sres.FAILED, sres.ERROR))
        problems.append("reference solution no longer passes the hidden tests"
                        + (f" (failing: {', '.join(bad[:5])})" if bad else ""))
    if orig.passed:
        problems.append("untouched workspace now passes the hidden tests")
    f2p = [str(t) for t in ((cert.get("verdicts") or {}).get("fail_to_pass") or [])]
    if f2p:
        ref_out, orig_out = sres.test_results(ref, fw), sres.test_results(orig, fw)
        if ref_out or orig_out:
            not_fixed = [t for t in f2p if ref_out.get(t) != sres.PASSED]
            not_failing = [t for t in f2p if orig_out.get(t) == sres.PASSED]
            if not_fixed and ref.passed:
                problems.append("certified FAIL_TO_PASS tests missing after the reference: " + ", ".join(not_fixed[:5]))
            if not_failing:
                problems.append("certified FAIL_TO_PASS tests now pass on the untouched workspace: "
                                + ", ".join(not_failing[:5]))
    return (not problems), problems
