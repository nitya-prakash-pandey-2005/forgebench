"""Live factory endpoints for the dashboard: forge a run, replay a proof, mint one task.

Mounted by ``dashboard.app.create_app`` under ``/api/live``. Every endpoint is
localhost-only and takes typed, bounded parameters (no free-form commands).

Three job kinds share one event model (an append-only list of dicts per job,
streamed as Server-Sent Events from ``GET /api/live/jobs/{id}/events``):

* **forge**  - ``POST /api/live/forge`` runs ``python -m forgebench run --profile demo --strict``
  as a subprocess into ``<live_root>/live-<timestamp>`` and forwards its structured
  ``--progress-jsonl`` events (stage start/end, per-task proof results, variants,
  calibration, final SHA) plus ``pipeline.log`` lines. One forge at a time (409),
  cancellable. The finished run appears in ``/api/runs`` (``RunStore.add_root``).
* **replay** - ``POST /api/live/replay`` re-checks one task's validity certificate step
  by step: content hashes, the starting state FAILS every FAIL_TO_PASS test, the
  reference PASSES FAIL_TO_PASS + PASS_TO_PASS, then the verdict (same rules as
  ``forgebench.validate.certificate.verify``).
* **studio** - ``POST /api/live/studio`` mints ONE task with a chosen generator, domain,
  difficulty knob and variators (deterministic per seed), runs the full proof gate
  on it and on its variants. "Bring your own codebase": ``repo_path`` points the
  repo generators (``repo_bug`` / ``repo_feature``) at a local Python project.

Event shape: ``{"id": n, "type": ..., "t": seconds since job start, ...}``; the
last event of every job is ``{"type": "end", "state": completed|failed|cancelled}``.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .store import RunStore, as_dict, as_list, file_diffs

log = logging.getLogger("forgebench.dashboard.live")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LIVE_ROOT = PROJECT_ROOT / "out" / "runs"
LIVE_PREFIX = "live-"
PROFILE = "demo"

FORGE_GENERATORS = ("repo_feature", "synthetic", "spec")
FORGE_MAX_TASKS = 12
FORGE_MAX_VARIANTS = 2
FORGE_TIMEOUT_S = 900
STUDIO_GENERATORS = ("synthetic", "spec", "repo_feature", "repo_bug")
STUDIO_MAX_VARIANTS = 3
STUDIO_MAX_BUGS = 3
MAX_SEED = 2 ** 31 - 1
MAX_JOBS_KEPT = 40
REPLAY_CONCURRENCY = 2
LOCAL_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})
SSE_POLL_S = 0.12
SSE_HEARTBEAT_S = 15.0
_LOG_RE = re.compile(r"^(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(?:[,.]\d+)?)\s+(DEBUG|INFO|WARNING|ERROR|CRITICAL)\s+"
                     r"([\w.\-]+):\s?(.*)$")
_DOMAIN_RE = re.compile(r"^[a-z]+:[A-Za-z0-9_.\-]{1,64}$|^[A-Za-z0-9_.\-]{1,64}$")
_VARIATOR_RE = re.compile(r"^[a-z_]{1,40}$")
KIND_OF_GENERATOR = {"synthetic": "bug_fix", "repo_bug": "bug_fix", "spec": "feature", "repo_feature": "feature"}


# ------------------------------------------------------------------ jobs

class Job:
    """One live job: an append-only event list that SSE clients replay and follow."""

    def __init__(self, kind: str, meta: Optional[Dict[str, Any]] = None) -> None:
        self.id = f"{kind}-{uuid.uuid4().hex[:10]}"
        self.kind = kind
        self.meta: Dict[str, Any] = dict(meta or {})
        self.state = "running"
        self.created = time.time()
        self.finished: Optional[float] = None
        self.events: List[Dict[str, Any]] = []
        self.result: Dict[str, Any] = {}
        self.cancel_requested = False
        self.proc: Optional[subprocess.Popen] = None
        self._lock = threading.RLock()

    @property
    def done(self) -> bool:
        return self.state != "running"

    def push(self, type_: str, **data: Any) -> Dict[str, Any]:
        with self._lock:
            ev = {"id": len(self.events), "type": type_, "t": round(time.time() - self.created, 3), **data}
            self.events.append(ev)
            return ev

    def finish(self, state: str, **data: Any) -> None:
        with self._lock:
            if self.done:
                return
            self.result = dict(data, state=state)
            self.push("end", state=state, **data)  # pushed before the state flips: streams never miss it
            self.finished = time.time()
            self.state = state

    def snapshot(self) -> Dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "state": self.state, "meta": self.meta,
                "created": self.created, "finished": self.finished, "events": len(self.events),
                "result": self.result or None,
                "elapsed_s": round((self.finished or time.time()) - self.created, 2)}


def _sse(ev: Dict[str, Any]) -> str:
    return f"id: {ev['id']}\ndata: {json.dumps(ev, ensure_ascii=False, default=str, separators=(',', ':'))}\n\n"


# ------------------------------------------------------------------ request bodies

class ForgeIn(BaseModel):
    seed: Optional[int] = Field(default=None, ge=0, le=MAX_SEED)
    n_tasks: int = Field(default=8, ge=1, le=FORGE_MAX_TASKS)
    generators: List[Literal["repo_feature", "synthetic", "spec"]] = Field(
        default_factory=lambda: list(FORGE_GENERATORS), min_length=1, max_length=3)
    variants: int = Field(default=1, ge=0, le=FORGE_MAX_VARIANTS)


class ReplayIn(BaseModel):
    run_id: str = Field(min_length=1, max_length=128)
    task_id: str = Field(min_length=1, max_length=256)


class StudioIn(BaseModel):
    generator: Literal["synthetic", "spec", "repo_feature", "repo_bug"] = "synthetic"
    domain: Optional[str] = Field(default=None, max_length=80)
    n_bugs: int = Field(default=1, ge=1, le=STUDIO_MAX_BUGS)
    seed: int = Field(default=7, ge=0, le=MAX_SEED)
    variators: List[str] = Field(default_factory=list, max_length=12)
    variants: int = Field(default=0, ge=0, le=STUDIO_MAX_VARIANTS)
    repo_path: Optional[str] = Field(default=None, max_length=400)


# ------------------------------------------------------------------ helpers

def require_local(request: Request) -> None:
    host = request.client.host if request.client else ""
    if host not in LOCAL_HOSTS and not host.startswith("127."):
        raise HTTPException(status_code=403, detail="live features are available from localhost only")


def _kill_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            import signal

            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except Exception:  # noqa: BLE001
        pass
    try:
        proc.kill()
    except Exception:  # noqa: BLE001
        pass


def validate_repo_path(raw: str) -> Path:
    """A local directory that looks like a Python project with tests. Raises ``ValueError`` (plain message)."""
    text = (raw or "").strip().strip('"').strip("'")
    if not text:
        raise ValueError("enter the folder of a local Python project")
    low = text.lower()
    if "://" in low or low.startswith(("git@", "ssh:", "www.")) or low.endswith(".git") and not Path(text).is_dir():
        raise ValueError("only local folders are supported (no git URLs, no network)")
    if text.startswith(("\\\\", "//")):
        raise ValueError("network shares are not supported; copy the project to a local folder")
    p = Path(os.path.expanduser(text))
    if not p.is_absolute():
        raise ValueError("use an absolute path, e.g. D:\\code\\myproject")
    try:
        p = p.resolve(strict=True)
    except (OSError, RuntimeError):
        raise ValueError(f"folder not found: {text}") from None
    if not p.is_dir():
        raise ValueError("the path is a file; give the project folder")
    if len(p.parts) < 2 or p == Path.home().resolve() or p.parent == p:
        raise ValueError("pick a project folder, not a drive root or your home folder")
    has_py = has_tests = False
    count = 0
    for cur, dirs, files in os.walk(p):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "__pycache__", "venv",
                                                                           ".venv", "site-packages", "build", "dist")]
        for f in files:
            count += 1
            if f.endswith(".py"):
                has_py = True
                if f.startswith("test_") or f.endswith("_test.py"):
                    has_tests = True
        if (has_py and has_tests) or count > 5000:
            break
    if not has_py:
        raise ValueError("no Python files found in that folder")
    if not has_tests:
        raise ValueError("no pytest tests found (expected files named test_*.py)")
    return p


def _task_card(task: Any) -> Dict[str, Any]:
    """Everything the UI shows about a freshly minted task (from a forgebench.models.Task)."""
    d = task.to_dict()
    md = as_dict(d.get("metadata"))
    reqs = [str(r) for r in as_list(md.get("requirements"))]
    tests = as_dict(d.get("tests"))
    try:
        diffs = file_diffs(d.get("workspace"), d.get("reference_solution"))
    except Exception:  # noqa: BLE001
        diffs = []
    return {
        "task_id": d.get("task_id"), "title": d.get("title"), "prompt": d.get("prompt"), "kind": d.get("kind"),
        "language": d.get("language"), "origin": d.get("origin"), "parent_id": d.get("parent_id"),
        "generator": as_dict(d.get("source")).get("generator"), "repo": as_dict(d.get("source")).get("repo"),
        "tags": as_list(d.get("tags"))[:12], "requirements": reqs, "ac_to_tests": as_dict(md.get("ac_to_tests")),
        "workspace": [{"path": b.get("path"), "lines": str(b.get("content", "")).count("\n") + 1}
                      for b in as_list(d.get("workspace"))][:60],
        "hidden_tests": [b.get("path") for b in as_list(tests.get("files"))],
        "command": tests.get("command"), "diffs": diffs[:12],
        "difficulty_knobs": as_dict(md.get("difficulty_knobs")),
        "variation": as_dict(md.get("variation")) or None,
        "bug": as_dict(md.get("bug")) or None,
    }


def _proof(report: Any, seconds: float) -> Dict[str, Any]:
    det = as_dict(getattr(report, "details", None))
    cert = as_dict(det.get("certificate"))
    checks = {k: (v.get("ok") if isinstance(v, dict) else v) for k, v in as_dict(det.get("checks")).items()}
    ms = report.mutation_score
    if ms is None and report.mutants_total:
        ms = report.mutants_killed / report.mutants_total
    return {
        "valid": bool(report.valid), "reasons": [str(r) for r in (report.reasons or [])][:12],
        "reference_passes": bool(report.reference_passes), "original_fails": bool(report.original_fails),
        "flaky": bool(report.flaky), "checks": checks,
        "fail_to_pass": [str(x) for x in as_list(det.get("fail_to_pass"))],
        "pass_to_pass": [str(x) for x in as_list(det.get("pass_to_pass"))],
        "mutation_score": ms, "mutants_killed": report.mutants_killed, "mutants_total": report.mutants_total,
        "certificate": {k: cert.get(k) for k in ("scheme", "certificate_sha256", "workspace_sha256",
                                                  "reference_sha256", "tests_sha256", "framework")} if cert else None,
        "seconds": round(seconds, 2),
    }


# ------------------------------------------------------------------ manager

class LiveManager:
    """Owns the live jobs of one dashboard app."""

    def __init__(self, store: RunStore, live_root: Optional[str]) -> None:
        self.store = store
        self.live_root = Path(live_root) if live_root else None
        self.jobs: Dict[str, Job] = {}
        self.forge_job: Optional[Job] = None
        self.studio_job: Optional[Job] = None
        self._lock = threading.Lock()
        self._replays = threading.BoundedSemaphore(REPLAY_CONCURRENCY)
        self._options: Optional[Dict[str, Any]] = None
        if self.live_root is not None:
            store.add_root(self.live_root, prefix=LIVE_PREFIX)

    # ------------------------------------------------------------- bookkeeping
    def _register(self, job: Job) -> Job:
        with self._lock:
            self.jobs[job.id] = job
            if len(self.jobs) > MAX_JOBS_KEPT:
                for jid in [j.id for j in sorted(self.jobs.values(), key=lambda j: j.created) if j.done][
                        : len(self.jobs) - MAX_JOBS_KEPT]:
                    self.jobs.pop(jid, None)
        return job

    def get(self, job_id: str) -> Job:
        job = self.jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"job not found: {job_id}")
        return job

    def _spawn(self, job: Job, target: Callable[[Job], None]) -> None:
        def runner() -> None:
            try:
                target(job)
            except Exception as exc:  # noqa: BLE001 - always close the stream
                log.error("live job %s crashed: %s\n%s", job.id, exc, traceback.format_exc())
                job.push("log", level="ERROR", msg=f"{type(exc).__name__}: {str(exc)[:400]}")
                job.finish("failed", error=f"{type(exc).__name__}: {str(exc)[:400]}")

        threading.Thread(target=runner, name=f"fb-live-{job.id}", daemon=True).start()

    # ------------------------------------------------------------- options
    def options(self) -> Dict[str, Any]:
        if self._options is not None:
            return self._options
        domains: Dict[str, List[Dict[str, Any]]] = {g: [] for g in STUDIO_GENERATORS}
        notes: Dict[str, str] = {}
        try:
            from forgebench.generators.synthetic import load_seeds, node_available

            langs = ["python", "javascript"] if node_available() else ["python"]
            for m in load_seeds(None, langs):
                item = {"id": f"{m.language}:{m.name}", "label": m.name, "language": m.language,
                        "functions": len(m.functions), "max_bugs": max(1, min(STUDIO_MAX_BUGS, len(m.functions)))}
                domains["synthetic"].append(item)
                domains["spec"].append({k: v for k, v in item.items() if k != "max_bugs"})
        except Exception as exc:  # noqa: BLE001
            notes["synthetic"] = notes["spec"] = f"seed library unavailable: {type(exc).__name__}"
        try:
            from forgebench.generators.repo_feature import RepoFeatureGenerator

            gen = RepoFeatureGenerator(compute_p2p=False)
            for name in gen.templates():
                repo = getattr(gen, "_templates", {}).get(name, (None, Path("?")))[1].name
                domains["repo_feature"].append({"id": name, "label": name.replace("_", " "), "language": "python",
                                                "repo": repo})
        except Exception as exc:  # noqa: BLE001
            notes["repo_feature"] = f"feature templates unavailable: {type(exc).__name__}"
        try:
            from forgebench.generators.repo_utils import bundled_repo_paths

            for p in bundled_repo_paths():
                domains["repo_bug"].append({"id": p.name, "label": p.name, "language": "python", "repo": p.name})
        except Exception as exc:  # noqa: BLE001
            notes["repo_bug"] = f"bundled repos unavailable: {type(exc).__name__}"
        variators: List[Dict[str, Any]] = []
        try:
            import forgebench.variation.variators as V

            for attr, obj in sorted(vars(V).items()):
                name = getattr(obj, "name", None)
                if (isinstance(obj, type) and callable(getattr(obj, "vary", None)) and name
                        and name != "variator"):
                    doc = (obj.__doc__ or "").strip().splitlines()
                    variators.append({"id": str(name), "tier": getattr(obj, "tier", None),
                                      "label": str(name).replace("_", " "), "hint": doc[0][:140] if doc else ""})
        except Exception as exc:  # noqa: BLE001
            notes["variators"] = f"variators unavailable: {type(exc).__name__}"
        tier_order = {"surface": 0, "structural": 1, "semantic": 2}
        variators.sort(key=lambda v: (tier_order.get(str(v.get("tier")), 9), v["id"]))
        self._options = {
            "profile": PROFILE,
            "forge": {"generators": list(FORGE_GENERATORS), "max_tasks": FORGE_MAX_TASKS,
                      "max_variants": FORGE_MAX_VARIANTS, "default_seed": 7, "default_tasks": 8,
                      "enabled": self.live_root is not None},
            "studio": {"generators": [{"id": g, "kind": KIND_OF_GENERATOR[g]} for g in STUDIO_GENERATORS],
                       "kinds": sorted(set(KIND_OF_GENERATOR.values())), "domains": domains,
                       "variators": variators, "max_variants": STUDIO_MAX_VARIANTS, "max_bugs": STUDIO_MAX_BUGS,
                       "byo_generators": ["repo_bug", "repo_feature"], "notes": notes},
        }
        return self._options

    def status(self) -> Dict[str, Any]:
        fj, sj = self.forge_job, self.studio_job
        return {"forge": {"enabled": self.live_root is not None, "busy": bool(fj and not fj.done),
                          "job": fj.snapshot() if fj else None},
                "studio": {"busy": bool(sj and not sj.done), "job": sj.snapshot() if sj else None},
                "jobs": [j.snapshot() for j in sorted(self.jobs.values(), key=lambda j: -j.created)][:10]}

    # ------------------------------------------------------------- forge
    def _new_run_dir(self) -> Path:
        assert self.live_root is not None
        self.live_root.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        cand = self.live_root / f"{LIVE_PREFIX}{stamp}"
        i = 2
        while cand.exists():
            cand = self.live_root / f"{LIVE_PREFIX}{stamp}-{i}"
            i += 1
        return cand

    def forge_command(self, body: ForgeIn, out_dir: Path, progress: Path) -> List[str]:
        cmd = [sys.executable, "-m", "forgebench", "run", "--profile", PROFILE, "--strict",
               "--n", str(body.n_tasks), "--generators", ",".join(dict.fromkeys(body.generators)),
               "--variants", str(body.variants), "--out", str(out_dir), "--progress-jsonl", str(progress),
               "--quiet", "--no-color"]
        if body.seed is not None:
            cmd[cmd.index("--n"):cmd.index("--n")] = ["--seed", str(body.seed)]
        return cmd

    def start_forge(self, body: ForgeIn) -> Job:
        if self.live_root is None:
            raise HTTPException(status_code=503, detail="live forge is not configured on this server (no live root)")
        with self._lock:
            if self.forge_job is not None and not self.forge_job.done:
                raise HTTPException(status_code=409, detail=f"a forge is already running ({self.forge_job.id}); "
                                                            "wait for it or cancel it")
            out_dir = self._new_run_dir()
            out_dir.mkdir(parents=True)
            run_id = out_dir.name
            self.store.hidden.add(run_id)  # a half-written run never shows up in the run switcher
            meta = {"run_id": run_id, "profile": PROFILE, "strict": True, "seed": body.seed, "n_tasks": body.n_tasks,
                    "generators": list(dict.fromkeys(body.generators)), "variants": body.variants,
                    "out_dir": _rel(out_dir)}
            job = Job("forge", meta)
            self.forge_job = job
        self._register(job)
        self._spawn(job, lambda j: self._run_forge(j, body, out_dir))
        return job

    def _run_forge(self, job: Job, body: ForgeIn, out_dir: Path) -> None:
        progress = out_dir / "live_progress.jsonl"
        cmd = self.forge_command(body, out_dir, progress)
        job.push("job", run_id=out_dir.name, command=["forgebench"] + cmd[3:], meta=job.meta)
        env = dict(os.environ, PYTHONIOENCODING="utf-8", NO_COLOR="1", PYTHONUNBUFFERED="1")
        kw: Dict[str, Any] = {}
        if os.name == "nt":
            kw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
                subprocess, "CREATE_NO_WINDOW", 0)
        else:
            kw["start_new_session"] = True
        t0 = time.time()
        proc = subprocess.Popen(cmd, cwd=str(PROJECT_ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, env=env, text=True, encoding="utf-8", errors="replace", **kw)
        job.proc = proc
        out_lines: List[str] = []

        def read_stdout() -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                line = line.rstrip()
                if line:
                    out_lines.append(line)
                    job.push("log", level="STDOUT", msg=line[:600])

        reader = threading.Thread(target=read_stdout, daemon=True)
        reader.start()
        tails = {"progress": [progress, 0, b""], "log": [out_dir / "pipeline.log", 0, b""]}
        last_progress: Dict[str, Any] = {}

        def drain() -> None:
            for key, st in tails.items():
                path, pos, buf = st
                try:
                    if not path.is_file():
                        continue
                    with open(path, "rb") as fh:
                        fh.seek(pos)
                        chunk = fh.read()
                except OSError:
                    continue
                if not chunk:
                    continue
                st[1] = pos + len(chunk)
                data = buf + chunk
                *lines, rest = data.split(b"\n")
                st[2] = rest
                for raw in lines:
                    line = raw.decode("utf-8", errors="replace").rstrip("\r")
                    if not line.strip():
                        continue
                    if key == "log":
                        m = _LOG_RE.match(line)
                        if m:
                            job.push("log", level=m.group(2), msg=m.group(4)[:600], ts=m.group(1)[11:19])
                        else:
                            job.push("log", level="INFO", msg=line[:600])
                        continue
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(rec, dict):
                        continue
                    kind = str(rec.pop("type", "event"))
                    rec.pop("seq", None)
                    rec.pop("ts", None)
                    if kind == "progress":
                        key2 = (rec.get("stage"), rec.get("done"), rec.get("ok"))
                        if last_progress.get("k") == key2:
                            continue
                        last_progress["k"] = key2
                    elif kind == "stage_end":
                        stats = as_dict(rec.get("stats"))
                        rec["stats"] = {k: v for k, v in stats.items() if k not in ("records", "llm_tasks")}
                    elif kind == "run_start":
                        cfg = as_dict(rec.pop("config", None))
                        rec["config"] = {k: cfg.get(k) for k in ("profile", "seed", "n_tasks", "generators",
                                                                 "variants_per_task", "max_mutants", "workers",
                                                                 "solvers")}
                    job.push(kind, **rec)

        deadline = t0 + FORGE_TIMEOUT_S
        while proc.poll() is None:
            drain()
            if time.time() > deadline and not job.cancel_requested:
                job.push("log", level="ERROR", msg=f"forge timed out after {FORGE_TIMEOUT_S}s; stopping it")
                job.cancel_requested = True
                _kill_tree(proc)
            time.sleep(0.15)
        reader.join(timeout=5)
        drain()
        rc = proc.returncode
        run_id = out_dir.name
        manifest: Dict[str, Any] = {}
        try:
            manifest = as_dict(json.loads((out_dir / "run_manifest.json").read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
        duration = round(time.time() - t0, 2)
        if job.cancel_requested:
            self._remove_run(out_dir)
            job.finish("cancelled", run_id=None, exit_code=rc, duration_s=duration)
            return
        status = manifest.get("status")
        counts = as_dict(manifest.get("counts"))
        sha = as_dict(manifest.get("determinism")).get("tasks_sha256")
        result = {"run_id": run_id, "exit_code": rc, "status": status, "duration_s": duration, "counts": counts,
                  "tasks_sha256": sha, "rejected": manifest.get("rejected"),
                  "errors": [str(e)[:300] for e in as_list(manifest.get("errors"))][:5],
                  "open_url": f"/?run={run_id}"}
        self.store.hidden.discard(run_id)
        result["identical_to"] = self._same_sha(sha, run_id) if sha else []
        if rc == 0 and status == "completed":
            job.finish("completed", **result)
        else:
            if not out_lines and not manifest:
                result["errors"] = result["errors"] or ["the run exited before writing a manifest"]
            job.finish("failed", **result)

    def _same_sha(self, sha: str, own_id: str) -> List[str]:
        """Other known runs whose tasks.jsonl has exactly this SHA-256 (evidence of repeatability)."""
        out: List[str] = []
        for rid in self.store.list_ids():
            if rid == own_id:
                continue
            try:
                run = self.store.get(rid)
            except Exception:  # noqa: BLE001
                continue
            if as_dict(run.manifest.get("determinism")).get("tasks_sha256") == sha:
                out.append(rid)
        return out[:6]

    def _remove_run(self, out_dir: Path) -> None:
        """Delete a cancelled live run folder (only ever a live-* folder directly under the live root)."""
        try:
            if (self.live_root is not None and out_dir.parent.resolve() == self.live_root.resolve()
                    and out_dir.name.startswith(LIVE_PREFIX)):
                for _ in range(5):
                    shutil.rmtree(out_dir, ignore_errors=True)
                    if not out_dir.exists():
                        break
                    time.sleep(0.4)
        finally:
            self.store.hidden.discard(out_dir.name)

    def cancel(self, job: Job) -> Dict[str, Any]:
        if job.done:
            return {"ok": False, "state": job.state, "detail": "job already finished"}
        job.cancel_requested = True
        if job.proc is not None:
            _kill_tree(job.proc)
        job.push("log", level="WARNING", msg="cancel requested")
        return {"ok": True, "state": "cancelling"}

    # ------------------------------------------------------------- replay
    def start_replay(self, body: ReplayIn) -> Job:
        try:
            run = self.store.get(body.run_id)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"run not found: {body.run_id}")
        if body.task_id not in run.tasks:
            raise HTTPException(status_code=404, detail=f"task not found: {body.task_id}")
        if not self._replays.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="two proof replays are already running; try again shortly")
        job = self._register(Job("replay", {"run_id": run.id, "task_id": body.task_id}))

        def target(j: Job) -> None:
            try:
                self._run_replay(j, run, body.task_id)
            finally:
                self._replays.release()

        self._spawn(job, target)
        return job

    def _run_replay(self, job: Job, run: Any, tid: str) -> None:
        from forgebench.models import Task, ValidationReport
        from forgebench.sandbox import results as sres
        from forgebench.sandbox.runner import SubprocessRunner
        from forgebench.validate import common
        from forgebench.validate.certificate import check_hashes
        from forgebench.validate.validator import certificate_digest

        t0 = time.perf_counter()
        task = Task.from_dict(run.tasks[tid])
        rep = run.reports.get(tid)
        report = None
        if rep is not None:
            fields = set(ValidationReport.__dataclass_fields__)  # type: ignore[attr-defined]
            report = ValidationReport(**{k: v for k, v in rep.items() if k in fields})
        cert = as_dict(as_dict(report.details if report else None).get("certificate"))
        verdicts = as_dict(cert.get("verdicts"))
        f2p = [str(x) for x in as_list(verdicts.get("fail_to_pass"))]
        p2p = [str(x) for x in as_list(verdicts.get("pass_to_pass"))]
        fw = common.framework_of(task)
        job.push("start", task_id=tid, title=task.title, kind=task.kind.value, language=task.language.value,
                 framework=fw, fail_to_pass=f2p, pass_to_pass=p2p, has_certificate=bool(cert),
                 certificate_sha256=cert.get("certificate_sha256"), command=[str(c) for c in task.tests.command])
        problems: List[str] = []
        notes: List[str] = []
        # 1. content hashes -----------------------------------------------------------
        job.push("phase", name="hashes", status="running", label="Content hashes match the certificate")
        if not cert:
            problems.append("report carries no validity certificate")
        else:
            body_ok = cert.get("certificate_sha256") == certificate_digest(cert)
            job.push("hash", key="certificate_sha256", label="Certificate body", ok=body_ok,
                     certified=cert.get("certificate_sha256"), actual=certificate_digest(cert))
            for key, label, blobs in (("workspace_sha256", "Starting code", task.workspace),
                                      ("reference_sha256", "Reference solution", task.reference_solution),
                                      ("tests_sha256", "Hidden tests", task.tests.files)):
                actual = common.sha256_text(common.canonical_files(blobs))
                job.push("hash", key=key, label=label, certified=cert.get(key), actual=actual,
                         ok=cert.get(key) == actual)
            problems += check_hashes(task, cert)
            for field in ("valid", "reference_passes", "original_fails", "flaky"):
                if report is not None and field in verdicts and bool(verdicts[field]) != bool(getattr(report, field)):
                    problems.append(f"report field {field}={getattr(report, field)} contradicts the certificate")
            if not verdicts.get("valid", report.valid if report else False):
                problems.append("certificate records the task as INVALID")
        job.push("phase", name="hashes", status="done", ok=not problems)
        runner = SubprocessRunner()
        groups = {t: "F2P" for t in f2p}
        groups.update({t: "P2P" for t in p2p if t not in groups})

        def run_phase(name: str, label: str, files: List[Any], expect_f2p: str) -> Tuple[Any, Dict[str, str]]:
            job.push("phase", name=name, status="running", label=label)
            p0 = time.perf_counter()
            res = common.run(runner, files, task.tests.command, task.tests.timeout_s)
            outcomes = sres.test_results(res, fw)
            order = f2p + [t for t in p2p if t not in f2p] + sorted(t for t in outcomes if t not in groups)
            for test in order:
                group = groups.get(test, "other")
                expected = expect_f2p if group == "F2P" else "pass"
                outcome = outcomes.get(test, "missing")
                if group == "other" and name == "original":
                    expected = "any"
                ok = expected == "any" or (outcome == sres.PASSED) == (expected == "pass")
                job.push("test", phase=name, test_id=test, group=group, expected=expected, outcome=outcome, ok=ok)
            job.push("phase", name=name, status="done", passed=bool(res.passed),
                     seconds=round(time.perf_counter() - p0, 2), source=sres.outcome_source(res))
            return res, outcomes

        orig, orig_out = run_phase("original", "Starting state: FAIL_TO_PASS tests must fail",
                                   common.run_files(task, []), "fail")
        ref, ref_out = run_phase("reference", "Reference solution: every test must pass",
                                 common.run_files(task, task.reference_solution), "pass")
        # 4. verdict (same rules as forgebench.validate.certificate.verify) -------------
        if not ref.passed:
            bad = sorted(t for t, o in ref_out.items() if o in (sres.FAILED, sres.ERROR))
            problems.append("reference solution no longer passes the hidden tests"
                            + (f" (failing: {', '.join(bad[:5])})" if bad else ""))
        if orig.passed:
            problems.append("untouched workspace now passes the hidden tests")
        if f2p and (ref_out or orig_out):
            not_fixed = [t for t in f2p if ref_out.get(t) != sres.PASSED]
            not_failing = [t for t in f2p if orig_out.get(t) == sres.PASSED]
            if not_fixed and ref.passed:
                problems.append("certified FAIL_TO_PASS tests missing after the reference: " + ", ".join(not_fixed[:5]))
            if not_failing:
                problems.append("certified FAIL_TO_PASS tests now pass on the untouched workspace: "
                                + ", ".join(not_failing[:5]))
        p2p_broken = [t for t in p2p if orig_out and orig_out.get(t) not in (sres.PASSED, None)]
        if p2p_broken:
            notes.append(f"{len(p2p_broken)} PASS_TO_PASS test(s) did not pass on the starting state")
        ok = not problems
        summary = {"ok": ok, "problems": problems[:20], "notes": notes,
                   "f2p_failed_before": sum(1 for t in f2p if orig_out.get(t) != sres.PASSED),
                   "f2p_passed_after": sum(1 for t in f2p if ref_out.get(t) == sres.PASSED),
                   "p2p_passed_after": sum(1 for t in p2p if ref_out.get(t) == sres.PASSED),
                   "f2p": len(f2p), "p2p": len(p2p), "seconds": round(time.perf_counter() - t0, 2)}
        job.push("verdict", **summary)
        job.finish("completed", **summary)

    # ------------------------------------------------------------- studio
    def start_studio(self, body: StudioIn) -> Job:
        opts = self.options()["studio"]
        repo: Optional[Path] = None
        if body.repo_path:
            if body.generator not in ("repo_bug", "repo_feature"):
                raise HTTPException(status_code=422, detail="bring-your-own codebase works with repo_bug or repo_feature")
            try:
                repo = validate_repo_path(body.repo_path)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc))
            if body.generator == "repo_feature" and not (repo / "features").is_dir():
                raise HTTPException(status_code=422, detail="repo_feature needs a features/ folder with feature "
                                                            "packs in your project; use repo_bug for any codebase")
        else:
            ids = {d["id"] for d in opts["domains"].get(body.generator, [])}
            if body.domain is not None and (not _DOMAIN_RE.match(body.domain) or body.domain not in ids):
                raise HTTPException(status_code=422, detail=f"unknown domain {body.domain!r} for {body.generator}")
        known = {v["id"] for v in opts["variators"]}
        bad = [v for v in body.variators if not _VARIATOR_RE.match(v) or v not in known]
        if bad:
            raise HTTPException(status_code=422, detail=f"unknown variator(s): {bad[:3]}")
        with self._lock:
            if self.studio_job is not None and not self.studio_job.done:
                raise HTTPException(status_code=409, detail="the studio is already minting a task; wait for it")
            meta = body.model_dump()
            meta["repo_path"] = str(repo) if repo else None
            meta["kind"] = KIND_OF_GENERATOR[body.generator]
            job = Job("studio", meta)
            self.studio_job = job
        self._register(job)
        self._spawn(job, lambda j: self._run_studio(j, body, repo))
        return job

    def _build_generator(self, body: StudioIn, repo: Optional[Path]) -> Any:
        g = body.generator
        if g in ("synthetic", "spec"):
            lang, _, name = (body.domain or "").partition(":")
            if g == "synthetic":
                from forgebench.generators.synthetic import SyntheticBugGenerator

                gen = SyntheticBugGenerator(languages=[lang] if lang else None, n_bugs=body.n_bugs)
            else:
                from forgebench.generators.spec import SpecFeatureGenerator

                gen = SpecFeatureGenerator(languages=[lang] if lang else None)
            if name:
                gen.modules = [m for m in gen.modules if m.name == name and m.language == lang]
            return gen
        if g == "repo_feature":
            from forgebench.generators.repo_feature import RepoFeatureGenerator

            if repo is not None:
                return RepoFeatureGenerator(repos=[str(repo)])
            return RepoFeatureGenerator(templates=[body.domain] if body.domain else None)
        from forgebench.generators.repo_bug import RepoBugGenerator
        from forgebench.generators.repo_utils import SEEDS_REPOS_DIR

        if repo is not None:
            return RepoBugGenerator(repo_paths=[repo])
        return RepoBugGenerator(repo_paths=[SEEDS_REPOS_DIR / body.domain] if body.domain else None)

    def _run_studio(self, job: Job, body: StudioIn, repo: Optional[Path]) -> None:
        from forgebench.config import PipelineConfig
        from forgebench.pipeline import Pipeline

        t0 = time.perf_counter()
        overrides: Dict[str, Any] = {"allow_fallbacks": False, "workers": 2, "seed": body.seed,
                                     "variants_per_task": body.variants}
        if body.variators:
            overrides["variators"] = list(body.variators)
        cfg = PipelineConfig.load(profile=PROFILE, overrides=overrides)
        pipe = Pipeline(cfg)
        where = f"your codebase {repo.name}" if repo else (body.domain or "the seed library")
        job.push("phase", name="generate", status="running",
                 label=f"{body.generator} generator on {where} (seed {body.seed})")
        p0 = time.perf_counter()
        gen = self._build_generator(body, repo)
        tasks = list(gen.generate(1, seed=body.seed) or [])
        if not tasks:
            job.push("phase", name="generate", status="done", ok=False, seconds=round(time.perf_counter() - p0, 2))
            reason = "the generator found no task for these settings"
            rejected = getattr(gen, "rejected", None)
            if rejected:
                reason += f" ({len(rejected)} candidate(s) failed verification)"
            job.finish("failed", error=reason)
            return
        task = pipe._apply_overrides(tasks[0])
        task.source.setdefault("generator", body.generator)
        job.push("phase", name="generate", status="done", ok=True, seconds=round(time.perf_counter() - p0, 2))
        job.push("task", task=_task_card(task))
        job.push("phase", name="validate", status="running",
                 label="Proof gate: reference passes, starting code fails, mutation score, certificate")
        p0 = time.perf_counter()
        report = pipe._validate_one(task)
        if report.valid:
            pipe._record_validation(task, report)
        proof = _proof(report, time.perf_counter() - p0)
        job.push("proof", task_id=task.task_id, **proof)
        job.push("phase", name="validate", status="done", ok=proof["valid"], seconds=proof["seconds"])
        variants_out: List[Dict[str, Any]] = []
        if proof["valid"] and body.variants > 0:
            job.push("phase", name="vary", status="running",
                     label=f"{body.variants} variant(s)" + (f" via {', '.join(body.variators)}" if body.variators else ""))
            p0 = time.perf_counter()
            children = pipe.vary([task])
            job.push("phase", name="vary", status="done", ok=bool(children), count=len(children),
                     seconds=round(time.perf_counter() - p0, 2))
            for child in children:
                card = _task_card(child)
                job.push("variant", task=card)
                v0 = time.perf_counter()
                vrep = pipe._validate_one_variant(child)
                vp = _proof(vrep, time.perf_counter() - v0)
                job.push("variant_proof", task_id=child.task_id, **vp)
                variants_out.append({"task_id": child.task_id, "valid": vp["valid"],
                                     "variator": as_dict(card.get("variation")).get("variator")})
        job.finish("completed", task_id=task.task_id, valid=proof["valid"], mutation_score=proof["mutation_score"],
                   variants=variants_out, seconds=round(time.perf_counter() - t0, 2))


def _rel(p: Path) -> str:
    try:
        return p.resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return p.name


# ------------------------------------------------------------------ router

def build_live_router(store: RunStore, live_root: Optional[str] = None) -> Tuple[APIRouter, LiveManager]:
    """``APIRouter`` with every ``/api/live`` route plus its :class:`LiveManager`."""
    mgr = LiveManager(store, live_root)
    r = APIRouter(prefix="/api/live", tags=["live"], dependencies=[Depends(require_local)])

    @r.get("/status")
    def live_status() -> Dict[str, Any]:
        return mgr.status()

    @r.get("/options")
    def live_options() -> Dict[str, Any]:
        return mgr.options()

    @r.post("/forge", status_code=202)
    def forge(body: Optional[ForgeIn] = None) -> Dict[str, Any]:
        return {"job": mgr.start_forge(body or ForgeIn()).snapshot()}

    @r.post("/replay", status_code=202)
    def replay(body: ReplayIn) -> Dict[str, Any]:
        return {"job": mgr.start_replay(body).snapshot()}

    @r.post("/studio", status_code=202)
    def studio(body: StudioIn) -> Dict[str, Any]:
        return {"job": mgr.start_studio(body).snapshot()}

    @r.get("/jobs/{job_id}")
    def job_info(job_id: str) -> Dict[str, Any]:
        return mgr.get(job_id).snapshot()

    @r.post("/jobs/{job_id}/cancel")
    def job_cancel(job_id: str) -> Dict[str, Any]:
        job = mgr.get(job_id)
        if job.kind != "forge":
            raise HTTPException(status_code=422, detail="only a forge can be cancelled")
        return mgr.cancel(job)

    @r.get("/jobs/{job_id}/events")
    async def job_events(job_id: str, request: Request, since: int = -1) -> StreamingResponse:
        """Server-Sent Events: replays the job's events after ``since`` (or ``Last-Event-ID``), then follows."""
        job = mgr.get(job_id)
        start = since
        hdr = request.headers.get("last-event-id")
        if hdr and hdr.strip().lstrip("-").isdigit():
            start = max(start, int(hdr))

        async def gen():
            idx = max(0, start + 1)
            beat = time.monotonic()
            yield "retry: 1500\n\n"
            while True:
                evs = job.events[idx:]
                for ev in evs:
                    yield _sse(ev)
                idx += len(evs)
                if job.done and idx >= len(job.events):
                    break
                if evs:
                    beat = time.monotonic()
                elif time.monotonic() - beat > SSE_HEARTBEAT_S:
                    beat = time.monotonic()
                    yield ": keep-alive\n\n"
                if await request.is_disconnected():
                    break
                await asyncio.sleep(SSE_POLL_S)

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no",
                                          "Connection": "keep-alive"})

    return r, mgr
