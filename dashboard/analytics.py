"""Derived, JSON-ready views over a loaded :class:`~dashboard.store.Run`.

Pure functions (no FastAPI). When a sibling module already wrote an analysis block
(``summary.json`` keys / ``<name>.json`` files: ``irt``, ``report_card``, ``memorization``,
``diversity``, ``determinism``, ``amplification``) it is shown as-is with
``source`` naming its producer. Only when it is missing does the dashboard compute
a clearly labelled fallback from the raw JSONL files (``source`` starts with
``"dashboard"``), so every number on screen can be traced to its origin.
"""
from __future__ import annotations

import math
import re
import statistics
import zlib
from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .store import (
    CONTROL_SOLVERS,
    ORACLE_SOLVERS,
    Run,
    _num,
    as_dict,
    as_list,
    bug_type_of,
    difficulty_of,
    file_diffs,
    mutation_score_of,
    sha256_file,
    variator_of,
)

STRONG_MUTATION = 0.8
DIFFICULTY_ORDER = ("easy", "medium", "hard", "unsolved", "uncalibrated")
TIER_ORDER = ("surface", "structural", "semantic")
LANG_BY_EXT = {
    ".py": "python", ".pyi": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".tsx": "tsx", ".jsx": "jsx", ".json": "json", ".md": "markdown", ".toml": "toml",
    ".yaml": "yaml", ".yml": "yaml", ".cfg": "ini", ".ini": "ini", ".txt": "text", ".html": "html",
    ".css": "css", ".sh": "shellscript", ".sql": "sql",
}


def _mean(xs: Iterable[Optional[float]]) -> Optional[float]:
    vals = [float(x) for x in xs if x is not None]
    return round(statistics.fmean(vals), 4) if vals else None


def _ratio(a: float, b: float) -> Optional[float]:
    return round(a / b, 4) if b else None


def _reason_key(reason: Any) -> str:
    r = str(reason).strip()
    for sep in (":", " (", " - ", ";"):
        if sep in r:
            r = r.split(sep, 1)[0]
    return r.strip().lower()[:80] or "unspecified"


def lang_of_path(path: str, default: str = "text") -> str:
    p = path.lower()
    for ext, lang in LANG_BY_EXT.items():
        if p.endswith(ext):
            return lang
    return default


def _metadata(t: Dict[str, Any]) -> Dict[str, Any]:
    return as_dict(t.get("metadata"))


def _vdetails(rep: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return as_dict((rep or {}).get("details"))


def _cdetails(cal: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return as_dict((cal or {}).get("details"))


# ------------------------------------------------------------------ per-task facts

def tier_of(t: Dict[str, Any]) -> Optional[str]:
    var = as_dict(_metadata(t).get("variation"))
    if var.get("tier"):
        return str(var["tier"])
    for tag in t.get("tags") or []:
        if isinstance(tag, str) and tag.startswith("tier:"):
            return tag[5:]
    return None


def amplification_of(t: Dict[str, Any], rep: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    raw = _metadata(t).get("amplification") or _vdetails(rep).get("amplification")
    if not isinstance(raw, dict) or not raw:
        return None
    added = raw.get("added_tests")
    n_added = len(added) if isinstance(added, (list, tuple)) else (int(added) if isinstance(added, (int, float)) else 0)
    return {
        "before": _num(raw.get("before", raw.get("mutation_before"))),
        "after": _num(raw.get("after", raw.get("mutation_after"))),
        "added_tests": n_added,
        "added_test_ids": [str(x) for x in added] if isinstance(added, (list, tuple)) else [],
        "file": raw.get("file"),
        "raw": raw,
    }


def requirements_of(t: Dict[str, Any]) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    reqs = _metadata(t).get("requirements")
    if isinstance(reqs, str):
        reqs = [ln for ln in reqs.splitlines() if ln.strip()]
    for n, item in enumerate(as_list(reqs), start=1):
        if isinstance(item, dict):
            rid = str(item.get("id") or item.get("ac") or f"AC{n}")
            text = str(item.get("text") or item.get("description") or "")
        else:
            s = str(item).strip().lstrip("-* ").strip()
            m = re.match(r"^\s*((?:AC|R|REQ)[-_ ]?\d+[a-z]?)\s*[:.)-]\s*(.*)$", s, re.I)
            rid, text = (m.group(1).upper().replace(" ", ""), m.group(2)) if m else (f"AC{n}", s)
        out.append({"id": rid, "text": text})
    return out


def _irt_section(run: Run) -> Dict[str, Any]:
    """IRT block: irt.json (full fit) overlaid with summary.json["irt"] (F7 drops task_difficulty there)."""
    merged = dict(as_dict(run.extras.get("irt")))
    for bag in (run.manifest, run.summary):
        merged.update(as_dict(bag.get("irt")))
    return merged


def task_row(run: Run, tid: str) -> Dict[str, Any]:
    t = run.tasks.get(tid) or {}
    rep, cal = run.reports.get(tid), run.calibrations.get(tid)
    md, src = _metadata(t), as_dict(t.get("source"))
    amp = amplification_of(t, rep)
    ms = mutation_score_of(rep)
    if ms is None:
        ms = _num(as_dict(md.get("validation")).get("mutation_score"))
    pass_rate = _num((cal or {}).get("pass_rate"))
    if pass_rate is None:
        pass_rate = _num(as_dict(md.get("calibration")).get("pass_rate"))
    cont = _num((cal or {}).get("contamination_score"))
    if cont is None:
        cont = _num(as_dict(md.get("calibration")).get("contamination_score"))
    irt_b = _num(_cdetails(cal).get("irt_difficulty"))
    if irt_b is None and cal is not None:
        irt_b = _num(as_dict(irt(run).get("task_difficulty")).get(tid))
    var = as_dict(md.get("variation"))
    rej = run.rejected.get(tid) or []
    reasons = [str(r) for r in as_list((rep or {}).get("reasons"))]
    if not reasons and rej:
        reasons = [str(r) for r in as_list(rej[-1].get("reasons"))]
    return {
        "id": tid,
        "title": t.get("title") or tid,
        "kind": t.get("kind"),
        "language": t.get("language"),
        "origin": t.get("origin"),
        "parent_id": t.get("parent_id"),
        "family_id": run.family_of(tid),
        "status": run.status_of(tid),
        "valid": (rep or {}).get("valid") if rep is not None else None,
        "rejected_stage": rej[-1].get("stage") if rej else None,
        "reasons": reasons[:6],
        "difficulty": difficulty_of(t, cal),
        "tier": tier_of(t),
        "variator": variator_of(t),
        "distance": _num(var.get("distance")),
        "mutation_score": ms,
        "mutation_before": amp["before"] if amp else None,
        "mutation_after": amp["after"] if amp else None,
        "amplified": bool(amp),
        "pass_rate": pass_rate,
        "contamination": cont,
        "contaminated": bool((cal or {}).get("contaminated")) or "contaminated" in (t.get("tags") or []),
        "irt_b": irt_b,
        "bug_type": bug_type_of(t),
        "generator": src.get("generator"),
        "domain": md.get("domain"),
        "repo": src.get("repo"),
        "license": src.get("license"),
        "tags": [str(x) for x in (t.get("tags") or [])][:24],
        "n_files": len(as_list(t.get("workspace"))),
        "n_tests": len(run.test_ids(tid)),
        "n_requirements": len(requirements_of(t)),
        "children": len(run.children(tid)),
        "superseded_by": run.superseded.get(tid),
    }


def all_rows(run: Run) -> List[Dict[str, Any]]:
    with run.lock:
        rows = run.cache.get("rows")
        if rows is None:
            rows = [task_row(run, tid) for tid in run.tasks]
            run.cache["rows"] = rows
        return rows


def rows_by_id(run: Run) -> Dict[str, Dict[str, Any]]:
    with run.lock:
        idx = run.cache.get("rows_by_id")
        if idx is None:
            idx = {r["id"]: r for r in all_rows(run)}
            run.cache["rows_by_id"] = idx
        return idx


# ------------------------------------------------------------------ similarity (shingles)

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+|[^\sA-Za-z0-9_]")


def task_text(t: Dict[str, Any]) -> str:
    parts = [str(t.get("prompt") or "")]
    for f in as_list(t.get("workspace")):
        if isinstance(f, dict):
            parts.append(str(f.get("content") or ""))
    return "\n".join(parts)


def shingles(text: str, k: int = 5) -> Set[int]:
    toks = _TOKEN_RE.findall(text.lower())
    if not toks:
        return set()
    if len(toks) < k:
        return {zlib.crc32(" ".join(toks).encode("utf-8"))}
    return {zlib.crc32(" ".join(toks[i:i + k]).encode("utf-8")) for i in range(len(toks) - k + 1)}


def task_shingles(run: Run, tid: str) -> Set[int]:
    with run.lock:
        cache = run.cache.setdefault("shingles", {})
        s = cache.get(tid)
        if s is None:
            s = shingles(task_text(run.tasks.get(tid) or {}))
            cache[tid] = s
        return s


def jaccard(a: Set[int], b: Set[int]) -> float:
    if not a and not b:
        return 1.0
    inter = len(a & b)
    return inter / float(len(a) + len(b) - inter) if (a or b) else 0.0


def similarity(run: Run, top_k: int = 6) -> Dict[str, Any]:
    """Pairwise Jaccard over token 5-gram shingles (prompt + workspace), METRICS.md section 3.

    Exact on the filtered shingle sets: shingles present in more than ``cap`` tasks are
    dropped as boilerplate and very large runs use deterministic hash-mod sampling.
    """
    with run.lock:
        cached = run.cache.get("similarity")
        if cached is not None:
            return cached
    ids = list(run.tasks)
    n = len(ids)
    sets = [task_shingles(run, i) for i in ids]
    total = sum(len(s) for s in sets)
    mod = 1
    while total / mod > 150_000:
        mod *= 2
    if mod > 1:
        sets = [{h for h in s if h % mod == 0} for s in sets]
    cap = max(12, int(0.15 * n))
    postings: Dict[int, List[int]] = defaultdict(list)
    for idx, s in enumerate(sets):
        for h in s:
            postings[h].append(idx)
    sizes = [0] * n
    inter: Counter = Counter()
    dropped = 0
    for docs in postings.values():
        if len(docs) > cap:
            dropped += 1
            continue
        for d in docs:
            sizes[d] += 1
        if len(docs) > 1:
            for a in range(len(docs)):
                da = docs[a]
                for b in range(a + 1, len(docs)):
                    inter[(da, docs[b])] += 1
    pair_j: Dict[Tuple[int, int], float] = {}
    neigh: Dict[int, List[Tuple[int, float]]] = defaultdict(list)
    for (a, b), c in inter.items():
        denom = sizes[a] + sizes[b] - c
        j = c / denom if denom > 0 else 0.0
        pair_j[(a, b)] = j
        if j >= 0.05:
            neigh[a].append((b, j))
            neigh[b].append((a, j))
    neighbors = {}
    for i in range(n):
        best = sorted(neigh.get(i, []), key=lambda x: (-x[1], ids[x[0]]))[:top_k]
        neighbors[ids[i]] = [(ids[j], round(v, 4)) for j, v in best]
    n_pairs = n * (n - 1) // 2
    mean_j = (sum(pair_j.values()) / n_pairs) if n_pairs else None
    max_j = {i: 0.0 for i in range(n)}
    for (a, b), j in pair_j.items():
        max_j[a] = max(max_j[a], j)
        max_j[b] = max(max_j[b], j)
    near_dup = sum(1 for v in max_j.values() if v >= 0.9)
    out = {
        "ids": ids,
        "neighbors": neighbors,
        "stats": {
            "tasks": n,
            "pairs": n_pairs,
            "mean_pairwise_jaccard": round(mean_j, 4) if mean_j is not None else None,
            "lexical_diversity": round(1.0 - mean_j, 4) if mean_j is not None else None,
            "near_duplicate_rate": _ratio(near_dup, n),
            "near_duplicates": near_dup,
            "boilerplate_shingles_dropped": dropped,
            "sampling_mod": mod,
            "method": "Jaccard over token 5-gram shingles of prompt + workspace (METRICS.md section 3); "
                      f"shingles shared by more than {cap} tasks dropped as boilerplate",
            "source": "dashboard",
        },
    }
    with run.lock:
        run.cache["similarity"] = out
    return out


def pair_distance(run: Run, a: str, b: str) -> float:
    return round(1.0 - jaccard(task_shingles(run, a), task_shingles(run, b)), 4)


# ------------------------------------------------------------------ families

def _family_groups(run: Run) -> Dict[str, List[str]]:
    with run.lock:
        groups = run.cache.get("families")
        if groups is None:
            groups = defaultdict(list)
            for tid in run.tasks:
                if tid in run.superseded and tid not in run.exported:
                    continue  # pre-amplification copy, replaced by its hardened version
                groups[run.family_of(tid)].append(tid)
            groups = dict(groups)
            run.cache["families"] = groups
        return groups


def _edge_distance(run: Run, parent: str, child: str) -> Tuple[Optional[float], str]:
    var = as_dict(_metadata(run.tasks.get(child) or {}).get("variation"))
    d = _num(var.get("distance"))
    if d is not None:
        return round(d, 4), "variator"
    if parent in run.tasks and child in run.tasks:
        return pair_distance(run, parent, child), "dashboard: 1 - Jaccard of 5-gram shingles"
    return None, "unknown"


def families(run: Run) -> Dict[str, Any]:
    groups = _family_groups(run)
    rows = rows_by_id(run)
    out = []
    for fam, members in groups.items():
        root = rows.get(fam)
        tiers = Counter(rows[m]["tier"] or ("root" if m == fam else "variant") for m in members if m in rows)
        dists = [_edge_distance(run, rows[m]["parent_id"], m)[0] for m in members
                 if m in rows and rows[m]["parent_id"]]
        statuses = Counter(rows[m]["status"] for m in members if m in rows)
        out.append({
            "family_id": fam,
            "title": (root or rows.get(members[0]) or {}).get("title", fam),
            "kind": (root or rows.get(members[0]) or {}).get("kind"),
            "language": (root or rows.get(members[0]) or {}).get("language"),
            "root_known": root is not None,
            "size": len(members),
            "variants": sum(1 for m in members if m != fam),
            "exported": statuses.get("exported", 0),
            "rejected": statuses.get("rejected", 0) + statuses.get("invalid", 0),
            "tiers": dict(tiers),
            "mean_distance": _mean(dists),
            "difficulties": dict(Counter(rows[m]["difficulty"] for m in members if m in rows)),
        })
    out.sort(key=lambda f: (-f["size"], str(f["title"]).lower(), f["family_id"]))
    multi = [f for f in out if f["size"] > 1]
    return {
        "families": out,
        "total": len(out),
        "with_variants": len(multi),
        "mean_size": _mean(f["size"] for f in multi),
        "variants": sum(f["variants"] for f in out),
    }


def family_tree(run: Run, fam: str) -> Optional[Dict[str, Any]]:
    groups = _family_groups(run)
    members = groups.get(fam)
    if not members:
        return None
    rows = rows_by_id(run)
    member_set = set(members)
    nodes: Dict[str, Dict[str, Any]] = {}
    for m in members:
        r = rows[m]
        nodes[m] = {k: r.get(k) for k in ("id", "title", "kind", "language", "origin", "status", "difficulty",
                                           "tier", "variator", "mutation_score", "pass_rate", "parent_id",
                                           "reasons", "n_tests", "irt_b", "contamination")}
    if fam not in nodes:  # parent not in this run (e.g. stages/ files missing)
        nodes[fam] = {"id": fam, "title": "(parent not recorded in this run)", "status": "missing",
                      "parent_id": None, "tier": None}
    edges = []
    for m in members:
        pid = nodes[m].get("parent_id")
        if pid and (pid in member_set or pid == fam):
            dist, how = _edge_distance(run, pid, m)
            nodes[m]["distance"] = dist
            edges.append({"id": f"{pid}->{m}", "source": pid, "target": m, "distance": dist,
                          "distance_source": how, "tier": nodes[m].get("tier"),
                          "variator": nodes[m].get("variator"), "status": nodes[m].get("status")})
    # depth via BFS from the root
    kids: Dict[str, List[str]] = defaultdict(list)
    for e in edges:
        kids[e["source"]].append(e["target"])
    depth = {fam: 0}
    queue = [fam]
    while queue:
        cur = queue.pop(0)
        for k in sorted(kids.get(cur, [])):
            if k not in depth:
                depth[k] = depth[cur] + 1
                queue.append(k)
    for nid, node in nodes.items():
        node["depth"] = depth.get(nid, 1 if nid != fam else 0)
        node["is_root"] = nid == fam
    ordered = sorted(nodes.values(), key=lambda n: (n["depth"], str(n.get("tier") or ""), n["id"]))
    return {"family_id": fam, "nodes": ordered, "edges": edges,
            "size": len(members), "depth": max(depth.values()) if depth else 0}


# ------------------------------------------------------------------ galaxy

def galaxy(run: Run) -> Dict[str, Any]:
    sim = similarity(run)
    rows = [r for r in all_rows(run) if r["status"] != "superseded"]
    keep = ("id", "title", "kind", "language", "origin", "status", "difficulty", "family_id", "parent_id",
            "tier", "mutation_score", "pass_rate", "contamination", "irt_b", "n_tests", "bug_type")
    nodes = [{k: r.get(k) for k in keep} for r in rows]
    ids = {r["id"] for r in rows}
    links: List[Dict[str, Any]] = []
    fam_pairs: Set[Tuple[str, str]] = set()
    for r in rows:
        pid = r.get("parent_id")
        if pid and pid in ids:
            dist, _how = _edge_distance(run, pid, r["id"])
            links.append({"source": pid, "target": r["id"], "type": "family", "weight": 1.0 - (dist or 0.0),
                          "distance": dist, "tier": r.get("tier")})
            fam_pairs.add(tuple(sorted((pid, r["id"]))))  # type: ignore[arg-type]
    seen: Set[Tuple[str, str]] = set()
    for a, neigh in sim["neighbors"].items():
        for b, j in neigh[:4]:
            key = tuple(sorted((a, b)))
            if key in seen or key in fam_pairs or j < 0.12:
                continue
            seen.add(key)  # type: ignore[arg-type]
            links.append({"source": key[0], "target": key[1], "type": "similar", "weight": j})
    return {"nodes": nodes, "links": links, "stats": sim["stats"]}


# ------------------------------------------------------------------ amplification / determinism

def _int(x: Any) -> Optional[int]:
    return int(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def amplification_summary(run: Run) -> Dict[str, Any]:
    """Mutation score before -> after mutation-guided test amplification.

    ``before`` / ``after`` are dataset-level means over the *exported* (else valid) tasks:
    an amplified task contributes its pre- and post-amplification scores, every other task
    its single score. ``amplified_before`` / ``_after`` average only the hardened tasks.
    The ``summary.json["amplification"]`` block (F7) supplies the stage counters.
    """
    with run.lock:
        cached = run.cache.get("amplification")
        if cached is not None:
            return cached
    sec = as_dict(run.section("amplification"))
    per = []
    befores, afters = [], []
    added = 0
    pool = run.exported_ids or [tid for tid in run.tasks if (run.reports.get(tid) or {}).get("valid")]
    pool_set = set(pool)
    for tid, t in run.tasks.items():
        rep = run.reports.get(tid)
        amp = amplification_of(t, rep)
        ms = mutation_score_of(rep)
        if amp and amp["before"] is not None:
            per.append({"id": tid, "before": amp["before"], "after": amp["after"] if amp["after"] is not None else ms,
                        "added_tests": amp["added_tests"], "from_task_id": amp["raw"].get("from_task_id")})
            added += amp["added_tests"]
        if tid not in pool_set:
            continue
        if amp and amp["before"] is not None:
            befores.append(amp["before"])
            afters.append(amp["after"] if amp["after"] is not None else ms)
        elif ms is not None:
            befores.append(ms)
            afters.append(ms)
    hardened = _int(sec.get("hardened"))
    out = {
        "available": bool(per) or bool(hardened),
        "enabled": sec.get("enabled") if sec else None,
        "tasks_amplified": len(per) if per else (hardened or 0),
        "hardened": hardened if hardened is not None else len(per),
        "candidates": _int(sec.get("candidates")),
        "failed": _int(sec.get("failed")),
        "unchanged": _int(sec.get("unchanged")),
        "target": _num(sec.get("target")),
        "added_tests": added if per else (_int(sec.get("tests_added", sec.get("added_tests"))) or 0),
        "before": _mean(befores),
        "after": _mean(afters),
        "amplified_before": _mean(p["before"] for p in per) if per else _num(sec.get("mean_before")),
        "amplified_after": _mean(p["after"] for p in per) if per else _num(sec.get("mean_after")),
        "per_task": sorted(per, key=lambda p: p["id"])[:500],
        "source": ("per-task metadata.amplification" if per else
                   ("summary.json amplification block" if sec else "none recorded")),
    }
    with run.lock:
        run.cache["amplification"] = out
    return out


def integrity(run: Run) -> Dict[str, Any]:
    with run.lock:
        cached = run.cache.get("integrity")
        if cached is not None:
            return cached
    prov = as_dict(run.manifest.get("provenance"))
    recorded = as_dict(prov.get("files"))
    files = []
    for name, info in sorted(recorded.items()):
        rec_sha = as_dict(info).get("sha256") if isinstance(info, dict) else (info if isinstance(info, str) else None)
        p = run.path / name
        actual = sha256_file(p)
        status = "missing" if actual is None else ("ok" if actual == rec_sha else "mismatch")
        files.append({"name": name, "recorded": rec_sha, "actual": actual, "status": status,
                      "bytes": p.stat().st_size if actual is not None else None})
    det = as_dict(run.section("determinism"))
    tasks_actual = sha256_file(run.path / "tasks.jsonl")
    tasks_recorded = det.get("tasks_sha256") or as_dict(recorded.get("tasks.jsonl")).get("sha256")
    verified = det.get("verified")
    if verified is None:
        for key in ("repro", "verify_repro"):
            blk = as_dict(run.extras.get(key))
            if "verified" in blk or "match" in blk or "identical" in blk:
                verified = bool(blk.get("verified", blk.get("match", blk.get("identical"))))
                det = {**blk, **det}
    out = {
        "files": files,
        "checked": len(files),
        "ok": sum(1 for f in files if f["status"] == "ok"),
        "all_ok": bool(files) and all(f["status"] == "ok" for f in files),
        "tasks_sha256": tasks_actual,
        "tasks_sha256_recorded": tasks_recorded,
        "tasks_match": (tasks_actual == tasks_recorded) if (tasks_actual and tasks_recorded) else None,
        "repro_verified": verified if isinstance(verified, bool) else None,
        "determinism": det or None,
        "seed": prov.get("seed", as_dict(run.manifest.get("config")).get("seed")),
        "code_sha256": prov.get("code_sha256"),
        "python": prov.get("python"),
        "platform": prov.get("platform"),
        "forgebench_version": prov.get("forgebench_version"),
    }
    with run.lock:
        run.cache["integrity"] = out
    return out


# ------------------------------------------------------------------ overview

STAGE_SEQUENCE = (
    ("generate", "Generate", "Mint candidate tasks from seeds and codebases"),
    ("validate", "Proof gate", "Reference passes 3x, start state fails, tests mutation-scored"),
    ("amplify", "Amplify", "Harden weak test suites with mutation-guided tests"),
    ("vary", "Vary", "Grow surface / structural / semantic variant families"),
    ("calibrate", "Calibrate", "Solver ladder, pass@k, IRT difficulty"),
    ("export", "Export", "SWE-bench JSONL, datacard, evidence"),
)


def _stage_counts(run: Run) -> Dict[str, Optional[int]]:
    m_counts = as_dict(run.manifest.get("counts"))
    stages = as_dict(run.manifest.get("stages"))
    rows = [r for r in all_rows(run) if r["status"] != "superseded"]
    base = [r for r in rows if r["origin"] != "variant"]
    variants = [r for r in rows if r["origin"] == "variant"]
    amp = amplification_summary(run)

    def first(*vals: Any) -> Optional[int]:
        for v in vals:
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                return int(v)
        return None

    return {
        "generate": first(m_counts.get("generated"), as_dict(stages.get("generate")).get("kept"), len(base)),
        "validate": first(m_counts.get("valid_base"), sum(1 for r in base if r["valid"])),
        "amplify": first(as_dict(stages.get("amplify")).get("amplified"), amp["tasks_amplified"] if amp["available"] else None),
        "vary": first(m_counts.get("valid_variants"), sum(1 for r in variants if r["valid"])),
        "variants_minted": first(m_counts.get("variants"), len(variants)),
        "calibrate": first(m_counts.get("calibrated"), len(run.calibrations)),
        "export": first(m_counts.get("exported"), len(run.exported_ids)),
    }


def _flagship(run: Run) -> Optional[Dict[str, Any]]:
    rows = [r for r in all_rows(run) if r["status"] == "exported"] or all_rows(run)
    if not rows:
        return None

    def text(r: Dict[str, Any]) -> str:
        t = run.tasks.get(r["id"]) or {}
        return f"{r['title']} {t.get('prompt', '')}".lower()

    for r in rows:
        if r["origin"] != "variant" and "discount" in text(r):
            return {"id": r["id"], "title": r["title"], "why": "discount-codes feature (organisers' example)"}
    ranked = sorted(rows, key=lambda r: (-(r["n_requirements"] or 0), -(r["children"] or 0),
                                         -(r["mutation_score"] or 0), r["id"]))
    r = ranked[0]
    return {"id": r["id"], "title": r["title"], "why": "most requirements / variants in this run"}


def traceability(run: Run) -> Dict[str, Any]:
    """F2P / P2P totals and acceptance-criterion -> test coverage over the valid tasks of a run."""
    f2p_tests = p2p_tests = tasks_f2p = ac_total = ac_mapped = tasks_req = tasks_full = certs = 0
    for tid, t in sorted(run.tasks.items()):
        rep = run.reports.get(tid)
        if rep is not None and not rep.get("valid"):
            continue
        md, vdet = _metadata(t), _vdetails(rep)
        certs += 1 if as_dict(vdet.get("certificate")) else 0
        f2p = as_list(md.get("FAIL_TO_PASS", md.get("fail_to_pass"))) or as_list(vdet.get("fail_to_pass"))
        p2p = as_list(md.get("PASS_TO_PASS", md.get("pass_to_pass"))) or as_list(vdet.get("pass_to_pass"))
        f2p_tests += len(f2p)
        p2p_tests += len(p2p)
        tasks_f2p += 1 if f2p else 0
        acs = {r["id"].upper() for r in requirements_of(t)}
        if not acs:
            continue
        tasks_req += 1
        amap = as_dict(md.get("ac_to_tests")) or as_dict(as_dict(vdet.get("ac_coverage")).get("map"))
        mapped = {str(k).upper() for k, v in amap.items() if as_list(v) or (isinstance(v, str) and v)}
        ac_total += len(acs)
        ac_mapped += len(acs & mapped)
        tasks_full += 1 if acs <= mapped else 0
    return {"fail_to_pass_tests": f2p_tests, "pass_to_pass_tests": p2p_tests, "tasks_with_f2p": tasks_f2p,
            "ac_total": ac_total, "ac_mapped": ac_mapped, "ac_coverage": _ratio(ac_mapped, ac_total),
            "tasks_with_requirements": tasks_req, "tasks_fully_mapped": tasks_full,
            "certificates": certs}


def overview(run: Run, review_counts: Dict[str, Any]) -> Dict[str, Any]:
    s, m = run.summary, run.manifest
    totals, val = as_dict(s.get("totals")), as_dict(s.get("validation"))
    counts, counts_valid = as_dict(s.get("counts")), as_dict(s.get("counts_valid"))
    rows = all_rows(run)
    fam = families(run)
    amp = amplification_summary(run)
    integ = integrity(run)
    sc = _stage_counts(run)
    exported = totals.get("exported", len(run.exported_ids))
    yield_ = as_dict(val.get("yield"))
    checked = val.get("checked", totals.get("validated", len(run.reports)))
    valid_n = val.get("valid", totals.get("valid", sum(1 for r in run.reports.values() if r.get("valid"))))
    solvers = []
    for name, st in as_dict(s.get("solvers")).items():
        st = as_dict(st)
        solvers.append({"solver": name, "attempts": st.get("attempts"), "passed": st.get("passed"),
                        "pass_rate": st.get("pass_rate"), "mean_duration_s": st.get("mean_duration_s"),
                        "control": name.split(":")[0] in CONTROL_SOLVERS})
    if not solvers and run.calibrations:
        solvers = solver_stats(run)
    comps = as_dict(m.get("components"))
    fallback_roles = sorted(r for r, label in comps.items() if str(label).startswith("fallback:"))
    stage_strip = []
    for key, label, desc in STAGE_SEQUENCE:
        stage_strip.append({"key": key, "label": label, "description": desc, "count": sc.get(key),
                            "duration_s": as_dict(as_dict(m.get("stages")).get(key)).get("duration_s"),
                            "crashed": bool(as_dict(as_dict(m.get("stages")).get(key)).get("crashed"))})
    prov = as_dict(m.get("provenance"))
    cfg = as_dict(m.get("config"))
    return {
        "run": {
            "id": run.id, "name": as_dict(s.get("run")).get("name") or run.id, "status": run.status(),
            "path": run.display_path(), "started_at": m.get("started_at"),
            "finished_at": m.get("finished_at") or s.get("generated_at"), "duration_s": m.get("duration_s"),
            "seed": prov.get("seed", cfg.get("seed")), "profile": cfg.get("profile") or None,
            "runner": comps.get("runner"), "python": prov.get("python") or as_dict(s.get("run")).get("python"),
            "forgebench_version": prov.get("forgebench_version"), "code_sha256": prov.get("code_sha256"),
            "summary_source": run.summary_source, "fallback_roles": fallback_roles,
            "components": len(comps), "warnings": len(as_list(m.get("warnings"))) + len(run.warnings),
            "errors": as_list(m.get("errors"))[:20],
        },
        "kpis": {
            "tasks_minted": exported,
            "candidates": len(run.tasks),
            "validity": {"yield": yield_.get("valid", totals.get("valid_pct")), "valid": valid_n, "checked": checked,
                         "base_yield": yield_.get("base_valid"), "variant_yield": yield_.get("variants_valid")},
            "mutation": {"mean": as_dict(s.get("mutation")).get("mean"),
                         "mean_valid": as_dict(s.get("mutation")).get("mean_valid"),
                         "before": amp["before"], "after": amp["after"], "amplified": amp["available"],
                         "tasks_amplified": amp["tasks_amplified"], "added_tests": amp["added_tests"]},
            "families": {"count": fam["with_variants"], "total": fam["total"], "mean_size": fam["mean_size"],
                         "variants": fam["variants"]},
            "determinism": {"tasks_sha256": integ["tasks_sha256"], "recorded": integ["tasks_sha256_recorded"],
                            "match": integ["tasks_match"], "repro_verified": integ["repro_verified"],
                            "files_ok": integ["ok"], "files_checked": integ["checked"], "seed": integ["seed"]},
            "traceability": traceability(run),
            "contamination": {"flagged": as_dict(s.get("contamination")).get("flagged"),
                              "checked": as_dict(s.get("contamination")).get("checked"),
                              "threshold": as_dict(s.get("contamination")).get("threshold")},
        },
        "stage_strip": stage_strip,
        "difficulty": counts_valid.get("difficulty") or counts.get("difficulty") or {},
        "kinds": counts.get("kind") or dict(Counter(r["kind"] for r in rows if r["kind"])),
        "languages": counts.get("language") or dict(Counter(r["language"] for r in rows if r["language"])),
        "origins": counts.get("origin") or dict(Counter(r["origin"] for r in rows if r["origin"])),
        "bug_types": counts.get("bug_type") or {},
        "variators": as_dict(s.get("variants")).get("by_variator") or {},
        "generators": dict(Counter(r["generator"] for r in rows if r["generator"] and r["valid"])),
        "tiers": dict(Counter(r["tier"] for r in rows if r["tier"] and r["valid"])),
        "mutation_histogram": as_list(as_dict(s.get("mutation")).get("histogram")),
        "solvers": solvers,
        "top_reasons": as_dict(val.get("reasons")),
        "funnel": as_list(s.get("funnel")),
        "flagship": _flagship(run),
        "review": review_counts,
    }


# ------------------------------------------------------------------ pipeline flow

def _rejections(run: Run) -> List[Dict[str, Any]]:
    """[{task_id, stage, reason, origin}] from stages/rejected.jsonl, else invalid reports."""
    out = []
    if run.rejected:
        for tid, recs in run.rejected.items():
            rec = recs[-1]
            reasons = as_list(rec.get("reasons")) or ["unspecified"]
            origin = rec.get("origin") or (run.tasks.get(tid) or {}).get("origin")
            out.append({"task_id": tid, "stage": rec.get("stage") or "validate", "reason": _reason_key(reasons[0]),
                        "full_reason": str(reasons[0]), "origin": origin})
    else:
        for tid, rep in run.reports.items():
            if rep.get("valid"):
                continue
            reasons = as_list(rep.get("reasons")) or ["unspecified"]
            origin = (run.tasks.get(tid) or {}).get("origin")
            out.append({"task_id": tid, "stage": "validate_variants" if origin == "variant" else "validate",
                        "reason": _reason_key(reasons[0]), "full_reason": str(reasons[0]), "origin": origin})
    return out


def pipeline(run: Run) -> Dict[str, Any]:
    m = run.manifest
    stages = as_dict(m.get("stages"))
    rows = [r for r in all_rows(run) if r["status"] != "superseded"]
    sc = _stage_counts(run)
    rej = _rejections(run)
    gate_rej = [r for r in rej if r["stage"] != "contamination"]
    contam_drop = sum(1 for r in rej if r["stage"] == "contamination")
    base_rows = [r for r in rows if r["origin"] != "variant"]
    var_rows = [r for r in rows if r["origin"] == "variant"]
    n_base = sc["generate"] or len(base_rows)
    n_var = sc["variants_minted"] or len(var_rows)
    base_valid = sc["validate"] or 0
    var_valid = sc["vary"] or 0
    exported = sc["export"] or 0
    calibrated_valid = sum(1 for tid in run.calibrations if (run.reports.get(tid) or {}).get("valid"))
    if not calibrated_valid:
        calibrated_valid = sc["calibrate"] or 0

    reason_counts = Counter(r["reason"] for r in gate_rej)
    top = [k for k, _ in reason_counts.most_common(5)]

    def bucket(reason: str) -> str:
        return reason if reason in top else "other"

    nodes: Dict[str, Dict[str, Any]] = {}

    def node(nid: str, label: str, kind: str) -> None:
        nodes.setdefault(nid, {"id": nid, "label": label, "kind": kind})

    links: List[Dict[str, Any]] = []

    def link(src: str, dst: str, value: Optional[int]) -> None:
        if value and value > 0:
            links.append({"source": src, "target": dst, "value": int(value)})

    node("generated", "Generated", "source")
    node("gate", "Proof gate passed", "gate")
    link("generated", "gate", base_valid)
    by_src = Counter((("variants" if r["origin"] == "variant" or r["stage"] == "validate_variants" else "generated"),
                      bucket(r["reason"])) for r in gate_rej)
    for (src, reason), cnt in sorted(by_src.items()):
        nid = f"rejected:{reason}"
        node(nid, reason, "rejected")
        if src == "variants":
            node("variants", "Variants minted", "source")
        link(src, nid, cnt)
    if n_var:
        node("variants", "Variants minted", "source")
        link("variants", "gate", var_valid)
    gate_in = base_valid + var_valid
    if calibrated_valid:
        node("calibrated", "Calibrated", "stage")
        link("gate", "calibrated", min(calibrated_valid, gate_in) if gate_in else calibrated_valid)
        kept_cal = max(0, calibrated_valid - contam_drop)
        node("exported", "Exported", "sink")
        link("calibrated", "exported", min(kept_cal, exported) if exported else kept_cal)
        if contam_drop:
            node("contaminated", "Contamination-dropped", "rejected")
            link("calibrated", "contaminated", contam_drop)
        uncal = max(0, exported - kept_cal)
        if uncal:
            link("gate", "exported", uncal)
    elif exported:
        node("exported", "Exported", "sink")
        link("gate", "exported", exported)
    used = {l["source"] for l in links} | {l["target"] for l in links}
    comps = as_dict(m.get("components"))
    role_stage = {"generate": ("generator",), "validate": ("runner", "validator", "mutation_tester", "overlay"),
                  "amplify": ("amplifier",), "vary": ("variation_engine", "variator"),
                  "calibrate": ("calibrator", "solver", "contamination_checker", "irt", "memorization", "report_card"),
                  "export": ("exporter", "evidence", "hf_export", "diversity")}
    stage_cards = []
    order = ["generate", "validate", "amplify", "vary", "validate_variants", "calibrate", "export"]
    extra = [k for k in stages if k not in order]
    for key in order + sorted(extra):
        st = as_dict(stages.get(key))
        if not st and key not in ("generate", "validate", "export"):
            continue
        base_key = "validate" if key == "validate_variants" else key
        roles = [{"role": r, "label": str(lbl), "fallback": str(lbl).startswith("fallback:")}
                 for r, lbl in sorted(comps.items())
                 if any(r == p or r.startswith(p + ":") or r.startswith(p) for p in role_stage.get(base_key, ()))]
        stage_cards.append({
            "key": key, "stats": {k: v for k, v in st.items() if not isinstance(v, (dict, list))},
            "details": {k: v for k, v in st.items() if isinstance(v, (dict, list))},
            "duration_s": st.get("duration_s"), "crashed": st.get("crashed"), "components": roles,
        })
    return {
        "nodes": [n for nid, n in nodes.items() if nid in used],
        "links": links,
        "counts": {"generated": n_base, "base_valid": base_valid, "variants": n_var, "variants_valid": var_valid,
                   "calibrated": calibrated_valid, "contamination_dropped": contam_drop, "exported": exported,
                   "rejected": len(gate_rej)},
        "reasons": [{"reason": k, "count": v} for k, v in reason_counts.most_common(20)],
        "rejections": rej[:500],
        "stages": stage_cards,
        "amplification": amplification_summary(run),
        "duration_s": m.get("duration_s"),
        "status": run.status(),
        "errors": as_list(m.get("errors"))[:50],
        "warnings": (as_list(m.get("warnings")) + run.warnings)[:50],
        "fallbacks_used": as_list(m.get("fallbacks_used")),
    }


# ------------------------------------------------------------------ models

def _attempt_matrix(run: Run) -> Dict[Tuple[str, str], Tuple[int, int]]:
    out: Dict[Tuple[str, str], List[int]] = {}
    for tid, cal in run.calibrations.items():
        for a in as_list(cal.get("attempts")):
            if not isinstance(a, dict):
                continue
            key = (str(a.get("solver") or "?"), tid)
            cur = out.setdefault(key, [0, 0])
            cur[0] += 1 if a.get("passed") else 0
            cur[1] += 1
    return {k: (v[0], v[1]) for k, v in out.items()}


def solver_stats(run: Run) -> List[Dict[str, Any]]:
    acc: Dict[str, List[Tuple[bool, float]]] = defaultdict(list)
    for cal in run.calibrations.values():
        for a in as_list(cal.get("attempts")):
            if isinstance(a, dict):
                acc[str(a.get("solver") or "?")].append((bool(a.get("passed")), float(_num(a.get("duration_s")) or 0.0)))
    out = []
    for name, rs in sorted(acc.items()):
        passed = sum(1 for p, _ in rs if p)
        out.append({"solver": name, "attempts": len(rs), "passed": passed, "pass_rate": _ratio(passed, len(rs)),
                    "mean_duration_s": _mean(d for _, d in rs), "control": name.split(":")[0] in CONTROL_SOLVERS})
    return out


def _sigmoid(x: float) -> float:
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


def rasch_map(responses: Dict[Tuple[str, str], Tuple[int, int]], sigma: float = 1.5,
              max_iter: int = 300, tol: float = 1e-6) -> Dict[str, Any]:
    """Joint MAP Rasch fit, P(pass) = sigmoid(theta_solver - b_task), N(0, sigma^2) priors.

    Newton steps alternating persons / items; deterministic. Used only when the run
    has no IRT block from forgebench.calibrate.irt.
    """
    persons = sorted({p for p, _ in responses})
    items = sorted({i for _, i in responses})
    theta = {p: 0.0 for p in persons}
    b = {i: 0.0 for i in items}
    by_p: Dict[str, List[Tuple[str, int, int]]] = defaultdict(list)
    by_i: Dict[str, List[Tuple[str, int, int]]] = defaultdict(list)
    for (p, i), (x, n) in responses.items():
        by_p[p].append((i, x, n))
        by_i[i].append((p, x, n))
    inv = 1.0 / (sigma * sigma)
    converged, it = False, 0
    for it in range(1, max_iter + 1):
        biggest = 0.0
        for p in persons:
            g, h = -theta[p] * inv, -inv
            for i, x, n in by_p[p]:
                pr = _sigmoid(theta[p] - b[i])
                g += x - n * pr
                h -= n * pr * (1.0 - pr)
            step = g / h
            theta[p] -= step
            biggest = max(biggest, abs(step))
        for i in items:
            g, h = -b[i] * inv, -inv
            for p, x, n in by_i[i]:
                pr = _sigmoid(theta[p] - b[i])
                g += n * pr - x
                h -= n * pr * (1.0 - pr)
            step = g / h
            b[i] -= step
            biggest = max(biggest, abs(step))
        if biggest < tol:
            converged = True
            break
    return {"solver_ability": {p: round(v, 4) for p, v in theta.items()},
            "task_difficulty": {i: round(v, 4) for i, v in b.items()},
            "converged": converged, "iterations": it, "prior_sigma": sigma}


def irt(run: Run) -> Dict[str, Any]:
    with run.lock:
        cached = run.cache.get("irt")
        if cached is not None:
            return cached
    sec = _irt_section(run)
    per_task = {tid: _num(_cdetails(c).get("irt_difficulty")) for tid, c in run.calibrations.items()}
    per_task = {k: v for k, v in per_task.items() if v is not None}
    sec_tasks = {str(k): _num(v) for k, v in as_dict(sec.get("task_difficulty")).items()}
    sec_solvers = {str(k): _num(v) for k, v in as_dict(sec.get("solver_ability")).items()}
    if sec_tasks or sec_solvers or (per_task and sec):
        out = {"available": True, "source": "forgebench.calibrate.irt",
               "task_difficulty": {**per_task, **sec_tasks}, "solver_ability": sec_solvers,
               "converged": sec.get("converged"),
               "raw": {k: v for k, v in sec.items() if k not in ("task_difficulty", "solver_ability")}}
    else:
        resp = {k: v for k, v in _attempt_matrix(run).items() if k[0].split(":")[0] not in CONTROL_SOLVERS}
        if per_task:
            out = {"available": True, "source": "calibration details (irt_difficulty)",
                   "task_difficulty": per_task, "solver_ability": {}, "converged": None}
        elif resp:
            fit = rasch_map(resp)
            out = {"available": True,
                   "source": "dashboard fallback: Rasch MAP fit of calibration.jsonl (control solvers excluded)",
                   **fit}
        else:
            out = {"available": False, "task_difficulty": {}, "solver_ability": {},
                   "source": "none",
                   "reason": "IRT needs at least one non-control solver (null / reference are controls)"}
    with run.lock:
        run.cache["irt"] = out
    return out


def models(run: Run) -> Dict[str, Any]:
    rows = rows_by_id(run)
    matrix = _attempt_matrix(run)
    solvers = sorted({s for s, _ in matrix})
    # breakdowns computed from raw attempts
    breakdown: Dict[str, Dict[str, Dict[str, List[int]]]] = {}
    for (solver, tid), (x, n) in matrix.items():
        r = rows.get(tid) or {}
        dims = {"kind": r.get("kind"), "origin": "variant" if r.get("origin") == "variant" else "base",
                "tier": r.get("tier") if r.get("origin") == "variant" else None,
                "difficulty": r.get("difficulty"), "language": r.get("language"), "bug_type": r.get("bug_type")}
        for dim, val in dims.items():
            if not val:
                continue
            cell = breakdown.setdefault(solver, {}).setdefault(dim, {}).setdefault(str(val), [0, 0])
            cell[0] += x
            cell[1] += n
    card = []
    stats = {s["solver"]: s for s in solver_stats(run)}
    for solver in solvers:
        st = stats.get(solver, {})
        card.append({
            "solver": solver, "control": solver.split(":")[0] in CONTROL_SOLVERS,
            "oracle": solver.split(":")[0] in ORACLE_SOLVERS,
            "attempts": st.get("attempts"), "passed": st.get("passed"), "pass_rate": st.get("pass_rate"),
            "mean_duration_s": st.get("mean_duration_s"),
            "by": {dim: {k: {"passed": v[0], "attempts": v[1], "rate": _ratio(v[0], v[1])}
                         for k, v in sorted(cells.items())}
                   for dim, cells in breakdown.get(solver, {}).items()},
        })
    # pass@k from calibration details
    pak: Dict[str, Dict[str, List[float]]] = defaultdict(lambda: defaultdict(list))
    for cal in run.calibrations.values():
        for solver, ks in as_dict(_cdetails(cal).get("pass_at_k")).items():
            for k, v in as_dict(ks).items():
                if _num(v) is not None:
                    pak[str(solver)][str(k)].append(float(v))
    pass_at_k = {s: {k: _mean(vs) for k, vs in sorted(ks.items(), key=lambda kv: float(kv[0]) if kv[0].replace('.', '', 1).isdigit() else 0)}
                 for s, ks in pak.items()}
    fit = irt(run)
    wright_items = [{"id": tid, "b": b, "title": (rows.get(tid) or {}).get("title"),
                     "difficulty": (rows.get(tid) or {}).get("difficulty"), "kind": (rows.get(tid) or {}).get("kind")}
                    for tid, b in sorted(fit.get("task_difficulty", {}).items()) if b is not None]
    wright_persons = [{"solver": s, "theta": th, "pass_rate": (stats.get(s) or {}).get("pass_rate")}
                      for s, th in sorted(fit.get("solver_ability", {}).items()) if th is not None]
    return {
        "solvers": solvers,
        "report_card": card,
        "report_card_f6": run.section("report_card"),
        "controls": run.section("controls"),
        "pass_at_k": pass_at_k,
        "irt": {k: v for k, v in fit.items() if k not in ("task_difficulty", "solver_ability")},
        "wright": {"items": wright_items, "persons": wright_persons, "source": fit.get("source")},
        "robustness": robustness(run),
    }


def robustness(run: Run) -> Dict[str, Any]:
    """Parent vs variant pass rates per solver (memorisation / robustness probe)."""
    sec = run.section("memorization") or run.section("robustness")
    matrix = _attempt_matrix(run)
    by_task: Dict[str, Dict[str, float]] = defaultdict(dict)
    for (solver, tid), (x, n) in matrix.items():
        by_task[tid][solver] = x / n if n else 0.0
    rows = rows_by_id(run)
    acc: Dict[str, Dict[str, Any]] = {}
    for tid, r in rows.items():
        pid = r.get("parent_id")
        if not pid or pid not in by_task or tid not in by_task:
            continue
        for solver, child_rate in by_task[tid].items():
            if solver not in by_task[pid]:
                continue
            a = acc.setdefault(solver, {"pairs": 0, "parent": 0.0, "variant": 0.0, "flips": 0, "by_tier": {}})
            parent_rate = by_task[pid][solver]
            a["pairs"] += 1
            a["parent"] += parent_rate
            a["variant"] += child_rate
            if parent_rate >= 0.5 > child_rate:
                a["flips"] += 1
            tier = r.get("tier") or "variant"
            bt = a["by_tier"].setdefault(tier, [0, 0.0, 0.0])
            bt[0] += 1
            bt[1] += parent_rate
            bt[2] += child_rate
    computed = []
    for solver, a in sorted(acc.items()):
        n = a["pairs"]
        computed.append({
            "solver": solver, "control": solver.split(":")[0] in CONTROL_SOLVERS, "pairs": n,
            "parent_pass_rate": round(a["parent"] / n, 4), "variant_pass_rate": round(a["variant"] / n, 4),
            "gap": round((a["parent"] - a["variant"]) / n, 4), "flips": a["flips"],
            "by_tier": {t: {"pairs": v[0], "parent": round(v[1] / v[0], 4), "variant": round(v[2] / v[0], 4)}
                        for t, v in sorted(a["by_tier"].items())},
        })
    flags = []
    for tid, cal in run.calibrations.items():
        rb = _cdetails(cal).get("robustness")
        if rb:
            flags.append({"id": tid, "title": (rows.get(tid) or {}).get("title"), "robustness": rb})
    return {"probe": sec, "probe_source": "forgebench.calibrate.memorization" if sec else None,
            "computed": computed, "computed_source": "dashboard: parent vs variant pass rate per solver",
            "flags": flags[:200]}


# ------------------------------------------------------------------ contamination

def contamination(run: Run) -> Dict[str, Any]:
    s = as_dict(run.summary.get("contamination"))
    thr = _num(s.get("threshold")) or _num(as_dict(run.manifest.get("config")).get("contamination_threshold")) or 0.8
    rows = rows_by_id(run)
    items = []
    for tid, cal in run.calibrations.items():
        det = _cdetails(cal)
        score = _num(cal.get("contamination_score")) or 0.0
        items.append({
            "id": tid, "title": (rows.get(tid) or {}).get("title", tid), "score": round(score, 4),
            "contaminated": bool(cal.get("contaminated")) or score >= thr,
            "nearest": det.get("contamination_match") or None,
            "robustness": det.get("robustness") or None,
            "kind": (rows.get(tid) or {}).get("kind"), "origin": (rows.get(tid) or {}).get("origin"),
            "status": (rows.get(tid) or {}).get("status"),
        })
    items.sort(key=lambda x: (-x["score"], x["id"]))
    bins = 20
    hist = [{"lo": round(i / bins, 3), "hi": round((i + 1) / bins, 3), "count": 0} for i in range(bins)]
    for it in items:
        idx = min(bins - 1, max(0, int(it["score"] * bins)))
        hist[idx]["count"] += 1
    comps = as_dict(run.manifest.get("components"))
    checker = comps.get("contamination_checker")
    dropped = [tid for tid, recs in run.rejected.items() if any(r.get("stage") == "contamination" for r in recs)]
    return {
        "threshold": thr, "checked": len(items),
        "flagged": sum(1 for i in items if i["contaminated"]),
        "dropped": dropped,
        "near_threshold": sum(1 for i in items if not i["contaminated"] and i["score"] >= 0.5 * thr),
        "mean": _mean(i["score"] for i in items), "max": max((i["score"] for i in items), default=None),
        "histogram": hist, "items": items[:2000],
        "checker": checker, "checker_fallback": str(checker or "").startswith("fallback:"),
        "section": run.section("contamination"),
    }


# ------------------------------------------------------------------ evidence

def _coverage_entropy(labels: Sequence[Tuple[Any, ...]]) -> Optional[float]:
    c = Counter(labels)
    if len(c) < 2:
        return 0.0 if c else None
    n = sum(c.values())
    h = -sum((v / n) * math.log(v / n) for v in c.values())
    return round(h / math.log(len(c)), 4)


def evidence(run: Run) -> Dict[str, Any]:
    s = run.summary
    rows = all_rows(run)
    valid_rows = [r for r in rows if r["valid"]] or rows
    sim = similarity(run)
    var_dists = []
    for r in rows:
        if r["parent_id"] and r["parent_id"] in run.tasks:
            d, _ = _edge_distance(run, r["parent_id"], r["id"])
            if d is not None:
                var_dists.append(d)
    diversity_sec = run.section("diversity")
    val = as_dict(s.get("validation"))
    mut = as_dict(s.get("mutation"))
    amp = amplification_summary(run)
    scores = [r["mutation_score"] for r in valid_rows if r["mutation_score"] is not None]
    req_rows = [r for r in rows if r["n_requirements"]]
    ac_full = 0
    for r in req_rows:
        t = run.tasks.get(r["id"]) or {}
        acs = {x["id"] for x in requirements_of(t)}
        mapped = {str(k).upper() for k, v in as_dict(_metadata(t).get("ac_to_tests")).items() if as_list(v)}
        if acs and acs <= mapped:
            ac_full += 1
    certs = sum(1 for rep in run.reports.values() if _vdetails(rep).get("certificate"))
    f2p = sum(1 for tid, rep in run.reports.items()
              if _vdetails(rep).get("fail_to_pass") or _metadata(run.tasks.get(tid) or {}).get("fail_to_pass"))
    integ = integrity(run)
    text = {}
    for name in ("EVIDENCE.md", "datacard.md"):
        p = run.path / name
        try:
            text[name] = p.read_text(encoding="utf-8") if p.is_file() else None
        except OSError:
            text[name] = None
    return {
        "different": {
            "diversity": diversity_sec,
            "computed": {
                **sim["stats"],
                "category_coverage": _coverage_entropy([(r["kind"], r["bug_type"], r["language"]) for r in rows]),
                "categories": len({(r["kind"], r["bug_type"], r["language"]) for r in rows}),
                "mean_variant_distance": _mean(var_dists),
                "variant_pairs": len(var_dists),
            },
            "counts": {
                "kind": dict(Counter(r["kind"] for r in rows if r["kind"])),
                "language": dict(Counter(r["language"] for r in rows if r["language"])),
                "bug_type": dict(Counter(r["bug_type"] for r in rows if r["bug_type"]).most_common(20)),
                "tier": dict(Counter(r["tier"] for r in rows if r["tier"])),
                "variator": dict(Counter(r["variator"] for r in rows if r["variator"]).most_common(20)),
                "generator": dict(Counter(r["generator"] for r in rows if r["generator"])),
                "domain": dict(Counter(r["domain"] for r in rows if r["domain"]).most_common(20)),
            },
        },
        "reliable": {
            "validation": {k: val.get(k) for k in ("checked", "reference_passes", "original_fails", "not_flaky", "valid")},
            "yield": as_dict(val.get("yield")),
            "reasons": as_dict(val.get("reasons")),
            "mutation": {k: mut.get(k) for k in ("mean", "median", "min", "max", "mean_valid", "mutants_total",
                                                  "mutants_killed", "scored")},
            "mutation_histogram": as_list(mut.get("histogram")),
            "strong_share": _ratio(sum(1 for x in scores if x >= STRONG_MUTATION), len(scores)),
            "amplification": {k: amp[k] for k in ("available", "tasks_amplified", "added_tests", "before", "after",
                                                   "amplified_before", "amplified_after", "source")},
            "ac_traceability": {"tasks_with_requirements": len(req_rows), "fully_mapped": ac_full},
            "certificates": certs,
            "fail_to_pass_recorded": f2p,
        },
        "repeatable": integ,
        "evidence_md": text.get("EVIDENCE.md"),
        "datacard_md": text.get("datacard.md"),
    }


# ------------------------------------------------------------------ task detail

def _norm_test_ref(ref: str, known: Sequence[str]) -> str:
    if ref in known:
        return ref
    tail = ref.split("::")[-1]
    for k in known:
        if k.endswith("::" + ref) or k.split("::")[-1] == tail:
            return k
    return ref


def _check_state(value: Any) -> Tuple[str, Optional[str]]:
    if isinstance(value, dict):
        ok = value.get("ok", value.get("passed", value.get("pass")))
        detail = value.get("detail") or value.get("reason") or value.get("message")
        return ("pass" if ok else "fail") if isinstance(ok, bool) else "na", (str(detail) if detail else None)
    if isinstance(value, bool):
        return ("pass" if value else "fail"), None
    return "na", (str(value) if value not in (None, "") else None)


def build_checks(run: Run, t: Dict[str, Any], rep: Optional[Dict[str, Any]], tests: List[Dict[str, Any]],
                 reqs: List[Dict[str, str]], ac_map: Dict[str, List[str]]) -> List[Dict[str, Any]]:
    det = _vdetails(rep)
    raw_checks = as_dict(det.get("checks"))
    reruns = as_dict(run.manifest.get("config")).get("reruns") or 3
    out: List[Dict[str, Any]] = []
    used: Set[str] = set()

    def from_raw(*names: str) -> Optional[Tuple[str, Optional[str]]]:
        for n in names:
            if n in raw_checks:
                used.add(n)
                return _check_state(raw_checks[n])
        return None

    def add(key: str, label: str, state: str, detail: Optional[str], source: str) -> None:
        out.append({"key": key, "label": label, "state": state, "detail": detail, "source": source})

    if rep is None:
        add("validated", "Validated by the proof gate", "na", "no validation report for this task in this run", "-")
        return out
    raw = from_raw("reference_passes", "reference_pass", "reference")
    add("reference_passes", f"Reference solution passes ({reruns}x rerun)",
        raw[0] if raw and raw[0] != "na" else ("pass" if rep.get("reference_passes") else "fail"),
        (raw[1] if raw else None) or ("hidden tests green on workspace + reference" if rep.get("reference_passes")
                                      else "reference does not pass the hidden tests"), "validation.jsonl")
    raw = from_raw("original_fails", "original_fail", "starting_state_fails")
    add("original_fails", "Starting workspace fails the hidden tests",
        raw[0] if raw and raw[0] != "na" else ("pass" if rep.get("original_fails") else "fail"),
        (raw[1] if raw else None) or ("the task is not already solved" if rep.get("original_fails")
                                      else "untouched workspace already passes: trivial task"), "validation.jsonl")
    raw = from_raw("not_flaky", "flaky", "deterministic")
    add("not_flaky", "Deterministic verdict on every rerun",
        raw[0] if raw and raw[0] != "na" and "flaky" not in raw_checks else ("fail" if rep.get("flaky") else "pass"),
        (raw[1] if raw else None) or (f"{reruns} identical reruns" if not rep.get("flaky") else "verdict changed between reruns"),
        "validation.jsonl")
    f2p = [x for x in tests if x["role"] == "fail_to_pass"]
    p2p = [x for x in tests if x["role"] == "pass_to_pass"]
    raw = from_raw("fail_to_pass", "f2p_p2p", "per_test")
    if f2p or p2p:
        add("f2p_p2p", "FAIL_TO_PASS / PASS_TO_PASS known per test", raw[0] if raw and raw[0] != "na" else "pass",
            f"{len(f2p)} fail-to-pass, {len(p2p)} pass-to-pass", "validation details")
    else:
        add("f2p_p2p", "FAIL_TO_PASS / PASS_TO_PASS known per test", "na", "per-test outcomes not recorded in this run", "-")
    raw = from_raw("ac_coverage", "acceptance_criteria", "ac_to_tests")
    if reqs:
        covered = sum(1 for r in reqs if ac_map.get(r["id"]))
        add("ac_coverage", "Every acceptance criterion maps to a test",
            raw[0] if raw and raw[0] != "na" else ("pass" if covered == len(reqs) else "fail"),
            f"{covered}/{len(reqs)} criteria covered", "task metadata")
    else:
        add("ac_coverage", "Every acceptance criterion maps to a test", "na",
            "no structured acceptance criteria on this task", "-")
    ms = mutation_score_of(rep)
    amp = amplification_of(t, rep)
    raw = from_raw("mutation", "mutation_score", "tests_strong")
    if ms is not None:
        detail = f"{rep.get('mutants_killed', '?')}/{rep.get('mutants_total', '?')} mutants killed ({ms:.0%})"
        if amp and amp["before"] is not None and amp["after"] is not None:
            detail += f"; amplified {amp['before']:.0%} -> {amp['after']:.0%} (+{amp['added_tests']} tests)"
        add("mutation", "Hidden tests are mutation-strong", raw[0] if raw and raw[0] != "na" else
            ("pass" if ms >= STRONG_MUTATION else "warn"), detail, "validation.jsonl")
    else:
        add("mutation", "Hidden tests are mutation-strong", "na", "mutation testing not recorded", "-")
    for key, label in (("leakage", "No solution leakage into the prompt or workspace"),
                       ("stub_probe", "Stub / shortcut solutions are rejected")):
        raw = from_raw(key)
        val = det.get(key)
        if raw is not None:
            add(key, label, raw[0], raw[1], "validation details")
        elif val is not None:
            st, d = _check_state(val)
            add(key, label, st, d, "validation details")
        else:
            add(key, label, "na", "probe not recorded in this run", "-")
    cert = det.get("certificate")
    raw = from_raw("certificate")
    if cert:
        sha = as_dict(cert).get("sha256") if isinstance(cert, dict) else None
        detail = None
        if isinstance(sha, dict):
            detail = ", ".join(f"{k} {str(v)[:10]}" for k, v in sorted(sha.items()))
        add("certificate", "Validity certificate with content hashes", raw[0] if raw and raw[0] != "na" else "pass",
            detail or "certificate recorded", "validation details")
    else:
        add("certificate", "Validity certificate with content hashes", "na", "no certificate in this run", "-")
    for name, value in raw_checks.items():
        if name in used:
            continue
        st, d = _check_state(value)
        add(name, name.replace("_", " ").capitalize(), st, d, "validation details")
    return out


def task_detail(run: Run, tid: str) -> Dict[str, Any]:
    t = run.tasks[tid]
    rep, cal = run.reports.get(tid), run.calibrations.get(tid)
    md = _metadata(t)
    vdet, cdet = _vdetails(rep), _cdetails(cal)
    row = rows_by_id(run).get(tid) or task_row(run, tid)
    tests_spec = as_dict(t.get("tests"))
    static_ids = run.test_ids(tid)
    f2p_raw = as_list(md.get("FAIL_TO_PASS", md.get("fail_to_pass"))) or as_list(vdet.get("fail_to_pass"))
    p2p_raw = as_list(md.get("PASS_TO_PASS", md.get("pass_to_pass"))) or as_list(vdet.get("pass_to_pass"))
    per_raw = as_dict(vdet.get("per_test")) or as_dict(md.get("per_test"))
    orig_map: Dict[str, Any] = {}
    if isinstance(per_raw.get("reference"), dict) and isinstance(per_raw.get("original"), dict):
        per_test, orig_map = dict(per_raw["reference"]), dict(per_raw["original"])
        names = sorted(set(per_test) | set(orig_map))
        if not f2p_raw:
            f2p_raw = [n for n in names if per_test.get(n) and not orig_map.get(n)]
        if not p2p_raw:
            p2p_raw = [n for n in names if per_test.get(n) and orig_map.get(n)]
    else:
        per_test = per_raw
    reqs = requirements_of(t)
    ac_raw = as_dict(md.get("ac_to_tests")) or as_dict(as_dict(vdet.get("ac_coverage")).get("map"))
    known: List[str] = list(static_ids)
    for ref in [*per_test.keys(), *f2p_raw, *p2p_raw]:
        ref = _norm_test_ref(str(ref), known)
        if ref not in known:
            known.append(ref)
    ac_map: Dict[str, List[str]] = {}
    for ac, refs in ac_raw.items():
        mapped = []
        for ref in as_list(refs) if not isinstance(refs, str) else [refs]:
            nref = _norm_test_ref(str(ref), known)
            if nref not in known:
                known.append(nref)
            mapped.append(nref)
        ac_map[str(ac).upper()] = mapped
    f2p = {_norm_test_ref(str(x), known) for x in f2p_raw}
    p2p = {_norm_test_ref(str(x), known) for x in p2p_raw}
    per_norm = {_norm_test_ref(str(k), known): v for k, v in per_test.items()}
    orig_norm = {_norm_test_ref(str(k), known): v for k, v in orig_map.items()}
    amp = amplification_of(t, rep)
    added_ids = {_norm_test_ref(x, known) for x in (amp["added_test_ids"] if amp else [])}
    amp_file = amp.get("file") if amp else None
    tests = []
    for ref in known:
        path, _, name = ref.rpartition("::")
        passed = per_norm.get(ref)
        if isinstance(passed, dict):
            passed = passed.get("reference", passed.get("passed"))
        tests.append({
            "id": ref, "file": path or None, "name": name or ref,
            "role": "fail_to_pass" if ref in f2p else ("pass_to_pass" if ref in p2p else None),
            "passed": passed if isinstance(passed, bool) else None,
            "original_passed": orig_norm.get(ref) if isinstance(orig_norm.get(ref), bool) else None,
            "acs": sorted(ac for ac, refs in ac_map.items() if ref in refs),
            "amplified": ref in added_ids or bool(amp_file and path == amp_file),
        })
    req_ids = [r["id"].upper() for r in reqs]
    for ac in ac_map:
        if ac not in req_ids:
            reqs.append({"id": ac, "text": ""})
            req_ids.append(ac)
    for r in reqs:
        r["id"] = r["id"].upper()
        r["tests"] = ac_map.get(r["id"], [])  # type: ignore[assignment]
    checks = build_checks(run, t, rep, tests, reqs, ac_map)
    ws, ref_files, test_files = as_list(t.get("workspace")), as_list(t.get("reference_solution")), as_list(tests_spec.get("files"))
    ws_map = {f.get("path"): f.get("content", "") for f in ws if isinstance(f, dict)}
    ref_diffs = []
    for d in file_diffs(ws, ref_files):
        p = d.get("path")
        new = next((f.get("content", "") for f in ref_files if isinstance(f, dict) and f.get("path") == p), None)
        ref_diffs.append({**d, "old": ws_map.get(p), "new": new, "language": lang_of_path(str(p), str(t.get("language") or "text"))})

    def files(blobs: List[Any]) -> List[Dict[str, Any]]:
        return [{"path": f.get("path"), "content": f.get("content", ""),
                 "language": lang_of_path(str(f.get("path")), str(t.get("language") or "text")),
                 "lines": str(f.get("content", "")).count("\n") + 1}
                for f in blobs if isinstance(f, dict) and f.get("path")]

    # family context
    fam = run.family_of(tid)
    rows = rows_by_id(run)
    parent_id = t.get("parent_id")
    ancestors = []
    cur = parent_id
    seen = {tid}
    while cur and cur not in seen:
        seen.add(cur)
        pr = rows.get(cur)
        ancestors.append(pr or {"id": cur, "title": "(not in run)", "status": "missing"})
        cur = (run.tasks.get(cur) or {}).get("parent_id")
    children = [rows[c] for c in run.children(tid) if c in rows]
    siblings = [rows[c] for c in run.children(parent_id) if c in rows and c != tid] if parent_id else []
    sim = similarity(run)
    neighbors = [{"id": nid, "title": (rows.get(nid) or {}).get("title"), "similarity": j,
                  "family": (rows.get(nid) or {}).get("family_id") == fam}
                 for nid, j in sim["neighbors"].get(tid, [])[:6]]
    irt_fit = irt(run)
    return {
        "task": t,
        "row": row,
        "status": run.status_of(tid),
        "validation": rep,
        "calibration": cal,
        "rejection": run.rejected.get(tid),
        "requirements": reqs,
        "tests": tests,
        "test_framework": tests_spec.get("framework"),
        "test_command": tests_spec.get("command"),
        "checks": checks,
        "certificate": vdet.get("certificate"),
        "diffs": ref_diffs,
        "files": {"workspace": files(ws), "reference": files(ref_files), "tests": files(test_files)},
        "attempts": as_list((cal or {}).get("attempts")),
        "pass_at_k": cdet.get("pass_at_k"),
        "samples": cdet.get("samples"),
        "irt_b": row.get("irt_b") if row.get("irt_b") is not None else as_dict(irt_fit.get("task_difficulty")).get(tid),
        "irt_source": irt_fit.get("source"),
        "contamination": {"score": (cal or {}).get("contamination_score"), "contaminated": (cal or {}).get("contaminated"),
                          "nearest": cdet.get("contamination_match"), "robustness": cdet.get("robustness")},
        "variation": md.get("variation"),
        "bug": md.get("bug"),
        "amplification": {k: v for k, v in amp.items() if k != "raw"} if amp else None,
        "knobs": md.get("difficulty_knobs"),
        "family": {"family_id": fam, "size": len(_family_groups(run).get(fam, [])), "ancestors": ancestors,
                   "children": children, "siblings": siblings},
        "neighbors": neighbors,
    }


# ------------------------------------------------------------------ review queue

def review_hints(run: Run, r: Dict[str, Any], thr: float) -> Tuple[float, List[str]]:
    hints: List[str] = []
    score = 0.0
    ms = r.get("mutation_score")
    if ms is not None and ms < STRONG_MUTATION:
        hints.append(f"weak tests: mutation score {ms:.0%}")
        score += 3 * (STRONG_MUTATION - ms) + 1
    c = r.get("contamination")
    if c is not None and c >= 0.5 * thr:
        hints.append(f"contamination {c:.2f} (threshold {thr:.2f})")
        score += 2 + c
    if r.get("difficulty") == "unsolved":
        hints.append("no calibration solver solved it: confirm the spec is solvable")
        score += 1.5
    pr = r.get("pass_rate")
    if pr is not None and pr >= 0.999 and r.get("difficulty") not in ("uncalibrated",):
        hints.append("every solver solved it: possibly too easy")
        score += 0.5
    d = r.get("distance")
    if r.get("origin") == "variant" and d is not None and d < 0.1:
        hints.append(f"near-duplicate of its parent (distance {d:.2f})")
        score += 1.0
    if r.get("amplified"):
        hints.append("tests were auto-hardened: confirm the new tests match the spec")
        score += 1.0
    if r.get("kind") == "feature" and not r.get("n_requirements"):
        hints.append("feature task without structured acceptance criteria")
        score += 0.5
    if r.get("status") == "valid":
        hints.append("valid but not exported")
        score += 0.25
    return round(score, 3), hints


def review_queue(run: Run, latest: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    thr = _num(as_dict(run.summary.get("contamination")).get("threshold")) or 0.8
    out = []
    for r in all_rows(run):
        if r["status"] not in ("exported", "valid"):
            continue
        prio, hints = review_hints(run, r, thr)
        dec = latest.get(r["id"])
        out.append({**{k: r.get(k) for k in ("id", "title", "kind", "language", "origin", "difficulty", "tier",
                                             "mutation_score", "pass_rate", "contamination", "status",
                                             "family_id", "n_tests", "n_requirements")},
                    "priority": prio, "hints": hints, "decision": dec.get("decision") if dec else None,
                    "note": dec.get("note") if dec else None, "decided_at": dec.get("ts") if dec else None})
    order = {None: 0, "flag": 1, "reject": 2, "approve": 3}
    out.sort(key=lambda x: (order.get(x["decision"], 4), -x["priority"], x["id"]))
    return out
