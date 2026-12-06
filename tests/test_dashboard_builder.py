"""Tests for the dataset builder (dashboard/builder.py): filtered preview and export integrity."""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path
from typing import Any, Dict, List

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from dashboard.app import create_app  # noqa: E402

ROOT = Path(__file__).resolve().parents[1] / "submission" / "sample_run"
pytestmark = pytest.mark.skipif(not (ROOT / "full" / "tasks.jsonl").is_file(), reason="sample run not present")


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(str(ROOT)))


def _raw(run: str = "full") -> List[Dict[str, Any]]:
    return [json.loads(x) for x in (ROOT / run / "tasks.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def test_preview_counts_match_raw_tasks(client: TestClient) -> None:
    raw = _raw()
    j = client.get("/api/runs/full/builder/preview").json()
    assert j["total"] == j["all"] == len(raw)
    j = client.get("/api/runs/full/builder/preview?language=javascript&kind=bug_fix").json()
    want = [t for t in raw if t["language"] == "javascript" and t["kind"] == "bug_fix"]
    assert j["total"] == len(want)
    assert sum(sum(d.values()) for d in j["composition"]["kind_language"].values()) == len(want)
    assert j["facets"]["language"]["javascript"] == len(want)  # facet ignores its own filter
    assert j["facets"]["language"]["python"] == sum(1 for t in raw if t["language"] == "python" and t["kind"] == "bug_fix")
    q = j["quality"]
    assert q["tasks"] == len(want) and q["certificates"] == len(want)
    assert 0.0 <= q["mutation"]["min"] <= q["mutation"]["mean"] <= 1.0
    assert j["source"]["tasks_sha256"] == _sha((ROOT / "full" / "tasks.jsonl").read_bytes())


def test_preview_whole_run_quality_matches_summary(client: TestClient) -> None:
    s = json.loads((ROOT / "full" / "summary.json").read_text(encoding="utf-8"))
    q = client.get("/api/runs/full/builder/preview").json()["quality"]
    assert q["tests"]["fail_to_pass"] == s["tests"]["fail_to_pass"]
    assert q["tests"]["pass_to_pass"] == s["tests"]["pass_to_pass"]
    assert q["acceptance"]["total"] == s["requirements"]["acceptance_criteria"]
    assert q["families"] == s["families"]["families"]


def test_mutation_tier_and_outcome_filters(client: TestClient) -> None:
    j = client.get("/api/runs/full/builder/preview?min_mutation=0.9&tier=base").json()
    assert j["total"] > 0 and all(i["mutation_score"] >= 0.9 and i["tier"] is None for i in j["items"])
    cal = [json.loads(x) for x in (ROOT / "llm" / "calibration.jsonl").read_text(encoding="utf-8").splitlines() if x]
    failed = {c["task_id"] for c in cal for a in c["attempts"] if "qwen" in a["solver"] and not a["passed"]}
    j = client.get("/api/runs/llm/builder/preview?outcome=unsolved&solver=ollama:qwen2.5:7b").json()
    assert {i["id"] for i in j["items"]} == failed
    assert client.get("/api/runs/full/builder/preview?outcome=maybe").status_code == 422
    assert client.get("/api/runs/full/builder/preview?min_mutation=2").status_code == 422


def test_export_tasks_lines_are_byte_identical(client: TestClient) -> None:
    src = set((ROOT / "full" / "tasks.jsonl").read_bytes().splitlines(keepends=True))
    r = client.get("/api/runs/full/builder/export/tasks?language=javascript")
    assert r.status_code == 200
    lines = r.content.splitlines(keepends=True)
    assert len(lines) == int(r.headers["x-subset-count"]) == sum(1 for t in _raw() if t["language"] == "javascript")
    assert all(ln in src for ln in lines)
    assert r.headers["x-subset-sha256"] == _sha(r.content)
    assert "attachment" in r.headers["content-disposition"]


def test_export_swebench_matches_run_lists(client: TestClient) -> None:
    published = {}
    for x in (ROOT / "full" / "swebench_format.jsonl").read_text(encoding="utf-8").splitlines():
        if x.strip():
            rec = json.loads(x)
            published[rec["instance_id"]] = rec
    r = client.get("/api/runs/full/builder/export/swebench?kind=feature&language=javascript")
    rows = [json.loads(x) for x in r.text.splitlines() if x]
    assert rows and all(rec["kind"] == "feature" and rec["language"] == "javascript" for rec in rows)
    for rec in rows:
        pub = published[rec["instance_id"]]
        for key in ("FAIL_TO_PASS", "PASS_TO_PASS", "patch", "test_patch"):
            assert rec[key] == pub[key]


def test_export_hf_zip_manifest_integrity_and_determinism(client: TestClient) -> None:
    url = "/api/runs/full/builder/export/hf?generator=repo_feature,git_miner"
    a, b = client.get(url), client.get(url)
    assert a.status_code == 200 and a.content == b.content  # deterministic bytes
    z = zipfile.ZipFile(io.BytesIO(a.content))
    root = z.namelist()[0].split("/")[0]
    man = json.loads(z.read(f"{root}/MANIFEST.json"))
    assert man["source_run"]["tasks_sha256"] == _sha((ROOT / "full" / "tasks.jsonl").read_bytes())
    assert man["source_run"]["determinism"]["tasks_sha256"] == man["source_run"]["tasks_sha256"]
    assert man["count"] == len(man["task_ids"]) == sum(1 for t in _raw() if t["source"]["generator"] in ("repo_feature", "git_miner"))
    for name, info in man["files"].items():
        data = z.read(f"{root}/{name}")
        assert _sha(data) == info["sha256"] and len(data) == info["bytes"]
        if name.endswith(".jsonl"):
            assert info["rows"] == man["count"]
    src = set((ROOT / "full" / "tasks.jsonl").read_bytes().splitlines(keepends=True))
    assert all(ln in src for ln in z.read(f"{root}/raw/tasks.jsonl").splitlines(keepends=True))
    readme = z.read(f"{root}/README.md").decode("utf-8")
    assert readme.startswith("---") and man["source_run"]["tasks_sha256"] in readme


def test_export_errors(client: TestClient) -> None:
    assert client.get("/api/runs/full/builder/export/csv").status_code == 404
    assert client.get("/api/runs/full/builder/export/tasks?language=cobol").status_code == 422
    assert client.get("/api/runs/nope/builder/preview").status_code == 404
