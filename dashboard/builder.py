"""Dataset builder: filter a run's shipped tasks into a subset, preview its quality, export it.

Routes (APIRouter, included by ``dashboard.app``)::

    GET /api/runs/{run_id}/builder/preview         filtered counts, facets, composition, quality summary, sample
    GET /api/runs/{run_id}/builder/export/tasks    tasks.jsonl subset (lines byte-identical to the run's tasks.jsonl)
    GET /api/runs/{run_id}/builder/export/swebench SWE-bench JSONL subset
    GET /api/runs/{run_id}/builder/export/hf       zip: HF-datasets folder + MANIFEST.json (per-file SHA-256,
                                                   source run's tasks.jsonl SHA-256 and determinism record)

Filters are query parameters (comma-separated values = OR within a field, AND across fields), named like the
task explorer's URL parameters: ``kind, language, difficulty, generator, tier, origin, domain, bug_type`` plus
``min_mutation, max_mutation`` (0..1), ``outcome`` (``solved`` | ``unsolved``, by graded = non-control solvers)
with optional ``solver`` (restrict the outcome to one solver), and ``q`` (text search). ``tier=base`` selects
base tasks (no variation tier). Exports are deterministic: the same filters give the same bytes.
"""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from . import analytics as A
from .store import CONTROL_SOLVERS, Run, RunStore, as_dict, as_list

router = APIRouter(tags=["builder"])

FACETS = ("kind", "language", "difficulty", "generator", "tier", "origin", "domain", "bug_type")
MANIFEST_SCHEMA = "forgebench.subset-manifest/v1"
ZIP_DATE = (2026, 1, 1, 0, 0, 0)  # fixed timestamp -> byte-identical zips for identical selections


# ------------------------------------------------------------------ selection
def _split(v: Optional[str]) -> List[str]:
    return [x.strip() for x in (v or "").split(",") if x.strip()]


def _facet_value(r: Dict[str, Any], key: str) -> str:
    if key == "tier":
        return str(r.get("tier") or "base")
    if key == "origin":
        return "variant" if r.get("origin") == "variant" else "base"
    v = r.get(key)
    return "none" if v is None else str(v)


def shipped_rows(run: Run) -> List[Dict[str, Any]]:
    rows = A.all_rows(run)
    out = [r for r in rows if r["status"] == "exported"]
    return out or [r for r in rows if r["valid"]]


def graded_outcomes(run: Run, solver: Optional[str] = None) -> Dict[str, Tuple[int, int]]:
    """task id -> (passed attempts, attempts) over graded (non-control) solvers, or one named solver."""
    out: Dict[str, List[int]] = {}
    for tid, cal in run.calibrations.items():
        for a in as_list(cal.get("attempts")):
            if not isinstance(a, dict):
                continue
            name = str(a.get("solver") or "?")
            if solver is not None:
                if name != solver:
                    continue
            elif name.split(":")[0] in CONTROL_SOLVERS:
                continue
            c = out.setdefault(tid, [0, 0])
            c[0] += 1 if a.get("passed") else 0
            c[1] += 1
    return {k: (v[0], v[1]) for k, v in out.items()}


class Selection:
    def __init__(self, params: Dict[str, Any]) -> None:
        self.sets = {k: set(_split(params.get(k))) for k in FACETS if _split(params.get(k))}
        self.min_mutation = params.get("min_mutation")
        self.max_mutation = params.get("max_mutation")
        self.outcome = params.get("outcome") or None
        self.solver = params.get("solver") or None
        self.q = (params.get("q") or "").strip().lower()

    def as_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {k: sorted(v) for k, v in sorted(self.sets.items())}
        for k in ("min_mutation", "max_mutation", "outcome", "solver"):
            if getattr(self, k) is not None:
                out[k] = getattr(self, k)
        if self.q:
            out["q"] = self.q
        return out

    def match(self, run: Run, r: Dict[str, Any], outcomes: Dict[str, Tuple[int, int]], skip: Optional[str] = None) -> bool:
        for k, allowed in self.sets.items():
            if k != skip and _facet_value(r, k) not in allowed:
                return False
        ms = r.get("mutation_score")
        if self.min_mutation is not None and (ms is None or ms < self.min_mutation - 1e-9):
            return False
        if self.max_mutation is not None and (ms is None or ms > self.max_mutation + 1e-9):
            return False
        if self.outcome in ("solved", "unsolved") and skip != "outcome":
            x, n = outcomes.get(r["id"], (0, 0))
            if self.outcome == "solved" and x == 0:
                return False
            if self.outcome == "unsolved" and (x > 0 or (self.solver is not None and n == 0)):
                return False
        if self.q:
            t = run.tasks.get(r["id"]) or {}
            hay = f"{r['id']} {r['title']} {r.get('domain') or ''} {' '.join(r.get('tags') or [])}".lower()
            if self.q not in hay and self.q not in str(t.get("prompt") or "").lower():
                return False
        return True


def select(run: Run, sel: Selection) -> List[Dict[str, Any]]:
    outcomes = graded_outcomes(run, sel.solver)
    return sorted((r for r in shipped_rows(run) if sel.match(run, r, outcomes)), key=lambda r: r["id"])


# ------------------------------------------------------------------ quality summary
def _mean(xs: Iterable[float]) -> Optional[float]:
    vals = [float(x) for x in xs]
    return round(sum(vals) / len(vals), 4) if vals else None


def quality(run: Run, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    from forgebench.report.export import per_test_lists  # local import: dashboard must load without it

    ids = [r["id"] for r in rows]
    f2p = p2p = ac_total = ac_mapped = certs = 0
    for tid in ids:
        t = run.tasks.get(tid) or {}
        rep = run.reports.get(tid)
        a, b, _ = per_test_lists(t, rep)
        f2p += len(a or [])
        p2p += len(b or [])
        md = as_dict(t.get("metadata"))
        acs = {x["id"].upper() for x in A.requirements_of(t)}
        amap = as_dict(md.get("ac_to_tests"))
        mapped = {str(k).upper() for k, v in amap.items() if as_list(v) or (isinstance(v, str) and v)}
        ac_total += len(acs)
        ac_mapped += len(acs & mapped)
        certs += 1 if as_dict(as_dict((rep or {}).get("details")).get("certificate")) else 0
    ms = [r["mutation_score"] for r in rows if r.get("mutation_score") is not None]
    fams = Counter(r["family_id"] for r in rows)
    tiers_by_family: Dict[str, set] = {}
    for r in rows:
        tiers_by_family.setdefault(r["family_id"], set()).add(r.get("tier") or "base")
    cont = [r["contamination"] for r in rows if r.get("contamination") is not None]
    solvers: Dict[str, Dict[str, Any]] = {}
    idset = set(ids)
    for (solver, tid), (x, n) in A._attempt_matrix(run).items():
        if tid in idset:
            s = solvers.setdefault(solver, {"solver": solver, "passed": 0, "attempts": 0,
                                            "control": solver.split(":")[0] in CONTROL_SOLVERS})
            s["passed"] += x
            s["attempts"] += n
    for s in solvers.values():
        s["pass_rate"] = round(s["passed"] / s["attempts"], 4) if s["attempts"] else None
    return {
        "tasks": len(rows),
        "families": len(fams),
        "base": sum(1 for r in rows if r.get("origin") != "variant"),
        "variants": sum(1 for r in rows if r.get("origin") == "variant"),
        "multi_tier_families": sum(1 for v in tiers_by_family.values() if len(v) >= 2),
        "mutation": {"mean": _mean(ms), "min": min(ms) if ms else None, "max": max(ms) if ms else None,
                     "strong_share": round(sum(1 for x in ms if x >= A.STRONG_MUTATION) / len(ms), 4) if ms else None,
                     "strong_threshold": A.STRONG_MUTATION},
        "tests": {"fail_to_pass": f2p, "pass_to_pass": p2p},
        "acceptance": {"total": ac_total, "mapped": ac_mapped,
                       "coverage": round(ac_mapped / ac_total, 4) if ac_total else None},
        "certificates": certs,
        "contamination": {"max": max(cont) if cont else None, "flagged": sum(1 for r in rows if r.get("contaminated"))},
        "mean_distance": _mean(r["distance"] for r in rows if r.get("distance") is not None),
        "solvers": sorted(solvers.values(), key=lambda s: (s["control"], s["solver"])),
    }


def composition(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    stack: Dict[str, Dict[str, int]] = {}
    for r in rows:
        stack.setdefault(str(r.get("kind")), {}).setdefault(str(r.get("language")), 0)
        stack[str(r.get("kind"))][str(r.get("language"))] += 1
    return {
        "kind_language": stack,
        "generator": dict(Counter(str(r.get("generator")) for r in rows).most_common()),
        "tier": {t: c for t, c in sorted(Counter(_facet_value(r, "tier") for r in rows).items(),
                                         key=lambda kv: ("base", "surface", "structural", "semantic").index(kv[0])
                                         if kv[0] in ("base", "surface", "structural", "semantic") else 9)},
        "difficulty": {d: c for d, c in sorted(Counter(str(r.get("difficulty")) for r in rows).items(),
                                               key=lambda kv: A.DIFFICULTY_ORDER.index(kv[0])
                                               if kv[0] in A.DIFFICULTY_ORDER else 9)},
        "mutation_histogram": [
            {"lo": round(i / 10, 1), "hi": round((i + 1) / 10, 1),
             "count": sum(1 for r in rows if r.get("mutation_score") is not None
                          and min(9, int(r["mutation_score"] * 10)) == i)} for i in range(10)],
    }


def preview(run: Run, sel: Selection, sample: int = 60) -> Dict[str, Any]:
    outcomes = graded_outcomes(run, sel.solver)
    base = shipped_rows(run)
    rows = sorted((r for r in base if sel.match(run, r, outcomes)), key=lambda r: r["id"])
    facets: Dict[str, Dict[str, int]] = {}
    for k in FACETS:
        c = Counter(_facet_value(r, k) for r in base if sel.match(run, r, outcomes, skip=k))
        for v in sel.sets.get(k, ()):  # keep selected values visible even at zero
            c.setdefault(v, 0)
        facets[k] = dict(sorted(c.items(), key=lambda kv: (-kv[1], kv[0])))
    oc = Counter()
    for r in base:
        if sel.match(run, r, outcomes, skip="outcome"):
            x, n = outcomes.get(r["id"], (0, 0))
            oc["solved" if x > 0 else "unsolved"] += 1
    facets["outcome"] = dict(oc)
    solvers = sorted({s for s, _ in A._attempt_matrix(run)})
    integ = A.integrity(run)
    return {
        "run_id": run.id,
        "filters": sel.as_dict(),
        "total": len(rows),
        "all": len(base),
        "facets": facets,
        "solvers": [s for s in solvers if s.split(":")[0] not in CONTROL_SOLVERS],
        "composition": composition(rows),
        "quality": quality(run, rows),
        "selection_sha256": hashlib.sha256("\n".join(r["id"] for r in rows).encode("utf-8")).hexdigest(),
        "source": {"tasks_sha256": integ.get("tasks_sha256"), "seed": integ.get("seed"),
                   "tasks_match": integ.get("tasks_match")},
        "items": [{k: r.get(k) for k in ("id", "title", "kind", "language", "difficulty", "tier", "generator",
                                          "mutation_score", "pass_rate", "family_id", "origin")}
                  for r in rows[:sample]],
    }


# ------------------------------------------------------------------ export
def raw_task_lines(run: Run) -> Dict[str, bytes]:
    """task id -> the exact bytes of its line in tasks.jsonl (newline included)."""
    with run.lock:
        cached = run.cache.get("builder_raw_lines")
        if cached is not None:
            return cached
    out: Dict[str, bytes] = {}
    p = run.path / "tasks.jsonl"
    if p.is_file():
        with open(p, "rb") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    tid = json.loads(line.decode("utf-8-sig")).get("task_id")
                except ValueError:
                    continue
                if tid:
                    out[str(tid)] = line if line.endswith(b"\n") else line + b"\n"
    with run.lock:
        run.cache["builder_raw_lines"] = out
    return out


def tasks_jsonl(run: Run, ids: List[str]) -> bytes:
    raw = raw_task_lines(run)
    parts = []
    for tid in ids:
        if tid in raw:
            parts.append(raw[tid])
        else:  # valid-but-not-exported fallback (partial runs): canonical JSON of the record
            parts.append((json.dumps(run.tasks[tid], ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
    return b"".join(parts)


def swebench_jsonl(run: Run, ids: List[str]) -> bytes:
    from forgebench.report.export import swebench_record

    created = str(run.summary.get("generated_at") or run.manifest.get("finished_at") or "1970-01-01T00:00:00Z")
    lines = []
    for tid in ids:
        rec = swebench_record(run.tasks[tid], run.reports.get(tid), run.calibrations.get(tid), created_at=created)
        lines.append(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
    return "".join(lines).encode("utf-8")


def hf_jsonl(run: Run, ids: List[str]) -> bytes:
    from forgebench.report.hf_export import hf_record

    return "".join(json.dumps(hf_record(run.tasks[t], run.reports.get(t), run.calibrations.get(t)),
                              ensure_ascii=False, separators=(",", ":")) + "\n" for t in ids).encode("utf-8")


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _card(run: Run, sel: Selection, q: Dict[str, Any], comp: Dict[str, Any], n_swe: int) -> str:
    det = as_dict(run.section("determinism"))
    fl = sel.as_dict()
    filt = "\n".join(f"- `{k}`: {', '.join(map(str, v)) if isinstance(v, list) else v}" for k, v in fl.items()) or "- none (whole run)"
    mix = "\n".join(f"| {k} | {lang} | {n} |" for k, d in sorted(comp["kind_language"].items()) for lang, n in sorted(d.items()))
    m = q["mutation"]
    return f"""---
license: other
pretty_name: ForgeBench subset of run {run.id}
task_categories:
- text-generation
tags:
- code
- software-engineering
- swe-bench
- forgebench
configs:
- config_name: tasks
  data_files:
  - split: test
    path: data/tasks/test.jsonl
- config_name: swebench
  data_files:
  - split: test
    path: data/swebench/test.jsonl
---

# ForgeBench subset: {q['tasks']} tasks from run `{run.id}`

Built with the ForgeBench dataset builder. Every task passed the proof gate in the source run (reference passes,
starting code fails, tests mutation-scored, no leakage) and carries its hidden tests.

## Selection
{filt}

## Composition
| Kind | Language | Tasks |
|---|---|---:|
{mix}

## Quality of this selection
- Tasks: {q['tasks']} in {q['families']} families ({q['base']} base, {q['variants']} variants)
- Mutation score: mean {m['mean']}, min {m['min']}
- Hidden tests: {q['tests']['fail_to_pass']} FAIL_TO_PASS, {q['tests']['pass_to_pass']} PASS_TO_PASS
- Acceptance criteria mapped to tests: {q['acceptance']['mapped']} / {q['acceptance']['total']}
- Validity certificates: {q['certificates']}
- SWE-bench records: {n_swe}

## Provenance
- Source run: `{run.id}`, seed `{det.get('seed', A.integrity(run).get('seed'))}`
- Source tasks.jsonl SHA-256: `{A.integrity(run).get('tasks_sha256')}`
- `raw/tasks.jsonl` lines are byte-identical to the source run's `tasks.jsonl`, so
  `python -m forgebench verify` re-checks them; `MANIFEST.json` lists the SHA-256 of every file here.
"""


def manifest(run: Run, sel: Selection, ids: List[str], files: Dict[str, bytes], fmt: str) -> Dict[str, Any]:
    integ = A.integrity(run)
    det = as_dict(run.section("determinism"))
    return {
        "schema": MANIFEST_SCHEMA,
        "generator": "ForgeBench dataset builder",
        "author": "ForgeBench contributors",
        "format": fmt,
        "source_run": {"id": run.id, "seed": integ.get("seed"), "tasks_sha256": integ.get("tasks_sha256"),
                       "tasks_sha256_recorded": integ.get("tasks_sha256_recorded"), "tasks_match": integ.get("tasks_match"),
                       "determinism": {k: det.get(k) for k in ("seed", "tasks_sha256", "code_fingerprint") if k in det},
                       "code_sha256": integ.get("code_sha256"), "forgebench_version": integ.get("forgebench_version")},
        "filters": sel.as_dict(),
        "count": len(ids),
        "selection_sha256": _sha("\n".join(ids).encode("utf-8")),
        "task_ids": ids,
        "files": {name: {"sha256": _sha(b), "bytes": len(b), "rows": b.count(b"\n") if name.endswith(".jsonl") else None}
                  for name, b in sorted(files.items())},
    }


def hf_zip(run: Run, sel: Selection, rows: List[Dict[str, Any]]) -> Tuple[bytes, Dict[str, Any]]:
    ids = [r["id"] for r in rows]
    files: Dict[str, bytes] = {
        "data/tasks/test.jsonl": hf_jsonl(run, ids),
        "data/swebench/test.jsonl": swebench_jsonl(run, ids),
        "raw/tasks.jsonl": tasks_jsonl(run, ids),
    }
    q = quality(run, rows)
    files["README.md"] = _card(run, sel, q, composition(rows), len(ids)).encode("utf-8")
    man = manifest(run, sel, ids, files, "hf")
    files["MANIFEST.json"] = (json.dumps(man, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    buf = io.BytesIO()
    root = f"forgebench-{run.id}-subset"
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(files):
            info = zipfile.ZipInfo(f"{root}/{name}", date_time=ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, files[name])
    return buf.getvalue(), man


# ------------------------------------------------------------------ routes
def _get_run(request: Request, run_id: str) -> Run:
    store: RunStore = request.app.state.store
    try:
        return store.get(run_id)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"run not found: {run_id}")


def _selection(kind, language, difficulty, generator, tier, origin, domain, bug_type, min_mutation, max_mutation,
               outcome, solver, q) -> Selection:
    if outcome not in (None, "", "solved", "unsolved"):
        raise HTTPException(status_code=422, detail="outcome must be 'solved' or 'unsolved'")
    return Selection({"kind": kind, "language": language, "difficulty": difficulty, "generator": generator,
                      "tier": tier, "origin": origin, "domain": domain, "bug_type": bug_type,
                      "min_mutation": min_mutation, "max_mutation": max_mutation, "outcome": outcome or None,
                      "solver": solver or None, "q": q})


@router.get("/api/runs/{run_id}/builder/preview")
def builder_preview(run_id: str, request: Request, kind: Optional[str] = None, language: Optional[str] = None,
                    difficulty: Optional[str] = None, generator: Optional[str] = None, tier: Optional[str] = None,
                    origin: Optional[str] = None, domain: Optional[str] = None, bug_type: Optional[str] = None,
                    min_mutation: Optional[float] = Query(None, ge=0, le=1),
                    max_mutation: Optional[float] = Query(None, ge=0, le=1),
                    outcome: Optional[str] = None, solver: Optional[str] = None, q: Optional[str] = None,
                    sample: int = Query(60, ge=0, le=500)) -> Dict[str, Any]:
    run = _get_run(request, run_id)
    sel = _selection(kind, language, difficulty, generator, tier, origin, domain, bug_type, min_mutation,
                     max_mutation, outcome, solver, q)
    return preview(run, sel, sample)


@router.get("/api/runs/{run_id}/builder/export/{fmt}")
def builder_export(run_id: str, fmt: str, request: Request, kind: Optional[str] = None,
                   language: Optional[str] = None, difficulty: Optional[str] = None, generator: Optional[str] = None,
                   tier: Optional[str] = None, origin: Optional[str] = None, domain: Optional[str] = None,
                   bug_type: Optional[str] = None, min_mutation: Optional[float] = Query(None, ge=0, le=1),
                   max_mutation: Optional[float] = Query(None, ge=0, le=1), outcome: Optional[str] = None,
                   solver: Optional[str] = None, q: Optional[str] = None) -> Response:
    if fmt not in ("tasks", "swebench", "hf"):
        raise HTTPException(status_code=404, detail="format must be tasks, swebench or hf")
    run = _get_run(request, run_id)
    sel = _selection(kind, language, difficulty, generator, tier, origin, domain, bug_type, min_mutation,
                     max_mutation, outcome, solver, q)
    rows = select(run, sel)
    if not rows:
        raise HTTPException(status_code=422, detail="the selection is empty: loosen the filters")
    ids = [r["id"] for r in rows]
    integ = A.integrity(run)
    if fmt == "hf":
        body, man = hf_zip(run, sel, rows)
        media, name = "application/zip", f"forgebench-{run.id}-subset-{len(ids)}.zip"
    else:
        body = tasks_jsonl(run, ids) if fmt == "tasks" else swebench_jsonl(run, ids)
        media = "application/x-ndjson"
        name = f"forgebench-{run.id}-{'tasks' if fmt == 'tasks' else 'swebench'}-{len(ids)}.jsonl"
    headers = {"Content-Disposition": f'attachment; filename="{name}"', "X-Subset-Count": str(len(ids)),
               "X-Subset-SHA256": _sha(body), "X-Source-Tasks-SHA256": str(integ.get("tasks_sha256") or ""),
               "Access-Control-Expose-Headers": "X-Subset-Count, X-Subset-SHA256, X-Source-Tasks-SHA256"}
    return Response(content=body, media_type=media, headers=headers)
