"""API tests for the ForgeBench dashboard (owner F8).

Builds a realistic run folder in ``tmp_path`` from the golden fixtures (base tasks,
variants, rejections, a contamination drop, v2 ``details`` blocks, manifest with
file hashes, review log) and exercises every endpoint with FastAPI's TestClient.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from dashboard.app import create_app  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
RUN_ID = "20261126-000000"


def _load(name: str) -> Dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def _jsonl(path: Path, rows: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows), encoding="utf-8")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _report(tid: str, valid: bool = True, ms: float = 1.0, killed: int = 10, total: int = 10,
            reasons=None, details=None, ref=True, orig=True, flaky=False) -> Dict[str, Any]:
    return {"task_id": tid, "reference_passes": ref, "original_fails": orig, "flaky": flaky,
            "mutation_score": ms if valid else None, "mutants_total": total if valid else 0,
            "mutants_killed": killed if valid else 0, "reasons": list(reasons or []), "valid": valid,
            "details": details or {}}


def _cal(tid: str, outcomes: Dict[str, bool], difficulty: str, cont: float = 0.0,
         details=None) -> Dict[str, Any]:
    attempts = [{"solver": s, "passed": p, "duration_s": 0.5, "error": None} for s, p in outcomes.items()]
    real = [p for s, p in outcomes.items() if s not in ("null", "reference")]
    rate = sum(real) / len(real) if real else 0.0
    return {"task_id": tid, "attempts": attempts, "pass_rate": rate, "difficulty": difficulty,
            "contamination_score": cont, "contaminated": cont >= 0.8, "details": details or {}}


@pytest.fixture
def run_dir(tmp_path: Path) -> Path:
    root = tmp_path / "runs"
    d = root / RUN_ID
    bug, feat, weak = _load("bugfix_valid"), _load("feature_valid"), _load("weak_tests")
    js, invalid, flaky = _load("js_bugfix_valid"), _load("invalid_original_passes"), _load("flaky")

    feat["metadata"].update({
        "requirements": ["AC1: lowercase everything", "AC2: runs of symbols become one dash",
                         "AC3: no leading or trailing dash"],
        "ac_to_tests": {"AC1": ["test_simple", "test_digits_kept"], "AC2": ["test_punctuation_runs_collapse"],
                        "AC3": ["tests/test_textutils.py::test_strip_edges"]},
        "domain": "text",
    })
    weak["metadata"]["amplification"] = {"before": 0.4, "after": 0.9, "added_tests": ["tests/test_amp.py::test_amp_1"],
                                         "file": "tests/test_amp.py"}

    v1 = copy.deepcopy(bug)
    v1.update(task_id="variant-aaaaaaaaaa", origin="variant", parent_id=bug["task_id"],
              title="Fix inclusive upper bound in count_between")
    for blob in v1["workspace"] + v1["reference_solution"] + v1["tests"]["files"]:
        blob["content"] = blob["content"].replace("count_in_range", "count_between")
    v1["metadata"] = {"variation": {"variator": "rename_identifiers", "tier": "surface", "distance": 0.31}}
    v1["tags"] = ["off-by-one", "tier:surface"]
    v2 = copy.deepcopy(bug)
    v2.update(task_id="variant-bbbbbbbbbb", origin="variant", parent_id=bug["task_id"],
              title="(broken) semantic variant", prompt=bug["prompt"] + " Values are floats.")
    v2["metadata"] = {"variation": {"variator": "domain_shift", "tier": "semantic"}}
    v3 = copy.deepcopy(feat)
    v3.update(task_id="variant-cccccccccc", origin="variant", parent_id=feat["task_id"],
              title="Implement slugify (structural)")
    v3["metadata"] = {"variation": {"variator": "extract_helper", "tier": "structural", "distance": 0.22}}

    base = [bug, feat, weak, js, invalid, flaky]
    variants = [v1, v2, v3]
    exported = [bug, feat, weak, js, v1]
    _jsonl(d / "stages" / "generated.jsonl", base)
    _jsonl(d / "stages" / "variants.jsonl", variants)
    _jsonl(d / "tasks.jsonl", exported)
    _jsonl(d / "stages" / "rejected.jsonl", [
        {"task_id": invalid["task_id"], "stage": "validate", "origin": "synthetic",
         "reasons": ["original passes: task trivial"]},
        {"task_id": flaky["task_id"], "stage": "validate", "origin": "synthetic", "reasons": ["flaky: 2/3 passes"]},
        {"task_id": "variant-bbbbbbbbbb", "stage": "validate_variants", "origin": "variant",
         "reasons": ["reference fails: 1 test failed"]},
        {"task_id": "variant-cccccccccc", "stage": "contamination", "origin": "variant",
         "reasons": ["contamination score 0.91 >= 0.80"]},
    ])
    feat_details = {
        "checks": {"reference_passes": {"ok": True, "detail": "6/6 tests pass x3"},
                   "env_hygiene": {"ok": True, "detail": "no network, temp dir"}},
        "fail_to_pass": ["tests/test_textutils.py::test_simple", "tests/test_textutils.py::test_strip_edges",
                         "tests/test_textutils.py::test_punctuation_runs_collapse",
                         "tests/test_textutils.py::test_digits_kept"],
        "pass_to_pass": ["tests/test_textutils.py::test_empty"],
        "per_test": {"tests/test_textutils.py::test_simple": True, "tests/test_textutils.py::test_empty": True},
        "leakage": {"ok": True, "detail": "reference not present in workspace"},
        "stub_probe": {"ok": True, "detail": "return-None stub fails 5 tests"},
        "certificate": {"sha256": {"workspace": "ab" * 32, "reference": "cd" * 32, "tests": "ef" * 32},
                        "runner": "subprocess", "python": "3.14"},
    }
    reports = [
        _report(bug["task_id"]), _report(feat["task_id"], ms=0.95, killed=19, total=20, details=feat_details),
        _report(weak["task_id"], ms=0.9, killed=9, total=10), _report(js["task_id"], ms=0.75, killed=3, total=4),
        _report(invalid["task_id"], valid=False, orig=False, reasons=["original passes: task trivial"]),
        _report(flaky["task_id"], valid=False, flaky=True, reasons=["flaky: 2/3 passes"]),
        _report("variant-aaaaaaaaaa", ms=1.0),
        _report("variant-bbbbbbbbbb", valid=False, ref=False, reasons=["reference fails: 1 test failed"]),
        _report("variant-cccccccccc", ms=0.9),
    ]
    _jsonl(d / "validation.jsonl", reports)
    cals = [
        _cal(bug["task_id"], {"null": False, "reference": True, "heuristic": True, "ollama:qwen2.5:7b": True}, "easy",
             details={"pass_at_k": {"ollama:qwen2.5:7b": {"1": 1.0}}}),
        _cal(feat["task_id"], {"null": False, "reference": True, "heuristic": False, "ollama:qwen2.5:7b": True},
             "medium", cont=0.45,
             details={"contamination_match": {"id": "HumanEval/xx", "source": "humaneval", "score": 0.45}}),
        _cal(weak["task_id"], {"null": False, "reference": True, "heuristic": False, "ollama:qwen2.5:7b": False},
             "unsolved"),
        _cal(js["task_id"], {"null": False, "reference": True, "heuristic": True, "ollama:qwen2.5:7b": False}, "medium"),
        _cal("variant-aaaaaaaaaa", {"null": False, "reference": True, "heuristic": True, "ollama:qwen2.5:7b": False},
             "medium"),
        _cal("variant-cccccccccc", {"null": False, "reference": True, "heuristic": False, "ollama:qwen2.5:7b": True},
             "medium", cont=0.91,
             details={"contamination_match": {"id": "MBPP/7", "source": "mbpp", "score": 0.91}}),
    ]
    _jsonl(d / "calibration.jsonl", cals)
    try:
        from forgebench.report.export import compute_summary
        summary = compute_summary(exported, reports, cals, run_meta={"name": RUN_ID})
        (d / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    except Exception:  # noqa: BLE001 - the API computes a summary itself when the file is missing
        pass
    (d / "pipeline.log").write_text(
        "2026-11-26 10:00:00,001 INFO forgebench.pipeline: == stage: generate\n"
        "2026-11-26 10:00:01,002 WARNING forgebench.registry: generator x: using built-in fallback\n"
        "2026-11-26 10:00:02,003 ERROR forgebench.pipeline: something odd\nTraceback line\n", encoding="utf-8")
    (d / "EVIDENCE.md").write_text("# Evidence\n\nDifferent, reliable, repeatable.\n", encoding="utf-8")
    files = {n: {"sha256": _sha(d / n), "bytes": (d / n).stat().st_size}
             for n in ("tasks.jsonl", "validation.jsonl", "calibration.jsonl", "stages/generated.jsonl")}
    manifest = {
        "manifest_version": 1, "run_id": RUN_ID, "status": "completed", "started_at": "2026-11-26T10:00:00+00:00",
        "finished_at": "2026-11-26T10:00:42+00:00", "duration_s": 42.0,
        "config": {"seed": 7, "reruns": 3, "contamination_threshold": 0.8, "profile": "demo"},
        "counts": {"generated": 6, "valid_base": 4, "variants": 3, "valid_variants": 2, "calibrated": 6,
                   "contaminated": 1, "exported": 5},
        "stages": {"generate": {"kept": 6, "duration_s": 0.1}, "validate": {"input": 6, "valid": 4, "duration_s": 9.5},
                   "vary": {"input": 4, "variants": 3, "duration_s": 0.2},
                   "validate_variants": {"input": 3, "valid": 2, "duration_s": 4.0},
                   "calibrate": {"input": 6, "calibrated": 6, "duration_s": 20.0},
                   "export": {"tasks": 5, "duration_s": 0.1}},
        "components": {"generator:synthetic": "forgebench.generators.synthetic.SyntheticBugGenerator",
                       "validator": "forgebench.validate.validator.Validator",
                       "runner": "fallback:forgebench.registry.FallbackSubprocessRunner (x)",
                       "calibrator": "forgebench.calibrate.calibrator.Calibrator"},
        "fallbacks_used": ["runner"], "warnings": [], "errors": [],
        "provenance": {"seed": 7, "python": "3.14.6", "code_sha256": "12" * 32, "forgebench_version": "0.1.0",
                       "files": files},
    }
    (d / "run_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return d


@pytest.fixture
def client(run_dir: Path) -> TestClient:
    return TestClient(create_app(str(run_dir.parent)))


BUG = "synthetic-7eda5ca1b8"
FEAT = "synthetic-d238ed3a61"
WEAK = "synthetic-f99f980085"


# ------------------------------------------------------------------ runs

def test_health_and_runs(client):
    h = client.get("/api/health").json()
    assert h["ok"] is True and h["runs"] == 1 and h["latest"] == RUN_ID
    runs = client.get("/api/runs").json()
    assert runs["latest"] == RUN_ID
    r = runs["runs"][0]
    assert r["status"] == "completed" and r["seed"] == 7 and r["candidates"] == 9 and r["exported"] == 5


def test_run_info_and_latest_alias(client):
    info = client.get("/api/runs/latest").json()
    assert info["id"] == RUN_ID
    assert info["manifest"]["counts"]["exported"] == 5
    names = {f["name"] for f in info["files"]}
    assert {"tasks.jsonl", "EVIDENCE.md", "stages/generated.jsonl"} <= names


@pytest.mark.parametrize("bad", ["nope", "..", "..%2F..", "%2e%2e"])
def test_unknown_or_traversal_run_is_404(client, bad):
    assert client.get(f"/api/runs/{bad}/overview").status_code == 404


# ------------------------------------------------------------------ overview / pipeline

def test_overview_kpis(client):
    ov = client.get(f"/api/runs/{RUN_ID}/overview").json()
    k = ov["kpis"]
    assert k["tasks_minted"] == 5 and k["candidates"] == 9
    assert k["families"]["count"] == 2  # bug fix (+2 variants) and feature (+1 variant)
    assert k["mutation"]["amplified"] is True and k["mutation"]["tasks_amplified"] == 1
    assert k["mutation"]["before"] < k["mutation"]["after"]
    assert k["determinism"]["match"] is True and k["determinism"]["files_ok"] == 4
    assert ov["run"]["fallback_roles"] == ["runner"]
    assert [s["key"] for s in ov["stage_strip"]][:2] == ["generate", "validate"]
    assert ov["flagship"]["id"]
    tr = k["traceability"]
    assert tr["tasks_with_requirements"] >= 1 and tr["ac_total"] >= tr["ac_mapped"] >= 1
    assert 0 < tr["ac_coverage"] <= 1
    assert tr["fail_to_pass_tests"] >= 1 and tr["tasks_with_f2p"] >= 1
    assert tr["certificates"] >= 1
    assert isinstance(ov["generators"], dict) and isinstance(ov["tiers"], dict)


def test_pipeline_flow(client):
    p = client.get(f"/api/runs/{RUN_ID}/pipeline").json()
    links = {(l["source"], l["target"]): l["value"] for l in p["links"]}
    assert links[("generated", "gate")] == 4
    assert links[("variants", "gate")] == 2
    assert links[("calibrated", "contaminated")] == 1
    assert sum(v for (s, t), v in links.items() if t == "exported") == 5
    assert any(n["id"].startswith("rejected:") for n in p["nodes"])
    reasons = {r["reason"] for r in p["reasons"]}
    assert {"original passes", "flaky", "reference fails"} <= reasons
    runner_stage = next(s for s in p["stages"] if s["key"] == "validate")
    assert any(c["fallback"] for c in runner_stage["components"])


# ------------------------------------------------------------------ tasks

def test_tasks_list_filters_sort_paging(client):
    base = f"/api/runs/{RUN_ID}/tasks"
    allr = client.get(base, params={"limit": 0}).json()
    assert allr["total"] == 9 and len(allr["items"]) == 9
    assert allr["facets"]["status"] == {"exported": 5, "rejected": 4}
    exp = client.get(base, params={"status": "exported"}).json()
    assert exp["total"] == 5
    feat = client.get(base, params={"kind": "feature", "status": "exported"}).json()
    assert [r["id"] for r in feat["items"]] == [FEAT]
    assert client.get(base, params={"q": "SLUGIFY"}).json()["total"] == 2
    assert client.get(base, params={"q": "under-counts"}).json()["total"] >= 1  # prompt text search
    srt = client.get(base, params={"status": "exported", "sort": "mutation_score", "order": "desc"}).json()
    scores = [r["mutation_score"] for r in srt["items"]]
    assert scores == sorted(scores, reverse=True)
    page = client.get(base, params={"limit": 2, "offset": 2}).json()
    assert len(page["items"]) == 2 and page["total"] == 9
    assert client.get(base, params={"sort": "evil"}).status_code == 422
    tiers = client.get(base, params={"tier": "surface"}).json()
    assert [r["id"] for r in tiers["items"]] == ["variant-aaaaaaaaaa"]


def test_task_detail_traceability_and_certificate(client):
    d = client.get(f"/api/runs/{RUN_ID}/tasks/{FEAT}").json()
    assert d["status"] == "exported"
    reqs = {r["id"]: r for r in d["requirements"]}
    assert set(reqs) == {"AC1", "AC2", "AC3"}
    assert "tests/test_textutils.py::test_simple" in reqs["AC1"]["tests"]
    tests = {t["id"]: t for t in d["tests"]}
    assert tests["tests/test_textutils.py::test_simple"]["role"] == "fail_to_pass"
    assert tests["tests/test_textutils.py::test_empty"]["role"] == "pass_to_pass"
    assert tests["tests/test_textutils.py::test_strip_edges"]["acs"] == ["AC3"]
    checks = {c["key"]: c for c in d["checks"]}
    assert checks["ac_coverage"]["state"] == "pass"
    assert checks["certificate"]["state"] == "pass"
    assert checks["leakage"]["state"] == "pass" and checks["stub_probe"]["state"] == "pass"
    assert checks["f2p_p2p"]["detail"].startswith("4 fail-to-pass")
    assert checks["reference_passes"]["detail"] == "6/6 tests pass x3"
    assert "env_hygiene" in checks  # unknown checks from details are passed through
    assert d["diffs"] and d["diffs"][0]["old"] and d["diffs"][0]["new"] and "@@" in d["diffs"][0]["diff"]
    assert d["files"]["workspace"][0]["language"] == "python"
    assert {a["solver"] for a in d["attempts"]} >= {"heuristic", "ollama:qwen2.5:7b"}
    assert d["contamination"]["nearest"]["source"] == "humaneval"
    assert d["family"]["children"][0]["id"] == "variant-cccccccccc"
    assert d["review"]["latest"] is None


def test_task_detail_variant_and_weak(client):
    v = client.get(f"/api/runs/{RUN_ID}/tasks/variant-aaaaaaaaaa").json()
    assert v["family"]["ancestors"][0]["id"] == BUG
    assert v["variation"]["tier"] == "surface"
    assert {s["id"] for s in v["family"]["siblings"]} == {"variant-bbbbbbbbbb"}
    r = client.get(f"/api/runs/{RUN_ID}/tasks/variant-bbbbbbbbbb").json()
    assert r["status"] == "rejected" and r["rejection"][0]["stage"] == "validate_variants"
    w = client.get(f"/api/runs/{RUN_ID}/tasks/{WEAK}").json()
    assert w["amplification"]["before"] == 0.4 and w["amplification"]["added_tests"] == 1
    mut = next(c for c in w["checks"] if c["key"] == "mutation")
    assert "amplified 40% -> 90%" in mut["detail"]


def test_task_404(client):
    assert client.get(f"/api/runs/{RUN_ID}/tasks/does-not-exist").status_code == 404


# ------------------------------------------------------------------ families / galaxy

def test_families_and_tree(client):
    fams = client.get(f"/api/runs/{RUN_ID}/families").json()
    sizes = {f["family_id"]: f["size"] for f in fams["families"]}
    assert sizes[BUG] == 3 and sizes[FEAT] == 2 and fams["with_variants"] == 2
    tree = client.get(f"/api/runs/{RUN_ID}/families/{BUG}").json()
    edges = {e["target"]: e for e in tree["edges"]}
    assert edges["variant-aaaaaaaaaa"]["distance"] == 0.31
    assert edges["variant-aaaaaaaaaa"]["distance_source"] == "variator"
    computed = edges["variant-bbbbbbbbbb"]
    assert computed["distance_source"].startswith("dashboard") and 0.0 <= computed["distance"] <= 1.0
    root = next(n for n in tree["nodes"] if n["is_root"])
    assert root["id"] == BUG and root["depth"] == 0
    assert client.get(f"/api/runs/{RUN_ID}/families/nope").status_code == 404


def test_galaxy(client):
    g = client.get(f"/api/runs/{RUN_ID}/galaxy").json()
    assert len(g["nodes"]) == 9
    fam_links = [l for l in g["links"] if l["type"] == "family"]
    assert len(fam_links) == 3
    assert 0.0 <= g["stats"]["lexical_diversity"] <= 1.0


# ------------------------------------------------------------------ models / contamination / evidence

def test_models_report_card_and_irt_fallback(client):
    m = client.get(f"/api/runs/{RUN_ID}/models").json()
    assert set(m["solvers"]) == {"null", "reference", "heuristic", "ollama:qwen2.5:7b"}
    card = {c["solver"]: c for c in m["report_card"]}
    assert card["reference"]["control"] is True and card["heuristic"]["control"] is False
    assert card["heuristic"]["by"]["kind"]["bug_fix"]["attempts"] >= 1
    assert m["irt"]["source"].startswith("dashboard fallback")
    items = {i["id"]: i["b"] for i in m["wright"]["items"]}
    assert items[WEAK] > items[BUG]  # solved by nobody vs solved by every real solver
    persons = {p["solver"] for p in m["wright"]["persons"]}
    assert persons == {"heuristic", "ollama:qwen2.5:7b"}
    rob = {r["solver"]: r for r in m["robustness"]["computed"]}
    assert rob["ollama:qwen2.5:7b"]["pairs"] >= 1 and rob["ollama:qwen2.5:7b"]["flips"] >= 1
    assert m["pass_at_k"]["ollama:qwen2.5:7b"]["1"] == 1.0


def test_models_prefers_sibling_irt(run_dir, client):
    (run_dir / "irt.json").write_text(json.dumps({"task_difficulty": {BUG: -1.0}, "solver_ability": {"heuristic": 0.5},
                                                  "converged": True}), encoding="utf-8")
    m = client.get(f"/api/runs/{RUN_ID}/models").json()
    assert m["irt"]["source"] == "forgebench.calibrate.irt"
    assert m["wright"]["items"][0]["b"] == -1.0


def test_contamination(client):
    c = client.get(f"/api/runs/{RUN_ID}/contamination").json()
    assert c["threshold"] == 0.8 and c["flagged"] == 1
    top = c["items"][0]
    assert top["id"] == "variant-cccccccccc" and top["nearest"]["source"] == "mbpp"
    assert c["dropped"] == ["variant-cccccccccc"]
    assert sum(b["count"] for b in c["histogram"]) == c["checked"] == 6


def test_evidence_and_integrity(run_dir, client):
    e = client.get(f"/api/runs/{RUN_ID}/evidence").json()
    assert e["evidence_md"].startswith("# Evidence")
    comp = e["different"]["computed"]
    assert 0.0 <= comp["lexical_diversity"] <= 1.0 and comp["variant_pairs"] == 3
    assert e["reliable"]["ac_traceability"] == {"tasks_with_requirements": 1, "fully_mapped": 1}
    assert e["reliable"]["certificates"] == 1
    assert e["repeatable"]["all_ok"] is True
    # tamper with tasks.jsonl -> integrity mismatch is detected (cache keyed by file signature)
    with open(run_dir / "tasks.jsonl", "a", encoding="utf-8") as fh:
        fh.write("\n")
    integ = client.get(f"/api/runs/{RUN_ID}/integrity").json()
    status = {f["name"]: f["status"] for f in integ["files"]}
    assert status["tasks.jsonl"] == "mismatch" and integ["all_ok"] is False and integ["tasks_match"] is False


# ------------------------------------------------------------------ review queue

def test_review_roundtrip(run_dir, client):
    url = f"/api/runs/{RUN_ID}/review"
    q = client.get(url).json()
    assert q["counts"]["pending"] == 5 and q["counts"]["total"] == 5
    weak = next(x for x in q["queue"] if x["id"] == WEAK)
    assert any("auto-hardened" in h for h in weak["hints"])
    r = client.post(url, json={"task_id": BUG, "decision": "approve", "note": "spec matches tests"})
    assert r.status_code == 200 and r.json()["counts"]["approved"] == 1
    client.post(url, json={"task_id": FEAT, "decision": "flag", "note": "check AC2 wording"})
    client.post(url, json={"task_id": FEAT, "decision": "reject"})
    client.post(url, json={"task_id": WEAK, "decision": "approve"})
    client.post(url, json={"task_id": WEAK, "decision": "clear"})
    q = client.get(url).json()
    assert q["counts"] == {"approved": 1, "rejected": 1, "flagged": 0, "decided": 2, "pending": 3, "total": 5,
                           "log_entries": 5}
    lines = (run_dir / "review.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 5 and json.loads(lines[0])["decision"] == "approve"
    assert json.loads(lines[0])["schema"] == "forgebench.review/v1"
    detail = client.get(f"/api/runs/{RUN_ID}/tasks/{FEAT}").json()
    assert detail["review"]["latest"]["decision"] == "reject" and len(detail["review"]["history"]) == 2
    rows = client.get(f"/api/runs/{RUN_ID}/tasks", params={"review": "approve"}).json()
    assert [x["id"] for x in rows["items"]] == [BUG]
    assert client.post(url, json={"task_id": BUG, "decision": "maybe"}).status_code == 422
    assert client.post(url, json={"task_id": "ghost", "decision": "approve"}).status_code == 404
    assert client.post(url, json={"task_id": BUG, "decision": "approve", "note": "x" * 5000}).status_code == 422
    exp = client.get(f"{url}/approved.jsonl")
    assert exp.status_code == 200 and exp.headers["x-approved-total"] == "1"
    # no swebench_format.jsonl in this fixture run -> nothing exported, but counted as missing
    assert exp.headers["x-approved-missing"] == "1"


def test_review_survives_partial_last_line(run_dir, client):
    (run_dir / "review.jsonl").write_text('{"task_id": "x", "decision": "appr', encoding="utf-8")
    r = client.post(f"/api/runs/{RUN_ID}/review", json={"task_id": BUG, "decision": "flag"})
    assert r.status_code == 200
    assert client.get(f"/api/runs/{RUN_ID}/review").json()["counts"]["flagged"] == 1


# ------------------------------------------------------------------ robustness of loading

def test_partial_run_without_summary_or_manifest(tmp_path):
    d = tmp_path / "runs" / "partial"
    bug = _load("bugfix_valid")
    _jsonl(d / "tasks.jsonl", [bug])
    (d / "validation.jsonl").write_text(json.dumps(_report(bug["task_id"])) + "\n{broken json\n", encoding="utf-8")
    c = TestClient(create_app(str(tmp_path / "runs")))
    info = c.get("/api/runs/partial").json()
    assert info["summary_source"].startswith("computed by dashboard")
    assert any("malformed" in w for w in info["warnings"])
    ov = c.get("/api/runs/partial/overview").json()
    assert ov["kpis"]["tasks_minted"] == 1
    for ep in ("pipeline", "families", "galaxy", "models", "contamination", "evidence", "integrity", "review", "log"):
        assert c.get(f"/api/runs/partial/{ep}").status_code == 200, ep
    assert c.get(f"/api/runs/partial/tasks/{bug['task_id']}").status_code == 200


def test_crashed_run_with_only_stages(tmp_path):
    d = tmp_path / "runs" / "crashed"
    _jsonl(d / "stages" / "generated.jsonl", [_load("bugfix_valid"), _load("feature_valid")])
    c = TestClient(create_app(str(tmp_path / "runs")))
    rows = c.get("/api/runs/crashed/tasks", params={"limit": 0}).json()
    assert rows["total"] == 2 and {r["status"] for r in rows["items"]} == {"pending"}
    assert c.get("/api/runs/crashed/overview").status_code == 200
    assert c.get("/api/runs/crashed/models").json()["irt"]["available"] is False


def test_empty_root_and_single_run_mode(tmp_path, run_dir):
    empty = TestClient(create_app(str(tmp_path / "missing")))
    assert empty.get("/api/runs").json() == {"runs": [], "latest": None}
    assert empty.get("/api/runs/latest/overview").status_code == 404
    single = TestClient(create_app(str(run_dir)))
    assert [r["id"] for r in single.get("/api/runs").json()["runs"]] == [RUN_ID]
    assert single.get(f"/api/runs/{RUN_ID}/overview").status_code == 200


def test_log_and_files(client):
    lg = client.get(f"/api/runs/{RUN_ID}/log", params={"tail": 50}).json()
    levels = [x["level"] for x in lg["lines"]]
    assert levels == ["INFO", "WARNING", "ERROR"] and "Traceback line" in lg["lines"][-1]["msg"]
    f = client.get(f"/api/runs/{RUN_ID}/files/EVIDENCE.md")
    assert f.status_code == 200 and f.text.startswith("# Evidence")
    assert client.get(f"/api/runs/{RUN_ID}/files/stages/generated.jsonl").status_code == 200
    for bad in ("../../x.json", "stages/../../secret.json", ".hidden.json", "other/x.json"):
        assert client.get(f"/api/runs/{RUN_ID}/files/{bad}").status_code == 404, bad


# ------------------------------------------------------------------ SPA serving

def test_spa_fallback_without_and_with_bundle(tmp_path, run_dir):
    app = create_app(str(run_dir.parent))
    app.state.dist = tmp_path / "no-dist"
    c = TestClient(app)
    r = c.get("/explorer")
    assert r.status_code == 200 and "npm run build" in r.text
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><div id=root></div>", encoding="utf-8")
    (dist / "assets" / "app-123.js").write_text("console.log(1)", encoding="utf-8")
    app.state.dist = dist
    assert "id=root" in c.get("/task/abc").text
    a = c.get("/assets/app-123.js")
    assert a.status_code == 200 and "immutable" in a.headers["cache-control"]
    assert c.get("/api/unknown").status_code == 404
    assert "id=root" in c.get("/../dashboard/app.py").text  # traversal falls back to the SPA shell


# ------------------------------------------------------------------ certificate re-check (verify button)

def _fake_cert_module(monkeypatch, fn):
    import sys
    import types

    mod = types.ModuleType("forgebench.validate.certificate")
    mod.verify = fn
    monkeypatch.setitem(sys.modules, "forgebench.validate.certificate", mod)
    import forgebench.validate as pkg
    monkeypatch.setattr(pkg, "certificate", mod, raising=False)


def test_verify_unavailable_is_reported_not_crashing(monkeypatch, client):
    import sys

    monkeypatch.setitem(sys.modules, "forgebench.validate.certificate", None)  # import -> ImportError
    import forgebench.validate as _validate_pkg
    monkeypatch.delattr(_validate_pkg, "certificate", raising=False)  # already-imported submodule attr
    st = client.get("/api/verify/status").json()
    assert st["available"] is False and "unavailable" in st["reason"]
    r = client.post(f"/api/runs/{RUN_ID}/verify", json={})
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is False and body["results"] == []
    assert body["integrity"]["all_ok"] is True


def test_verify_calls_certificate_verify(monkeypatch, client):
    seen = []

    def fake_verify(task, report, runner):
        seen.append((task.task_id, getattr(report, "task_id", None), type(runner).__name__))
        if task.task_id == WEAK:
            return False, ["tests hash mismatch"]
        return True, []

    _fake_cert_module(monkeypatch, fake_verify)
    assert client.get("/api/verify/status").json()["available"] is True
    body = client.post(f"/api/runs/{RUN_ID}/verify", json={"task_ids": [BUG, WEAK]}).json()
    assert body["available"] is True and body["verified"] == 2 and body["passed"] == 1
    res = {r["task_id"]: r for r in body["results"]}
    assert res[BUG]["ok"] is True and res[WEAK]["problems"] == ["tests hash mismatch"]
    assert seen[0] == (BUG, BUG, "SubprocessRunner")
    # default sample: deterministic, bounded
    body = client.post(f"/api/runs/{RUN_ID}/verify", json={"limit": 2}).json()
    assert 1 <= body["verified"] <= 2


def test_verify_errors_are_contained(monkeypatch, client):
    def boom(task, report, runner):
        raise RuntimeError("sandbox down")

    _fake_cert_module(monkeypatch, boom)
    body = client.post(f"/api/runs/{RUN_ID}/verify", json={"task_ids": [BUG]}).json()
    assert body["results"][0]["ok"] is False
    assert "sandbox down" in body["results"][0]["problems"][0]
    assert client.post(f"/api/runs/{RUN_ID}/verify", json={"task_ids": ["nope"]}).status_code == 404
    assert client.post("/api/runs/missing-run/verify", json={}).status_code == 404
