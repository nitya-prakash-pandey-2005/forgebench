"""Run many *variants* of a task's code against its hidden tests.

A variant is the reference code with a few files replaced: a mutant, a stubbed
reference (stub probe), or the unmodified reference re-run in another test
order (flakiness stress). Two execution strategies, same results:

* **harness** (Python + pytest): one sandbox run executes every variant
  in-process (``_harness_pytest.py``); per-variant watchdog + automatic restart
  after a timeout / crash. Used when the task command is ``python -m pytest`` /
  ``pytest``.
* **subprocess**: one ``runner.run`` per variant (bounded thread pool). Used for
  node:test, unknown commands, or when the harness cannot start / its baseline
  disagrees with a normal run.

Both go through the caller's runner, so DockerRunner isolation applies too.
"""
from __future__ import annotations

import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from forgebench.models import FileBlob, Task
from forgebench.sandbox import results as sres
from forgebench.sandbox.runner import overlay
from forgebench.validate import common

HARNESS_PATH = ".forgebench/harness.py"
JOB_PATH = ".forgebench/job.json"
_LINE_RE = re.compile(r"^@@FBH(-READY|-END)? (\{.*\})\s*$")
_HARNESS_SOURCE: Optional[str] = None


def harness_source() -> str:
    global _HARNESS_SOURCE
    if _HARNESS_SOURCE is None:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "_harness_pytest.py"), "r",
                  encoding="utf-8") as fh:
            _HARNESS_SOURCE = fh.read()
    return _HARNESS_SOURCE


@dataclass
class Variant:
    id: str
    files: Dict[str, Optional[str]] = field(default_factory=dict)  # path -> content (None deletes)
    order: str = "normal"            # normal | reverse | shuffle:<seed>  (harness only)
    want_outcomes: bool = False      # return the full outcome map (else only non-passing tests)
    env: Optional[Dict[str, str]] = None  # subprocess mode only (e.g. PYTHONHASHSEED)
    exitfirst: bool = False          # harness only: stop at the first failing test (kill/no-kill is enough)


@dataclass
class VariantResult:
    id: str
    status: str                      # ok | timeout | crash | missing
    rc: Optional[int] = None
    n: int = 0                       # tests that reported an outcome
    nbad: int = 0
    bad: Dict[str, str] = field(default_factory=dict)
    sig: Optional[str] = None
    outcomes: Optional[Dict[str, str]] = None
    npass: Optional[int] = None       # harness want_outcomes: ``bad`` is complete, this many passed
    duration_s: float = 0.0
    tail: str = ""
    executor: str = "harness"

    @property
    def passed(self) -> bool:
        return self.status == "ok" and self.rc == 0

    def to_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "status": self.status, "rc": self.rc, "n": self.n, "nbad": self.nbad,
                "bad": dict(self.bad), "duration_s": round(self.duration_s, 4), "executor": self.executor}


def _signature(outcomes: Dict[str, str]) -> str:
    import hashlib
    return hashlib.sha1(json.dumps(sorted(outcomes.items())).encode("utf-8")).hexdigest()[:16]


class VariantExecutor:
    """Execute variants through ``runner``; see module doc."""

    def __init__(self, runner: Any, workers: int = 2, use_harness: bool = True, chunk_size: int = 16) -> None:
        self.runner = runner
        self.workers = max(1, int(workers))
        self.use_harness = use_harness
        self.chunk_size = max(1, int(chunk_size))

    # ------------------------------------------------------------ public
    def harness_ok(self, task: Task) -> bool:
        return (self.use_harness and not common.is_js(task)
                and common.pytest_args(task.tests.command) is not None)

    def run(self, task: Task, variants: Sequence[Variant], timeout_s: float,
            base_files: Optional[List[FileBlob]] = None, mode: str = "auto") -> Tuple[Dict[str, VariantResult], Dict[str, Any]]:
        """Run ``variants``; returns ``({id: VariantResult}, info)``.

        ``mode``: ``auto`` (harness when possible, verified by a baseline variant),
        ``harness`` or ``subprocess``. In auto mode a variant with id ``baseline``
        (unchanged reference) is prepended when missing; if it does not pass in
        the harness, everything is re-run in subprocess mode.
        """
        base = list(base_files) if base_files is not None else common.run_files(task, task.reference_solution)
        info: Dict[str, Any] = {"executor": "subprocess", "variants": len(variants)}
        t0 = time.perf_counter()
        use_h = mode == "harness" or (mode == "auto" and self.harness_ok(task))
        if use_h:
            vlist = list(variants)
            if mode == "auto" and not any(v.id == "baseline" for v in vlist):
                vlist.insert(0, Variant("baseline"))
            res, hinfo = self._run_harness(task, base, vlist, timeout_s)
            info.update(hinfo)
            baseline = res.get("baseline")
            if hinfo.get("started") and (mode == "harness" or (baseline is not None and baseline.passed)):
                info["executor"] = "harness"
                info["duration_s"] = round(time.perf_counter() - t0, 3)
                return res, info
            why = hinfo.get("error") or ("harness baseline failed: " + (baseline.tail[-200:] if baseline else "missing"))
            info["harness_fallback_reason"] = why
        res = self._run_subprocess(task, base, list(variants), timeout_s)
        info["executor"] = "subprocess"
        info["duration_s"] = round(time.perf_counter() - t0, 3)
        return res, info

    # ------------------------------------------------------------ harness
    def _run_harness(self, task: Task, base: List[FileBlob], variants: List[Variant],
                     timeout_s: float) -> Tuple[Dict[str, VariantResult], Dict[str, Any]]:
        chunks = [variants[i:i + self.chunk_size] for i in range(0, len(variants), self.chunk_size)]
        results: Dict[str, VariantResult] = {}
        info: Dict[str, Any] = {"started": False, "restarts": 0, "chunks": len(chunks)}

        def do_chunk(chunk: List[Variant]) -> Tuple[Dict[str, VariantResult], Dict[str, Any]]:
            return self._harness_chunk(task, base, chunk, timeout_s)

        if len(chunks) <= 1 or self.workers <= 1:
            outs = [do_chunk(c) for c in chunks]
        else:
            with ThreadPoolExecutor(max_workers=min(self.workers, len(chunks))) as pool:
                outs = list(pool.map(do_chunk, chunks))
        for res, cinfo in outs:
            results.update(res)
            info["started"] = info["started"] or cinfo.get("started", False)
            info["restarts"] += cinfo.get("restarts", 0)
            for k in ("python", "pytest"):
                if cinfo.get(k):
                    info[k] = cinfo[k]
            if cinfo.get("error") and not info.get("error"):
                info["error"] = cinfo["error"]
        return results, info

    def _harness_chunk(self, task: Task, base: List[FileBlob], variants: List[Variant],
                       timeout_s: float) -> Tuple[Dict[str, VariantResult], Dict[str, Any]]:
        args = common.pytest_args(task.tests.command) or []
        pending = list(variants)
        results: Dict[str, VariantResult] = {}
        info: Dict[str, Any] = {"started": False, "restarts": 0}
        attempts = 0
        while pending and attempts <= len(variants):
            attempts += 1
            job = {
                "pytest_args": args, "timeout_s": float(timeout_s), "max_list": 5,
                "variants": [{"id": v.id, "files": v.files, "order": v.order, "want_outcomes": v.want_outcomes,
                              "want_tail": v.id == "baseline", "exitfirst": v.exitfirst} for v in pending],
            }
            files = overlay(base, [FileBlob(HARNESS_PATH, harness_source()),
                                   FileBlob(JOB_PATH, json.dumps(job, ensure_ascii=False))])
            budget = 30.0 + float(timeout_s) * len(pending) + 2.0
            res = common.run(self.runner, files, ["python", HARNESS_PATH, JOB_PATH], min(budget, 900.0))
            got, ready, ended = _parse_harness(res.stdout or "")
            if ready is not None:
                info["started"] = True
                info.update({k: v for k, v in ready.items() if k in ("python", "pytest")})
            elif not got:
                info["error"] = ("harness did not start: "
                                 + ((res.stderr or res.stdout or "").strip().splitlines() or ["no output"])[-1][:200])
                return results, info
            for rec in got:
                vid = rec.get("id")
                if vid is None:
                    continue
                if rec.get("timeout"):
                    results[vid] = VariantResult(vid, "timeout", rc=None, executor="harness",
                                                 duration_s=float(timeout_s))
                else:
                    bad = {str(k): str(v) for k, v in (rec.get("bad") or {}).items()}
                    results[vid] = VariantResult(
                        vid, "ok", rc=int(rec.get("rc", -1)), n=int(rec.get("n", 0)), nbad=int(rec.get("nbad", 0)),
                        bad=bad, sig=rec.get("sig"), outcomes=rec.get("outcomes"),
                        npass=int(rec["npass"]) if rec.get("full") else None,
                        duration_s=float(rec.get("dur", 0.0)), tail=str(rec.get("tail", "")), executor="harness")
            done = [v for v in pending if v.id in results]
            pending = [v for v in pending if v.id not in results]
            if ended or not pending:
                break
            info["restarts"] += 1
            if not done:
                # the process died on the first pending variant without reporting: blame it, move on
                first = pending.pop(0)
                tail = ((res.stderr or "") + (res.stdout or ""))[-300:]
                results[first.id] = VariantResult(first.id, "crash", rc=res.exit_code, tail=tail, executor="harness")
        for v in pending:
            results[v.id] = VariantResult(v.id, "missing", executor="harness")
        return results, info

    # ------------------------------------------------------------ subprocess
    def _run_subprocess(self, task: Task, base: List[FileBlob], variants: List[Variant],
                        timeout_s: float) -> Dict[str, VariantResult]:
        fw = common.framework_of(task)

        def one(v: Variant) -> VariantResult:
            files = [b for b in overlay(base, [FileBlob(p, c) for p, c in v.files.items() if c is not None])
                     if not (common.norm(b.path) in v.files and v.files[common.norm(b.path)] is None)]
            res = common.run(self.runner, files, task.tests.command, timeout_s, env=v.env)
            outcomes = sres.test_results(res, fw)
            bad = {k: o for k, o in sorted(outcomes.items()) if o != sres.PASSED}
            status = "timeout" if res.timed_out else "ok"
            tail = ((res.stdout or "")[-400:] + "\n" + (res.stderr or "")[-400:]).strip()
            return VariantResult(v.id, status, rc=None if res.timed_out else res.exit_code, n=len(outcomes),
                                 nbad=len(bad), bad=dict(list(bad.items())[:25]), sig=_signature(outcomes),
                                 outcomes=outcomes if v.want_outcomes else None, duration_s=res.duration_s,
                                 tail=tail, executor="subprocess")

        if self.workers <= 1 or len(variants) <= 1:
            out = [one(v) for v in variants]
        else:
            with ThreadPoolExecutor(max_workers=min(self.workers, len(variants))) as pool:
                out = list(pool.map(one, variants))
        return {r.id: r for r in out}


def _parse_harness(stdout: str) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]], bool]:
    recs: List[Dict[str, Any]] = []
    ready: Optional[Dict[str, Any]] = None
    ended = False
    for line in stdout.splitlines():
        m = _LINE_RE.match(line.strip())
        if not m:
            continue
        try:
            obj = json.loads(m.group(2))
        except ValueError:
            continue
        if m.group(1) == "-READY":
            ready = obj
        elif m.group(1) == "-END":
            ended = True
        else:
            recs.append(obj)
    return recs, ready, ended
