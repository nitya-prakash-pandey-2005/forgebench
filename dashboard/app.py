"""ForgeBench dashboard backend (FastAPI).

SPEC section 6::

    create_app(runs_root: str = "out/runs") -> FastAPI
    serve(runs_root="out/runs", host="127.0.0.1", port=8765)

JSON API under ``/api`` (runs, overview, tasks, task detail, pipeline flow, families,
galaxy, models, contamination, evidence, integrity, log, review queue) and the
prebuilt single-page app from ``dashboard/web/dist`` for every other path (SPA
fallback). Review decisions are appended to ``<run_dir>/review.jsonl``.

Run it::

    python -m dashboard --runs out/runs --port 8765
"""
from __future__ import annotations

import argparse
import logging
import re
import sys
import threading
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field
from starlette.middleware.gzip import GZipMiddleware

from . import __version__
from . import analytics as A
from .review import DECISIONS, MAX_NOTE, MAX_REVIEWER, ReviewLog
from .store import DOWNLOAD_SUFFIXES, Run, RunStore, as_dict, as_list, run_brief

log = logging.getLogger("forgebench.dashboard")

WEB_DIST = Path(__file__).resolve().parent / "web" / "dist"
FILTER_FIELDS = ("kind", "language", "origin", "status", "difficulty", "tier", "review", "family_id",
                 "generator", "bug_type")
SORT_FIELDS = {"id", "title", "kind", "language", "origin", "status", "difficulty", "tier", "mutation_score",
               "pass_rate", "contamination", "irt_b", "n_tests", "n_files", "n_requirements", "children",
               "family_id", "distance", "bug_type", "generator", "review"}
MEDIA = {".json": "application/json", ".jsonl": "application/x-ndjson", ".md": "text/markdown; charset=utf-8",
         ".log": "text/plain; charset=utf-8", ".txt": "text/plain; charset=utf-8", ".csv": "text/csv; charset=utf-8",
         ".parquet": "application/octet-stream"}
_LOG_RE = re.compile(r"^(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(?:[,.]\d+)?)\s+(DEBUG|INFO|WARNING|ERROR|CRITICAL)\s+([\w.\-]+):\s?(.*)$")

NOT_BUILT_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>ForgeBench dashboard</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#07080d;color:#e8e9f0;
font:16px/1.6 system-ui,sans-serif}main{max-width:640px;padding:32px}code{background:#151826;padding:2px 6px;
border-radius:6px}a{color:#ff9a5a}</style></head><body><main><h1>ForgeBench dashboard</h1>
<p>The API is running, but the front-end bundle <code>dashboard/web/dist</code> was not found.</p>
<p>Build it once with <code>cd dashboard/web &amp;&amp; npm install &amp;&amp; npm run build</code>, then reload.</p>
<p>Meanwhile the JSON API is available: <a href="/api/runs">/api/runs</a>, <a href="/docs">/docs</a>.</p>
</main></body></html>"""


class ReviewIn(BaseModel):
    task_id: str = Field(min_length=1, max_length=256)
    decision: str = Field(min_length=1, max_length=16)
    note: str = Field(default="", max_length=MAX_NOTE)
    reviewer: str = Field(default="reviewer", max_length=MAX_REVIEWER)


VERIFY_MAX_TASKS = 8


class VerifyIn(BaseModel):
    task_ids: Optional[List[str]] = Field(default=None, max_length=VERIFY_MAX_TASKS)
    limit: int = Field(default=3, ge=1, le=VERIFY_MAX_TASKS)


def _load_verifier():
    """Return ``(forgebench.validate.certificate.verify, None)`` or ``(None, reason)`` (import-guarded)."""
    try:
        from forgebench.validate import certificate as cert_mod  # type: ignore
    except Exception as exc:  # module missing or broken: the UI shows "unavailable"
        return None, f"forgebench.validate.certificate unavailable ({type(exc).__name__}: {str(exc)[:160]})"
    fn = getattr(cert_mod, "verify", None)
    if not callable(fn):
        return None, "forgebench.validate.certificate has no verify()"
    return fn, None


def _verify_one(fn, run: Run, tid: str) -> Dict[str, Any]:
    """Re-check one task's certificate with F4's verifier; never raises."""
    import time

    t0 = time.perf_counter()
    rep = run.reports.get(tid)
    out: Dict[str, Any] = {"task_id": tid, "title": (run.tasks.get(tid) or {}).get("title"), "ok": False,
                           "problems": [], "has_certificate": bool(as_dict(as_dict((rep or {}).get("details"))
                                                                           .get("certificate")))}
    try:
        from forgebench.models import Task, ValidationReport  # type: ignore
        from forgebench.sandbox.runner import SubprocessRunner  # type: ignore

        task = Task.from_dict(run.tasks[tid])
        report = None
        if rep is not None:
            fields = set(ValidationReport.__dataclass_fields__)  # type: ignore[attr-defined]
            report = ValidationReport(**{k: v for k, v in rep.items() if k in fields})
        ok, problems = fn(task, report, SubprocessRunner())
        out["ok"] = bool(ok)
        out["problems"] = [str(p)[:500] for p in as_list(problems)][:50]
    except Exception as exc:
        out["problems"] = [f"verifier error: {type(exc).__name__}: {str(exc)[:300]}"]
    out["duration_s"] = round(time.perf_counter() - t0, 3)
    return out


def _split(v: Optional[str]) -> List[str]:
    return [x.strip() for x in (v or "").split(",") if x.strip()]


def _sort_key(field: str):
    def key(row: Dict[str, Any]):
        v = row.get(field)
        if v is None:
            return (1, 0, "")
        if isinstance(v, bool):
            return (0, int(v), "")
        if isinstance(v, (int, float)):
            return (0, float(v), "")
        return (0, 0, str(v).lower())
    return key


def create_app(runs_root: str = "out/runs", live_root: Optional[str] = None) -> FastAPI:
    """Build the dashboard app for the run folders under ``runs_root`` (or one run folder).

    ``live_root``: folder where the live forge writes ``live-*`` runs (``None`` = live forge off).
    """
    store = RunStore(runs_root)
    app = FastAPI(title="ForgeBench dashboard", version=__version__,
                  description="Proof-carrying coding task factory: run explorer API")
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.state.store = store
    app.state.dist = WEB_DIST
    review_logs: Dict[str, ReviewLog] = {}
    logs_lock = threading.Lock()

    # ------------------------------------------------------------ helpers
    def get_run(run_id: str) -> Run:
        try:
            return store.get(run_id)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"run not found: {run_id}")

    def review_log(run: Run) -> ReviewLog:
        key = str(run.path.resolve())
        with logs_lock:
            rl = review_logs.get(key)
            if rl is None:
                rl = review_logs[key] = ReviewLog(run.path)
            return rl

    def review_counts(run: Run) -> Dict[str, Any]:
        universe = [r["id"] for r in A.all_rows(run) if r["status"] in ("exported", "valid")]
        return review_log(run).counts(universe)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):  # pragma: no cover - defensive
        log.error("dashboard error on %s: %s\n%s", request.url.path, exc, traceback.format_exc())
        return JSONResponse(status_code=500, content={"error": type(exc).__name__, "detail": str(exc)[:500]})

    # ------------------------------------------------------------ runs
    @app.get("/api/health")
    def health() -> Dict[str, Any]:
        ids = store.list_ids()
        return {"ok": True, "version": __version__, "runs": len(ids), "latest": ids[0] if ids else None,
                "runs_root": store.root.name or str(store.root), "spa_built": (app.state.dist / "index.html").is_file()}

    @app.get("/api/runs")
    def runs() -> Dict[str, Any]:
        items = store.list_runs()
        return {"runs": items, "latest": items[0]["id"] if items else None}

    @app.get("/api/runs/{run_id}")
    def run_info(run_id: str) -> Dict[str, Any]:
        run = get_run(run_id)
        files = []
        for p in sorted(run.path.iterdir()):
            if p.is_file() and p.suffix in DOWNLOAD_SUFFIXES:
                files.append({"name": p.name, "bytes": p.stat().st_size})
        for sub in ("stages", "analysis"):
            d = run.path / sub
            if d.is_dir():
                for p in sorted(d.iterdir()):
                    if p.is_file() and p.suffix in DOWNLOAD_SUFFIXES:
                        files.append({"name": f"{sub}/{p.name}", "bytes": p.stat().st_size})
        return {"id": run.id, "brief": run_brief(run), "path": run.display_path(), "summary": run.summary,
                "summary_source": run.summary_source, "manifest": run.manifest, "files": files,
                "extras": sorted(run.extras), "warnings": run.warnings[:100], "review": review_counts(run)}

    @app.get("/api/runs/{run_id}/overview")
    def run_overview(run_id: str) -> Dict[str, Any]:
        run = get_run(run_id)
        return A.overview(run, review_counts(run))

    # ------------------------------------------------------------ tasks
    @app.get("/api/runs/{run_id}/tasks")
    def tasks(run_id: str, offset: int = Query(0, ge=0), limit: int = Query(200, ge=0, le=20000),
              q: Optional[str] = None, kind: Optional[str] = None, language: Optional[str] = None,
              origin: Optional[str] = None, status: Optional[str] = None, difficulty: Optional[str] = None,
              tier: Optional[str] = None, review: Optional[str] = None, family_id: Optional[str] = None,
              generator: Optional[str] = None, bug_type: Optional[str] = None, tag: Optional[str] = None,
              sort: Optional[str] = None, order: str = Query("asc", pattern="^(asc|desc)$")) -> Dict[str, Any]:
        run = get_run(run_id)
        latest = review_log(run).latest()
        rows = []
        for r in A.all_rows(run):
            dec = latest.get(r["id"])
            rows.append({**r, "review": dec["decision"] if dec else None})
        filters = {"kind": kind, "language": language, "origin": origin, "status": status,
                   "difficulty": difficulty, "tier": tier, "review": review, "family_id": family_id,
                   "generator": generator, "bug_type": bug_type}
        active = {k: set(_split(v)) for k, v in filters.items() if _split(v)}
        tags = set(_split(tag))
        needle = (q or "").strip().lower()

        def match(r: Dict[str, Any], skip: Optional[str] = None) -> bool:
            for k, allowed in active.items():
                if k == skip:
                    continue
                val = r.get(k)
                key = "pending" if (k == "review" and val is None) else ("none" if val is None else str(val))
                if key not in allowed:
                    return False
            if tags and not tags.intersection(r.get("tags") or []):
                return False
            if needle:
                hay = " ".join(str(r.get(f) or "") for f in ("id", "title", "bug_type", "generator", "family_id",
                                                             "variator", "domain", "repo"))
                hay = (hay + " " + " ".join(r.get("tags") or [])).lower()
                if needle not in hay:
                    prompt = str((run.tasks.get(r["id"]) or {}).get("prompt") or "").lower()
                    if needle not in prompt:
                        return False
            return True

        filtered = [r for r in rows if match(r)]
        facets: Dict[str, Dict[str, int]] = {}
        for f in FILTER_FIELDS:
            if f == "family_id":
                continue
            counts: Dict[str, int] = {}
            for r in rows:
                if not match(r, skip=f):
                    continue
                v = r.get(f)
                key = "pending" if (f == "review" and v is None) else ("none" if v is None else str(v))
                counts[key] = counts.get(key, 0) + 1
            facets[f] = dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))
        if sort:
            if sort not in SORT_FIELDS:
                raise HTTPException(status_code=422, detail=f"cannot sort by {sort!r}")
            filtered.sort(key=_sort_key(sort), reverse=(order == "desc"))
            if order == "desc":  # keep missing values last
                filtered.sort(key=lambda r: r.get(sort) is None)
        total = len(filtered)
        page = filtered[offset:] if limit == 0 else filtered[offset:offset + limit]
        return {"total": total, "all": len(rows), "offset": offset, "limit": limit, "items": page,
                "facets": facets}

    @app.get("/api/runs/{run_id}/tasks/{task_id}")
    def task(run_id: str, task_id: str) -> Dict[str, Any]:
        run = get_run(run_id)
        if task_id not in run.tasks:
            raise HTTPException(status_code=404, detail=f"task not found: {task_id}")
        detail = A.task_detail(run, task_id)
        rl = review_log(run)
        detail["review"] = {"latest": rl.latest().get(task_id), "history": rl.history(task_id, limit=50)}
        return detail

    # ------------------------------------------------------------ analytics views
    @app.get("/api/runs/{run_id}/pipeline")
    def pipeline(run_id: str) -> Dict[str, Any]:
        return A.pipeline(get_run(run_id))

    @app.get("/api/runs/{run_id}/families")
    def families(run_id: str) -> Dict[str, Any]:
        return A.families(get_run(run_id))

    @app.get("/api/runs/{run_id}/families/{family_id}")
    def family(run_id: str, family_id: str) -> Dict[str, Any]:
        tree = A.family_tree(get_run(run_id), family_id)
        if tree is None:
            raise HTTPException(status_code=404, detail=f"family not found: {family_id}")
        return tree

    @app.get("/api/runs/{run_id}/galaxy")
    def galaxy(run_id: str) -> Dict[str, Any]:
        return A.galaxy(get_run(run_id))

    @app.get("/api/runs/{run_id}/models")
    def models(run_id: str) -> Dict[str, Any]:
        return A.models(get_run(run_id))

    @app.get("/api/runs/{run_id}/contamination")
    def contamination(run_id: str) -> Dict[str, Any]:
        return A.contamination(get_run(run_id))

    @app.get("/api/runs/{run_id}/evidence")
    def evidence(run_id: str) -> Dict[str, Any]:
        return A.evidence(get_run(run_id))

    @app.get("/api/runs/{run_id}/integrity")
    def integrity(run_id: str) -> Dict[str, Any]:
        return A.integrity(get_run(run_id))

    @app.get("/api/runs/{run_id}/log")
    def run_log(run_id: str, tail: int = Query(300, ge=1, le=5000)) -> Dict[str, Any]:
        run = get_run(run_id)
        p = run.path / "pipeline.log"
        if not p.is_file():
            return {"lines": [], "size": 0, "available": False}
        size = p.stat().st_size
        with open(p, "rb") as fh:
            fh.seek(max(0, size - 512 * 1024))
            text = fh.read().decode("utf-8", errors="replace")
        raw_lines = text.splitlines()[-tail:]
        lines = []
        for ln in raw_lines:
            m = _LOG_RE.match(ln)
            if m:
                lines.append({"ts": m.group(1), "level": m.group(2), "logger": m.group(3), "msg": m.group(4)})
            elif lines:
                lines[-1]["msg"] += "\n" + ln
            else:
                lines.append({"ts": None, "level": None, "logger": None, "msg": ln})
        return {"lines": lines, "size": size, "available": True}

    # ------------------------------------------------------------ live factory (dashboard/live.py)
    from .live import build_live_router

    live_router, app.state.live = build_live_router(store, live_root)
    app.include_router(live_router)

    # ------------------------------------------------------------ copilot + dataset builder (dashboard/copilot.py, builder.py)
    from .builder import router as builder_router
    from .copilot import router as copilot_router

    app.include_router(copilot_router)
    app.include_router(builder_router)

    # ------------------------------------------------------------ certificate re-check
    @app.get("/api/verify/status")
    def verify_status() -> Dict[str, Any]:
        fn, reason = _load_verifier()
        return {"available": fn is not None, "reason": reason, "max_tasks": VERIFY_MAX_TASKS}

    @app.post("/api/runs/{run_id}/verify")
    def verify(run_id: str, body: Optional[VerifyIn] = None) -> Dict[str, Any]:
        run = get_run(run_id)
        body = body or VerifyIn()
        integ = A.integrity(run)
        ids = [t for t in (body.task_ids or []) if t]
        unknown = [t for t in ids if t not in run.tasks]
        if unknown:
            raise HTTPException(status_code=404, detail=f"task not found: {unknown[0]}")
        if not ids:  # default sample: tasks that carry a certificate first, then valid ones (sorted, deterministic)
            with_cert = sorted(t for t, rep in run.reports.items()
                               if t in run.tasks and as_dict(as_dict(rep.get("details")).get("certificate")))
            valid = sorted(t for t, rep in run.reports.items() if t in run.tasks and rep.get("valid"))
            ids = (with_cert or valid)[:max(1, min(body.limit, VERIFY_MAX_TASKS))]
        ids = ids[:VERIFY_MAX_TASKS]
        base = {"run_id": run.id, "integrity": {k: integ.get(k) for k in
                                                ("checked", "ok", "all_ok", "tasks_match", "tasks_sha256")}}
        fn, reason = _load_verifier()
        if fn is None:
            return {**base, "available": False, "reason": reason, "results": [], "verified": 0, "passed": 0}
        results = [_verify_one(fn, run, tid) for tid in ids]
        return {**base, "available": True, "reason": None, "results": results, "verified": len(results),
                "passed": sum(1 for r in results if r["ok"])}

    # ------------------------------------------------------------ review queue
    @app.get("/api/runs/{run_id}/review")
    def review_get(run_id: str) -> Dict[str, Any]:
        run = get_run(run_id)
        rl = review_log(run)
        latest = rl.latest()
        return {"counts": review_counts(run), "queue": A.review_queue(run, latest),
                "history": rl.history(limit=200), "decisions": list(DECISIONS), "file": "review.jsonl"}

    @app.post("/api/runs/{run_id}/review")
    def review_post(run_id: str, body: ReviewIn) -> Dict[str, Any]:
        run = get_run(run_id)
        if body.decision not in DECISIONS:
            raise HTTPException(status_code=422, detail=f"decision must be one of {list(DECISIONS)}")
        if body.task_id not in run.tasks:
            raise HTTPException(status_code=404, detail=f"task not found: {body.task_id}")
        rec = review_log(run).append(run.id, body.task_id, body.decision, body.note, body.reviewer)
        return {"ok": True, "record": rec, "counts": review_counts(run)}

    @app.get("/api/runs/{run_id}/review/approved.jsonl")
    def review_approved(run_id: str) -> Response:
        run = get_run(run_id)
        approved = {tid for tid, r in review_log(run).latest().items() if r.get("decision") == "approve"}
        lines = []
        swe = run.path / "swebench_format.jsonl"
        seen = set()
        if swe.is_file():
            from .store import read_jsonl
            for rec in read_jsonl(swe):
                if rec.get("instance_id") in approved:
                    lines.append(rec)
                    seen.add(rec.get("instance_id"))
        import json as _json
        body = "".join(_json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in lines)
        missing = sorted(approved - seen)
        headers = {"Content-Disposition": f'attachment; filename="{run.id}-approved.jsonl"',
                   "X-Approved-Total": str(len(approved)), "X-Approved-Exported": str(len(lines)),
                   "X-Approved-Missing": str(len(missing))}
        return Response(content=body, media_type="application/x-ndjson", headers=headers)

    # ------------------------------------------------------------ raw files
    @app.get("/api/runs/{run_id}/files/{name:path}")
    def run_file(run_id: str, name: str) -> Response:
        run = get_run(run_id)
        parts = Path(name).parts
        if (not parts or len(parts) > 2 or any(p in ("..", ".") or p.startswith(".") for p in parts)
                or (len(parts) == 2 and parts[0] not in ("stages", "analysis"))):
            raise HTTPException(status_code=404, detail="file not found")
        p = (run.path / name).resolve()
        try:
            p.relative_to(run.path.resolve())
        except ValueError:
            raise HTTPException(status_code=404, detail="file not found")
        if not p.is_file() or p.suffix not in DOWNLOAD_SUFFIXES:
            raise HTTPException(status_code=404, detail="file not found")
        return FileResponse(p, media_type=MEDIA.get(p.suffix, "application/octet-stream"), filename=p.name)

    # ------------------------------------------------------------ SPA
    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str) -> Response:
        if full_path.startswith("api/") or full_path == "api":
            return JSONResponse(status_code=404, content={"detail": f"unknown API route: /{full_path}"})
        dist: Path = app.state.dist
        index = dist / "index.html"
        if full_path:
            try:
                cand = (dist / full_path).resolve()
                cand.relative_to(dist.resolve())
            except (ValueError, OSError):
                cand = None
            if cand is not None and cand.is_file():
                cache = ("public, max-age=31536000, immutable" if full_path.startswith("assets/")
                         else "public, max-age=3600")
                return FileResponse(cand, headers={"Cache-Control": cache})
        if index.is_file():
            return FileResponse(index, media_type="text/html", headers={"Cache-Control": "no-cache"})
        return HTMLResponse(NOT_BUILT_HTML, status_code=200)

    return app


def serve(runs_root: str = "out/runs", host: str = "127.0.0.1", port: int = 8765,
          live_root: Optional[str] = None) -> None:
    """Run the dashboard with uvicorn (blocking). Ctrl-C to stop. Live forge runs go to ``live_root``
    (default ``out/runs``)."""
    import uvicorn

    from .live import DEFAULT_LIVE_ROOT

    app = create_app(runs_root, live_root=live_root or str(DEFAULT_LIVE_ROOT))
    n = len(app.state.store.list_ids())
    built = (WEB_DIST / "index.html").is_file()
    print(f"ForgeBench dashboard -> http://{host}:{port}  ({n} run(s) under {runs_root})", flush=True)
    if not built:
        print("  front-end bundle missing: cd dashboard/web && npm install && npm run build", flush=True)
    uvicorn.run(app, host=host, port=int(port), log_level="warning")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m dashboard", description="ForgeBench dashboard server")
    ap.add_argument("--runs", default="out/runs", help="folder with run folders, or one run folder")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args(argv)
    serve(args.runs, args.host, args.port)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
