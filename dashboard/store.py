"""Run-folder discovery, tolerant loading and caching for the ForgeBench dashboard.

Stdlib only. A *run* is a folder written by ``forgebench run`` (see SPEC section 6):
``tasks.jsonl``, ``validation.jsonl``, ``calibration.jsonl``, ``summary.json``,
``run_manifest.json``, ``pipeline.log``, ``stages/*.jsonl``, ``review.jsonl`` ...

Everything here is defensive: older or partial runs (a crashed run with only
``stages/generated.jsonl``, a run without ``summary.json``, a half-written JSONL
line) load without raising; problems are collected in ``Run.warnings``.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

# ------------------------------------------------------------------ sibling helpers
# forgebench.report.{export,diffs} are owned by F7; they are imported when present and
# replaced by small, clearly-marked local fallbacks otherwise (the dashboard must never
# crash because a sibling module is mid-edit).
try:  # pragma: no cover - exercised implicitly
    from forgebench.report.export import (  # type: ignore
        bug_type_of as _fb_bug_type_of,
        compute_summary as _fb_compute_summary,
        difficulty_of as _fb_difficulty_of,
        mutation_score_of as _fb_mutation_score_of,
        variator_of as _fb_variator_of,
    )
except Exception:  # noqa: BLE001
    _fb_bug_type_of = _fb_compute_summary = _fb_difficulty_of = None  # type: ignore
    _fb_mutation_score_of = _fb_variator_of = None  # type: ignore

try:  # pragma: no cover
    from forgebench.report.diffs import file_diffs as _fb_file_diffs  # type: ignore
    from forgebench.report.diffs import static_test_ids as _fb_static_test_ids  # type: ignore
except Exception:  # noqa: BLE001
    _fb_file_diffs = _fb_static_test_ids = None  # type: ignore

RUN_FILES = ("summary.json", "tasks.jsonl", "run_manifest.json", "validation.jsonl", "calibration.jsonl")
RUN_MARKERS = RUN_FILES + ("stages",)
REVIEW_FILE = "review.jsonl"
# Optional analysis outputs written by sibling modules (top level or under analysis/).
EXTRA_JSON = ("irt", "report_card", "memorization", "diversity", "determinism", "amplification",
              "contamination", "evidence", "repro", "verify_repro", "certificates")
DOWNLOAD_SUFFIXES = (".json", ".jsonl", ".md", ".log", ".txt", ".csv", ".parquet")
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@+=-]{0,127}$")
ORACLE_SOLVERS = ("reference",)
CONTROL_SOLVERS = ("reference", "null")


# ------------------------------------------------------------------ tolerant IO

def read_json(path: Path, warnings: Optional[List[str]] = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        if warnings is not None:
            warnings.append(f"{path.name}: unreadable ({type(exc).__name__})")
        return None


def read_jsonl(path: Path, warnings: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """One dict per valid line; malformed / partial lines are skipped with a warning."""
    out: List[Dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            for lineno, line in enumerate(fh, start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    if warnings is not None:
                        warnings.append(f"{path.name}:{lineno}: skipped malformed JSON line")
                    continue
                if isinstance(obj, dict):
                    out.append(obj)
    except FileNotFoundError:
        pass
    except OSError as exc:
        if warnings is not None:
            warnings.append(f"{path.name}: unreadable ({type(exc).__name__})")
    return out


def sha256_file(path: Path) -> Optional[str]:
    if not path.is_file():
        return None
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _num(x: Any) -> Optional[float]:
    if isinstance(x, bool) or x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x)
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def as_dict(x: Any) -> Dict[str, Any]:
    return x if isinstance(x, dict) else {}


def as_list(x: Any) -> List[Any]:
    return list(x) if isinstance(x, (list, tuple)) else []


# ------------------------------------------------------------------ per-task facts
# Thin wrappers: real implementation from forgebench.report.export when importable.

def bug_type_of(task: Mapping[str, Any]) -> Optional[str]:
    if _fb_bug_type_of is not None:
        try:
            return _fb_bug_type_of(task)
        except Exception:  # noqa: BLE001
            pass
    bug = as_dict(as_dict(task.get("metadata")).get("bug"))
    return bug.get("tag") or bug.get("operator")


def variator_of(task: Mapping[str, Any]) -> Optional[str]:
    md = as_dict(task.get("metadata"))
    var = as_dict(md.get("variation"))
    if var.get("variator"):
        return str(var["variator"])
    if _fb_variator_of is not None:
        try:
            return _fb_variator_of(task)
        except Exception:  # noqa: BLE001
            pass
    if task.get("origin") != "variant" and not task.get("parent_id"):
        return None
    return str(as_dict(task.get("source")).get("variator") or "unknown")


def difficulty_of(task: Mapping[str, Any], cal: Optional[Mapping[str, Any]]) -> str:
    if _fb_difficulty_of is not None:
        try:
            return _fb_difficulty_of(task, cal)
        except Exception:  # noqa: BLE001
            pass
    if cal and cal.get("difficulty"):
        return str(cal["difficulty"])
    return str(task.get("difficulty") or "uncalibrated")


def mutation_score_of(rep: Optional[Mapping[str, Any]]) -> Optional[float]:
    if _fb_mutation_score_of is not None:
        try:
            return _fb_mutation_score_of(rep)
        except Exception:  # noqa: BLE001
            pass
    if not rep:
        return None
    ms = _num(rep.get("mutation_score"))
    if ms is not None:
        return ms
    total = rep.get("mutants_total") or 0
    return (float(rep.get("mutants_killed") or 0) / float(total)) if total else None


def _files_map(files: Any) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for f in as_list(files):
        if isinstance(f, dict) and f.get("path"):
            c = f.get("content", "")
            out[str(f["path"])] = c if isinstance(c, str) else str(c)
    return out


def file_diffs(old_files: Any, new_files: Any) -> List[Dict[str, Any]]:
    if _fb_file_diffs is not None:
        try:
            return _fb_file_diffs(old_files, new_files)
        except Exception:  # noqa: BLE001
            pass
    import difflib  # fallback: same shape as forgebench.report.diffs.file_diffs

    old, new = _files_map(old_files), _files_map(new_files)
    out: List[Dict[str, Any]] = []
    for p in sorted(new):
        o, n = old.get(p), new.get(p)
        if o == n:
            continue
        body = "".join(difflib.unified_diff((o or "").splitlines(True), n.splitlines(True),
                                            "/dev/null" if o is None else f"a/{p}", f"b/{p}"))
        added = sum(1 for ln in body.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in body.splitlines() if ln.startswith("-") and not ln.startswith("---"))
        out.append({"path": p, "status": "added" if o is None else "modified", "diff": body,
                    "added": added, "removed": removed})
    return out


_PY_TEST_RE = re.compile(r"^(?:async\s+)?def\s+(test\w*)\s*\(", re.M)
_JS_TEST_RE = re.compile(r"""\b(?:test|it)(?:\.only|\.skip|\.todo)?\s*\(\s*(['"`])((?:\\.|(?!\1).)*)\1""")


def static_test_ids(test_files: Any, framework: str = "pytest") -> List[str]:
    if _fb_static_test_ids is not None:
        try:
            return list(_fb_static_test_ids(test_files, framework))
        except Exception:  # noqa: BLE001
            pass
    ids: List[str] = []
    for path, content in sorted(_files_map(test_files).items()):
        if framework.startswith("node") or path.endswith((".js", ".mjs", ".cjs", ".ts")):
            ids.extend(f"{path}::{m.group(2)}" for m in _JS_TEST_RE.finditer(content))
        else:
            ids.extend(f"{path}::{m.group(1)}" for m in _PY_TEST_RE.finditer(content))
    return ids


def compute_summary(tasks: List[Dict[str, Any]], reports: Dict[str, Any], cals: Dict[str, Any],
                    run_meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """summary.json equivalent for runs that have none (partial / crashed runs)."""
    if _fb_compute_summary is not None:
        try:
            return _fb_compute_summary(tasks, reports, cals, run_meta=run_meta)
        except Exception:  # noqa: BLE001
            pass
    valid = sum(1 for r in reports.values() if r.get("valid"))
    return {"schema": "dashboard.fallback-summary/v1",
            "totals": {"tasks": len(tasks), "validated": len(reports), "valid": valid,
                       "valid_pct": round(valid / len(reports), 4) if reports else None,
                       "calibrated": len(cals)}}


# ------------------------------------------------------------------ run model

class Run:
    """Everything the dashboard knows about one run folder (immutable once loaded)."""

    def __init__(self, run_id: str, path: Path, signature: Tuple[Any, ...]) -> None:
        self.id = run_id
        self.path = path
        self.signature = signature
        self.loaded_at = time.time()
        self.warnings: List[str] = []
        w = self.warnings
        self.summary: Dict[str, Any] = as_dict(read_json(path / "summary.json", w))
        self.manifest: Dict[str, Any] = as_dict(read_json(path / "run_manifest.json", w))
        self.summary_source = "summary.json" if self.summary else None

        # --- task universe: every candidate the run produced (generated, variants, exported)
        self.tasks: Dict[str, Dict[str, Any]] = {}
        self.stage_of: Dict[str, str] = {}
        stages = path / "stages"
        stage_files: List[Path] = []
        if stages.is_dir():
            named = [stages / "generated.jsonl", stages / "amplified.jsonl", stages / "variants.jsonl"]
            others = sorted(p for p in stages.glob("*.jsonl") if p not in named and p.name != "rejected.jsonl")
            stage_files = [p for p in named if p.is_file()] + others
        for sf in stage_files:
            for rec in read_jsonl(sf, w):
                tid = rec.get("task_id")
                if tid and isinstance(rec.get("workspace"), list):
                    self.tasks[str(tid)] = rec
                    self.stage_of.setdefault(str(tid), sf.stem)
        exported = read_jsonl(path / "tasks.jsonl", w)
        self.exported_ids = []
        for rec in exported:
            tid = rec.get("task_id")
            if tid:
                self.tasks[str(tid)] = rec  # exported record wins (has calibration metadata)
                self.exported_ids.append(str(tid))
                self.stage_of.setdefault(str(tid), "tasks")
        self.exported = set(self.exported_ids)

        self.reports: Dict[str, Dict[str, Any]] = {}
        for rec in read_jsonl(path / "validation.jsonl", w):
            if rec.get("task_id"):
                self.reports[str(rec["task_id"])] = rec  # later lines win (re-validation)
        self.calibrations: Dict[str, Dict[str, Any]] = {}
        for rec in read_jsonl(path / "calibration.jsonl", w):
            if rec.get("task_id"):
                self.calibrations[str(rec["task_id"])] = rec
        self.rejected: Dict[str, List[Dict[str, Any]]] = {}
        for rec in read_jsonl(stages / "rejected.jsonl", w):
            if rec.get("task_id"):
                self.rejected.setdefault(str(rec["task_id"]), []).append(rec)

        self.extras: Dict[str, Any] = {}
        for name in EXTRA_JSON:
            for cand in (path / f"{name}.json", path / "analysis" / f"{name}.json"):
                data = read_json(cand, w)
                if data is not None:
                    self.extras[name] = data
                    break

        if not self.summary and (self.tasks or self.reports):
            ids = self.exported_ids or list(self.tasks)
            self.summary = compute_summary([self.tasks[i] for i in ids], self.reports, self.calibrations,
                                           run_meta={"name": run_id})
            self.summary_source = "computed by dashboard (summary.json missing)"

        # amplification replaces a task by a hardened copy (metadata.amplification.from_task_id)
        self.superseded: Dict[str, str] = {}
        for tid, t in self.tasks.items():
            amp = as_dict(as_dict(t.get("metadata")).get("amplification"))
            src = amp.get("from_task_id")
            if isinstance(src, str) and src and src != tid:
                self.superseded[src] = tid

        self._parents: Dict[str, Optional[str]] = {tid: (t.get("parent_id") or None) for tid, t in self.tasks.items()}
        self._children: Dict[str, List[str]] = {}
        for tid, pid in self._parents.items():
            if pid:
                self._children.setdefault(str(pid), []).append(tid)
        for kids in self._children.values():
            kids.sort()
        self._family: Dict[str, str] = {}
        self._test_ids: Dict[str, List[str]] = {}
        self.cache: Dict[str, Any] = {}  # lazily computed analytics (similarity, irt, ...)
        self.lock = threading.RLock()

    # ------------------------------------------------------------- basics
    def section(self, key: str) -> Any:
        """Analysis block from summary.json[key], manifest[key] or <key>.json (first found)."""
        for bag in (self.summary, self.manifest):
            v = bag.get(key)
            if v not in (None, {}, []):
                return v
        return self.extras.get(key)

    def children(self, tid: str) -> List[str]:
        return list(self._children.get(tid, []))

    def family_of(self, tid: str) -> str:
        if tid in self._family:
            return self._family[tid]
        t = self.tasks.get(tid) or {}
        fam = as_dict(t.get("metadata")).get("family_id")
        if not (isinstance(fam, str) and fam):
            cur, seen = tid, {tid}
            while True:
                pid = self._parents.get(cur)
                if not pid:
                    break
                if pid in seen:
                    break
                seen.add(pid)
                cur = pid
                if pid not in self.tasks:
                    break
            fam = cur
        hops = 0
        while fam in self.superseded and hops < 8:  # family named after a pre-amplification copy
            fam = self.superseded[fam]
            hops += 1
        self._family[tid] = fam
        return fam

    def status_of(self, tid: str) -> str:
        if tid in self.exported:
            return "exported"
        if tid in self.superseded:
            return "superseded"
        if tid in self.rejected:
            return "rejected"
        rep = self.reports.get(tid)
        if rep is not None:
            return "valid" if rep.get("valid") else "invalid"
        return "pending"

    def test_ids(self, tid: str) -> List[str]:
        if tid not in self._test_ids:
            t = self.tasks.get(tid) or {}
            tests = as_dict(t.get("tests"))
            ids = static_test_ids(tests.get("files"), str(tests.get("framework") or "pytest"))
            self._test_ids[tid] = ids
        return self._test_ids[tid]

    def display_path(self) -> str:
        try:
            return self.path.resolve().relative_to(Path.cwd().resolve()).as_posix()
        except ValueError:
            return self.path.name

    def status(self) -> str:
        st = self.manifest.get("status")
        if st:
            return str(st)
        log = self.path / "pipeline.log"
        try:
            if log.is_file() and time.time() - log.stat().st_mtime < 120:
                return "running"
        except OSError:
            pass
        return "completed" if self.summary_source == "summary.json" else "partial"


# ------------------------------------------------------------------ store

def _signature(path: Path) -> Tuple[Any, ...]:
    """Cheap change detector: (name, mtime_ns, size) of the files a Run reads (not review.jsonl)."""
    sig: List[Tuple[str, int, int]] = []
    names = list(RUN_FILES) + [f"{n}.json" for n in EXTRA_JSON]
    for name in names:
        p = path / name
        try:
            st = p.stat()
            sig.append((name, st.st_mtime_ns, st.st_size))
        except OSError:
            continue
    for sub in ("stages", "analysis"):
        d = path / sub
        if d.is_dir():
            for p in sorted(d.glob("*.json*")):
                try:
                    st = p.stat()
                    sig.append((f"{sub}/{p.name}", st.st_mtime_ns, st.st_size))
                except OSError:
                    continue
    return tuple(sig)


def looks_like_run(path: Path) -> bool:
    try:
        return path.is_dir() and any((path / m).exists() for m in RUN_MARKERS)
    except OSError:
        return False


class RunStore:
    """Discovers run folders under ``runs_root`` and caches parsed runs by file signature."""

    def __init__(self, runs_root: "os.PathLike[str] | str" = "out/runs") -> None:
        self.root = Path(runs_root)
        self._cache: Dict[str, Run] = {}
        self._lock = threading.Lock()
        # Extra folders scanned for runs whose name starts with a prefix (the live forge writes
        # out/runs/live-*). They are listed after the runs of ``root``, so "latest" keeps
        # meaning the newest run of ``root``. ``hidden`` ids (a run still being written) are skipped.
        self.extra_roots: List[Tuple[Path, str]] = []
        self.hidden: set = set()

    def add_root(self, root: "os.PathLike[str] | str", prefix: str = "") -> None:
        """Also discover run folders named ``<prefix>*`` directly under ``root`` (no-op for ``self.root``)."""
        p = Path(root)
        try:
            if p.resolve() == self.root.resolve():
                return
        except OSError:
            pass
        if (p, prefix) not in self.extra_roots:
            self.extra_roots.append((p, prefix))

    def _extra_candidates(self) -> Dict[str, Path]:
        out: Dict[str, Path] = {}
        for root, prefix in self.extra_roots:
            try:
                children = sorted(root.iterdir()) if root.is_dir() else []
            except OSError:
                children = []
            for p in children:
                if p.name.startswith(prefix) and _RUN_ID_RE.match(p.name) and looks_like_run(p):
                    out.setdefault(p.name, p)
        return out

    def _ordered(self, cands: Dict[str, Path]) -> List[str]:
        extra = {k for k, p in cands.items() if any(p.parent == r for r, _ in self.extra_roots)}
        return sorted(cands, key=lambda k: (k in extra, -self._mtime(cands[k]), k))

    # ------------------------------------------------------------- discovery
    def _candidates(self) -> Dict[str, Path]:
        out = self._root_candidates()
        if self.extra_roots:
            for k, p in self._extra_candidates().items():
                out.setdefault(k, p)
        for k in self.hidden:
            out.pop(k, None)
        return out

    def _root_candidates(self) -> Dict[str, Path]:
        out: Dict[str, Path] = {}
        root = self.root
        if not root.is_dir():
            return out
        if any((root / f).is_file() for f in RUN_FILES):
            out[root.name] = root  # runs_root points at a single run folder
        try:
            children = sorted(root.iterdir())
        except OSError:
            children = []
        for p in children:
            if p.name.startswith((".", "_")) or p.name in ("stages", "analysis"):
                continue
            if _RUN_ID_RE.match(p.name) and looks_like_run(p):
                out.setdefault(p.name, p)
        return out

    @staticmethod
    def _mtime(path: Path) -> float:
        best = 0.0
        for name in ("run_manifest.json", "summary.json", "tasks.jsonl", "pipeline.log", "validation.jsonl"):
            try:
                best = max(best, (path / name).stat().st_mtime)
            except OSError:
                continue
        if not best:
            try:
                best = path.stat().st_mtime
            except OSError:
                best = 0.0
        return best

    def list_ids(self) -> List[str]:
        return self._ordered(self._candidates())

    def resolve(self, run_id: str) -> Tuple[str, Path]:
        cands = self._candidates()
        if run_id in ("latest", "_latest", ""):
            if not cands:
                raise KeyError("no runs")
            rid = self._ordered(cands)[0]
            return rid, cands[rid]
        if not _RUN_ID_RE.match(run_id) or run_id not in cands:
            raise KeyError(run_id)
        return run_id, cands[run_id]

    def get(self, run_id: str) -> Run:
        rid, path = self.resolve(run_id)
        sig = _signature(path)
        with self._lock:
            cached = self._cache.get(rid)
            if cached is not None and cached.signature == sig and cached.path == path:
                return cached
        run = Run(rid, path, sig)
        with self._lock:
            self._cache[rid] = run
        return run

    def list_runs(self) -> List[Dict[str, Any]]:
        out = []
        for rid in self.list_ids():
            try:
                run = self.get(rid)
            except Exception as exc:  # noqa: BLE001 - a broken folder must not hide the others
                out.append({"id": rid, "status": "unreadable", "error": f"{type(exc).__name__}: {exc}"[:200]})
                continue
            out.append(run_brief(run))
        return out


def run_brief(run: Run) -> Dict[str, Any]:
    m, s = run.manifest, run.summary
    totals = as_dict(s.get("totals"))
    cfg = as_dict(m.get("config"))
    prov = as_dict(m.get("provenance"))
    return {
        "id": run.id,
        "name": as_dict(s.get("run")).get("name") or run.id,
        "status": run.status(),
        "started_at": m.get("started_at"),
        "finished_at": m.get("finished_at") or s.get("generated_at"),
        "duration_s": m.get("duration_s"),
        "seed": prov.get("seed", cfg.get("seed")),
        "profile": cfg.get("profile") or None,
        "tasks": totals.get("tasks", len(run.exported_ids)),
        "exported": totals.get("exported", len(run.exported_ids)),
        "candidates": len(run.tasks),
        "valid": totals.get("valid"),
        "valid_pct": totals.get("valid_pct"),
        "variants": totals.get("variants"),
        "fallbacks_used": len(as_list(m.get("fallbacks_used"))),
        "has_summary": run.summary_source == "summary.json",
        "has_manifest": bool(m),
        "mtime": RunStore._mtime(run.path),
    }
