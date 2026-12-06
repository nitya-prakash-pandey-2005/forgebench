"""Tests for the live factory endpoints (``dashboard/live.py``): forge, proof replay, task studio.

Everything runs for real (subprocess sandbox, real generators and validator) on tiny
settings: a one-task forge, one-task studio mints, a one-task run for the replay and a
throwaway "bring your own codebase" repo built in ``tmp_path``. The Server-Sent Events
streams end with an ``end`` event, so ``TestClient.get`` returns the whole stream.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from dashboard.app import create_app  # noqa: E402
from dashboard.live import validate_repo_path  # noqa: E402
from dashboard.store import RunStore  # noqa: E402

RUN_ID = "replay-run"
DOMAIN = "python:pagination"


def sse_events(text: str) -> List[Dict[str, Any]]:
    out = []
    for block in text.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                out.append(json.loads(line[5:]))
    return out


def stream(client: TestClient, job_id: str, since: int = -1) -> List[Dict[str, Any]]:
    r = client.get(f"/api/live/jobs/{job_id}/events", params={"since": since})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    evs = sse_events(r.text)
    assert evs and evs[-1]["type"] == "end", evs[-3:]
    return evs


# ------------------------------------------------------------------ fixtures

@pytest.fixture(scope="module")
def proven_run(tmp_path_factory) -> Path:
    """A one-task run folder (tasks.jsonl + validation.jsonl with a real certificate)."""
    from forgebench import io as fio
    from forgebench.config import PipelineConfig
    from forgebench.generators.synthetic import SyntheticBugGenerator
    from forgebench.pipeline import Pipeline

    root = tmp_path_factory.mktemp("runs")
    run = root / RUN_ID
    run.mkdir()
    gen = SyntheticBugGenerator(languages=["python"])
    gen.modules = [m for m in gen.modules if m.name == "pagination"]
    task = gen.generate(1, seed=7)[0]
    pipe = Pipeline(PipelineConfig.load(profile="demo", overrides={"allow_fallbacks": False, "workers": 2}))
    pipe._apply_overrides(task)
    report = pipe._validate_one(task)
    assert report.valid, report.reasons
    pipe._record_validation(task, report)
    fio.save_tasks(run / "tasks.jsonl", [task])
    fio.save_reports(run / "validation.jsonl", [report])
    return run


@pytest.fixture()
def client(proven_run: Path, tmp_path: Path) -> TestClient:
    return TestClient(create_app(str(proven_run.parent), live_root=str(tmp_path / "live-root")))


@pytest.fixture()
def tiny_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "tinyrepo"
    (repo / "mathkit").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "mathkit" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "mathkit" / "ops.py").write_text(
        "def clamp(x, lo, hi):\n    \"\"\"Clamp x into [lo, hi].\"\"\"\n    if x < lo:\n        return lo\n"
        "    if x > hi:\n        return hi\n    return x\n\n\n"
        "def total(xs):\n    \"\"\"Sum of a list of numbers.\"\"\"\n    acc = 0\n    for x in xs:\n"
        "        acc = acc + x\n    return acc\n", encoding="utf-8")
    (repo / "tests" / "test_ops.py").write_text(
        "from mathkit.ops import clamp, total\n\n\n"
        "def test_clamp_inside():\n    assert clamp(5, 0, 10) == 5\n\n\n"
        "def test_clamp_low():\n    assert clamp(-3, 0, 10) == 0\n\n\n"
        "def test_clamp_high():\n    assert clamp(42, 0, 10) == 10\n\n\n"
        "def test_total():\n    assert total([1, 2, 3]) == 6\n    assert total([]) == 0\n", encoding="utf-8")
    return repo


# ------------------------------------------------------------------ basics

def test_status_and_options(client: TestClient):
    st = client.get("/api/live/status").json()
    assert st["forge"] == {"enabled": True, "busy": False, "job": None}
    opts = client.get("/api/live/options").json()
    studio = opts["studio"]
    assert {g["id"] for g in studio["generators"]} == {"synthetic", "spec", "repo_feature", "repo_bug"}
    assert any(d["id"] == DOMAIN for d in studio["domains"]["synthetic"])
    assert "discount_codes" in {d["id"] for d in studio["domains"]["repo_feature"]}
    assert {"rename", "bug_swap"} <= {v["id"] for v in studio["variators"]}
    assert opts["forge"]["max_tasks"] == 12 and opts["forge"]["enabled"] is True


def test_localhost_only(proven_run: Path):
    remote = TestClient(create_app(str(proven_run.parent)), client=("10.1.2.3", 5555))
    assert remote.get("/api/live/status").status_code == 403
    assert remote.post("/api/live/forge", json={}).status_code == 403
    assert remote.get("/api/runs").status_code == 200  # the read-only API is unaffected


def test_unknown_job_and_bad_bodies(client: TestClient):
    assert client.get("/api/live/jobs/nope").status_code == 404
    assert client.get("/api/live/jobs/nope/events").status_code == 404
    assert client.post("/api/live/forge", json={"n_tasks": 99}).status_code == 422
    assert client.post("/api/live/forge", json={"generators": ["rm -rf /"]}).status_code == 422
    assert client.post("/api/live/studio", json={"generator": "synthetic", "domain": "python:nope"}).status_code == 422
    assert client.post("/api/live/studio", json={"generator": "synthetic", "variators": ["evil"]}).status_code == 422
    assert client.post("/api/live/replay", json={"run_id": RUN_ID, "task_id": "missing"}).status_code == 404
    assert client.post("/api/live/replay", json={"run_id": "missing", "task_id": "x"}).status_code == 404


def test_forge_disabled_without_live_root(proven_run: Path):
    c = TestClient(create_app(str(proven_run.parent)))
    assert c.post("/api/live/forge", json={}).status_code == 503


# ------------------------------------------------------------------ proof replay

def test_proof_replay_streams_hashes_tests_and_verdict(client: TestClient, proven_run: Path):
    task_id = json.loads((proven_run / "tasks.jsonl").read_text(encoding="utf-8").splitlines()[0])["task_id"]
    r = client.post("/api/live/replay", json={"run_id": RUN_ID, "task_id": task_id})
    assert r.status_code == 202
    job = r.json()["job"]
    evs = stream(client, job["id"])
    types = [e["type"] for e in evs]
    assert types[0] == "start" and types[-2:] == ["verdict", "end"]
    start = evs[0]
    assert start["has_certificate"] and start["fail_to_pass"]
    hashes = [e for e in evs if e["type"] == "hash"]
    assert {h["key"] for h in hashes} == {"certificate_sha256", "workspace_sha256", "reference_sha256", "tests_sha256"}
    assert all(h["ok"] for h in hashes)
    tests = [e for e in evs if e["type"] == "test"]
    before = {e["test_id"]: e for e in tests if e["phase"] == "original"}
    after = {e["test_id"]: e for e in tests if e["phase"] == "reference"}
    for tid in start["fail_to_pass"]:
        assert before[tid]["expected"] == "fail" and before[tid]["outcome"] != "passed" and before[tid]["ok"]
        assert after[tid]["outcome"] == "passed" and after[tid]["ok"]
    for tid in start["pass_to_pass"]:
        assert after[tid]["outcome"] == "passed"
    verdict = evs[-2]
    assert verdict["ok"] is True and verdict["problems"] == []
    assert verdict["f2p_failed_before"] == verdict["f2p_passed_after"] == len(start["fail_to_pass"])
    assert evs[-1]["state"] == "completed"
    # ids are consecutive; resuming from an id replays only the rest
    assert [e["id"] for e in evs] == list(range(len(evs)))
    tail = stream(client, job["id"], since=len(evs) - 3)
    assert [e["id"] for e in tail] == [len(evs) - 2, len(evs) - 1]


def test_proof_replay_detects_tampered_tests(tmp_path: Path, proven_run: Path):
    run = tmp_path / "runs" / "tampered"
    run.mkdir(parents=True)
    rec = json.loads((proven_run / "tasks.jsonl").read_text(encoding="utf-8").splitlines()[0])
    rec["tests"]["files"][0]["content"] += "\n# edited after certification\n"
    (run / "tasks.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
    (run / "validation.jsonl").write_text((proven_run / "validation.jsonl").read_text(encoding="utf-8"),
                                          encoding="utf-8")
    c = TestClient(create_app(str(run.parent)))
    job = c.post("/api/live/replay", json={"run_id": "tampered", "task_id": rec["task_id"]}).json()["job"]
    evs = stream(c, job["id"])
    bad = [e for e in evs if e["type"] == "hash" and not e["ok"]]
    assert [b["key"] for b in bad] == ["tests_sha256"]
    verdict = [e for e in evs if e["type"] == "verdict"][0]
    assert verdict["ok"] is False
    assert any("hidden tests changed" in p for p in verdict["problems"])


# ------------------------------------------------------------------ task studio

def _mint(client: TestClient, **body: Any) -> List[Dict[str, Any]]:
    r = client.post("/api/live/studio", json=body)
    assert r.status_code == 202, r.text
    return stream(client, r.json()["job"]["id"])


def test_studio_mints_one_proven_task_deterministically(client: TestClient):
    evs = _mint(client, generator="synthetic", domain=DOMAIN, seed=11, variants=1, variators=["rename"])
    end = evs[-1]
    assert end["state"] == "completed" and end["valid"] is True
    card = next(e for e in evs if e["type"] == "task")["task"]
    assert card["kind"] == "bug_fix" and card["prompt"] and card["diffs"]
    assert card["task_id"] == end["task_id"]
    proof = next(e for e in evs if e["type"] == "proof")
    assert proof["valid"] and proof["fail_to_pass"] and proof["certificate"]["certificate_sha256"]
    assert proof["mutation_score"] is not None
    variants = [e for e in evs if e["type"] == "variant"]
    assert len(variants) == 1 and variants[0]["task"]["variation"]["variator"] == "rename"
    assert [e for e in evs if e["type"] == "variant_proof"]
    # same seed -> same task
    again = _mint(client, generator="synthetic", domain=DOMAIN, seed=11)
    assert again[-1]["task_id"] == end["task_id"]
    # one studio job at a time is enforced through the same lock (sequential calls work)
    assert client.get("/api/live/status").json()["studio"]["busy"] is False


def test_studio_bring_your_own_codebase(client: TestClient, tiny_repo: Path):
    evs = _mint(client, generator="repo_bug", repo_path=str(tiny_repo), seed=3)
    assert evs[-1]["state"] == "completed", evs[-1]
    card = next(e for e in evs if e["type"] == "task")["task"]
    assert card["kind"] == "bug_fix" and "tinyrepo" in card["title"]
    paths = {w["path"] for w in card["workspace"]}
    assert "mathkit/ops.py" in paths
    proof = next(e for e in evs if e["type"] == "proof")
    assert proof["valid"] is True and proof["fail_to_pass"]


def test_studio_repo_path_validation(client: TestClient, tiny_repo: Path, tmp_path: Path):
    def err(path: str, generator: str = "repo_bug") -> str:
        r = client.post("/api/live/studio", json={"generator": generator, "repo_path": path})
        assert r.status_code == 422, r.text
        return r.json()["detail"]

    assert "local folders" in err("https://github.com/x/y.git")
    assert "local folders" in err("git@github.com:x/y.git")
    assert "network shares" in err("\\\\server\\share\\proj")
    assert "absolute path" in err("relative/proj")
    assert "not found" in err(str(tmp_path / "missing"))
    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "main.py").write_text("x = 1\n", encoding="utf-8")
    assert "no pytest tests" in err(str(empty))
    assert "features/" in err(str(tiny_repo), generator="repo_feature")
    assert "repo_bug or repo_feature" in err(str(tiny_repo), generator="synthetic")
    assert validate_repo_path(str(tiny_repo)) == tiny_repo.resolve()


# ------------------------------------------------------------------ live forge

def test_forge_runs_end_to_end_and_appears_in_run_list(client: TestClient, tmp_path: Path):
    r = client.post("/api/live/forge", json={"n_tasks": 1, "generators": ["synthetic"], "variants": 0, "seed": 5})
    assert r.status_code == 202
    job = r.json()["job"]
    run_id = job["meta"]["run_id"]
    assert run_id.startswith("live-")
    # one forge at a time
    busy = client.post("/api/live/forge", json={"n_tasks": 1, "generators": ["synthetic"]})
    assert busy.status_code == 409
    # the half-written run is hidden from the run switcher
    assert run_id not in [x["id"] for x in client.get("/api/runs").json()["runs"]]
    evs = stream(client, job["id"])
    types = [e["type"] for e in evs]
    end = evs[-1]
    assert end["state"] == "completed", end
    assert {"job", "run_start", "stage_start", "stage_end", "task", "run_end", "log"} <= set(types)
    stages = [e["stage"] for e in evs if e["type"] == "stage_start"]
    assert stages[:2] == ["generate", "validate"] and stages[-1] == "export"
    proved = [e for e in evs if e["type"] == "task" and e["stage"] == "validate"]
    assert len(proved) == 1 and "valid" in proved[0] and proved[0]["task_id"]
    assert end["run_id"] == run_id and len(end["tasks_sha256"]) == 64
    assert end["identical_to"] == []  # no other run in this tmp store has the same tasks.jsonl
    run_end = next(e for e in evs if e["type"] == "run_end")
    assert run_end["tasks_sha256"] == end["tasks_sha256"]
    runs = client.get("/api/runs").json()
    ids = [x["id"] for x in runs["runs"]]
    assert run_id in ids and runs["latest"] == RUN_ID  # listed after the main runs; "latest" unchanged
    assert client.get(f"/api/runs/{run_id}/overview").status_code == 200
    assert (tmp_path / "live-root" / run_id / "live_progress.jsonl").is_file()


def test_forge_cancel_removes_partial_run(client: TestClient, tmp_path: Path):
    job = client.post("/api/live/forge", json={"n_tasks": 4, "generators": ["synthetic"]}).json()["job"]
    deadline = time.time() + 60
    while time.time() < deadline and client.get(f"/api/live/jobs/{job['id']}").json()["events"] < 1:
        time.sleep(0.1)
    res = client.post(f"/api/live/jobs/{job['id']}/cancel").json()
    assert res["ok"] is True
    evs = stream(client, job["id"])
    assert evs[-1]["state"] == "cancelled"
    assert not (tmp_path / "live-root" / job["meta"]["run_id"]).exists()
    assert client.post(f"/api/live/jobs/{job['id']}/cancel").json()["ok"] is False


def test_store_extra_root_is_opt_in(tmp_path: Path, proven_run: Path):
    live = tmp_path / "live"
    (live / "live-1" / "stages").mkdir(parents=True)
    (live / "other" / "stages").mkdir(parents=True)
    store = RunStore(proven_run.parent)
    assert store.list_ids() == [RUN_ID]
    store.add_root(live, prefix="live-")
    assert store.list_ids() == [RUN_ID, "live-1"]
    store.hidden.add("live-1")
    assert store.list_ids() == [RUN_ID]
