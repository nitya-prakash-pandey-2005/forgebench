"""Tests for the FORGE copilot (dashboard/copilot.py): intents, grounding, track answers, tour, model phrasing.

Runs against the committed sample runs in ``submission/sample_run`` (read-only). Grounding rule under test: every
number in an answer's text is a registered fact, and the key facts equal values recomputed here from the raw files.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from dashboard import copilot as C  # noqa: E402
from dashboard.app import create_app  # noqa: E402
from dashboard.store import RunStore  # noqa: E402

ROOT = Path(__file__).resolve().parents[1] / "submission" / "sample_run"
pytestmark = pytest.mark.skipif(not (ROOT / "full" / "tasks.jsonl").is_file(), reason="sample run not present")

QUESTIONS = [
    "Show the hardest JavaScript bug fixes",
    "why was task synthetic-da61049aa0 rejected?",
    "Why was the leakage task rejected?",
    "Which tasks did qwen fail?",
    "Which tasks did qwen solve?",
    "Compare surface vs semantic variants",
    "compare python vs javascript",
    "Explain the proof gate",
    "what is a mutation score?",
    "How does ForgeBench meet the track requirements?",
    "Is it different?",
    "Is it reliable?",
    "Is the dataset reproducible?",
    "Are the tasks built from an existing codebase?",
    "How many Python feature tasks are there?",
    "Summarize this run",
    "Show the flagship task",
    "Which solvers were used?",
    "contamination",
    "weakest tests",
    "discount",
    "help",
    "",
]


def _jsonl(p: Path) -> List[Dict[str, Any]]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


@pytest.fixture(scope="module")
def store() -> RunStore:
    return RunStore(ROOT)


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(str(ROOT)))


# ------------------------------------------------------------------ intent parser
@pytest.mark.parametrize("question,intent", [
    ("Show the hardest JavaScript bug fixes", "hardest"),
    ("show me the easiest tasks", "easiest"),
    ("why was task synthetic-da61049aa0 rejected?", "why_rejected"),
    ("which tasks were rejected", "rejections"),
    ("Which tasks did qwen fail?", "solver_failures"),
    ("what did the model solve", "solver_solved"),
    ("compare surface vs semantic variants", "compare"),
    ("explain the proof gate", "explain"),
    ("How does ForgeBench meet the track requirements?", "track"),
    ("is it reliable?", "track"),
    ("Is the dataset reproducible?", "track"),
    ("how many python feature tasks", "list"),
    ("summarize this run", "overview"),
    ("which solvers were used", "solvers"),
    ("hello", "help"),
    ("", "help"),
])
def test_parse_intents(store: RunStore, question: str, intent: str) -> None:
    assert C.parse(question, store.get("full")).intent == intent


def test_parse_entities(store: RunStore) -> None:
    q = C.parse("Show the hardest JavaScript bug fixes from the spec generator", store.get("full"))
    assert (q.language, q.kind, q.generator) == ("javascript", "bug_fix", "spec")
    q = C.parse("compare surface vs semantic variants", store.get("full"))
    assert q.compare_dim == "tier" and q.compare_values == ["surface", "semantic"]
    q = C.parse("tell me about variant-0d2de05a27", store.get("full"))
    assert q.task_ids == ["variant-0d2de05a27"] and q.intent == "task"


def test_track_keys_individual(store: RunStore) -> None:
    run = store.get("full")
    assert C.parse("Is it different?", run).track == ["different"]
    assert C.parse("is it repeatable", run).track == ["repeatable"]
    assert C.parse("are the tasks from an existing codebase?", run).track == ["codebase"]
    assert C.parse("How does ForgeBench meet the track requirements?", run).track == list(C.TRACK_ORDER)


# ------------------------------------------------------------------ grounding
@pytest.mark.parametrize("run_id", ["full", "llm", "demo"])
def test_every_number_in_every_answer_is_grounded(store: RunStore, run_id: str) -> None:
    run = store.get(run_id)
    for question in QUESTIONS:
        ans = C.ask(run, question, store)
        assert ans["text"], question
        assert C.ungrounded_numbers(ans) == [], (question, C.ungrounded_numbers(ans), ans["text"])
        answered = store.get(ans["run_id"])
        cited = re.findall(r"\[\[task:([^\]]+)\]\]", ans["text"])
        assert set(cited) <= {c["id"] for c in ans["citations"]}, question
        for c in ans["citations"]:
            assert c["id"] in answered.tasks, (question, c["id"])
            assert c["href"].startswith(f"/task/{c['id']}?run=")
        for a in ans["actions"]:
            assert a["href"].startswith("/") and "run=" in a["href"]


def test_hardest_javascript_bug_fixes_counts_match_raw_files(store: RunStore) -> None:
    ans = C.ask(store.get("full"), "Show the hardest JavaScript bug fixes", store)
    raw = _jsonl(ROOT / "full" / "tasks.jsonl")
    want = sum(1 for t in raw if t["language"] == "javascript" and t["kind"] == "bug_fix")
    fact = next(f for f in ans["facts"] if f["label"] == "matching tasks")
    assert fact["value"] == want
    ids = {t["task_id"] for t in raw if t["language"] == "javascript" and t["kind"] == "bug_fix"}
    assert ans["citations"] and all(c["id"] in ids for c in ans["citations"])
    assert any("language=javascript" in a["href"] and "kind=bug_fix" in a["href"] for a in ans["actions"])


def test_why_rejected_quotes_the_recorded_reason(store: RunStore) -> None:
    rej = _jsonl(ROOT / "full" / "stages" / "rejected.jsonl")
    tid = rej[0]["task_id"]
    ans = C.ask(store.get("full"), f"why was {tid} rejected?", store)
    assert ans["intent"] == "why_rejected"
    assert rej[0]["reasons"][0] in ans["text"]
    ans = C.ask(store.get("full"), "Why was the leakage task rejected?", store)
    assert ans["intent"] == "why_rejected" and "leakage" in ans["text"]


def test_rejection_count_matches_rejected_jsonl(store: RunStore) -> None:
    ans = C.ask(store.get("full"), "which tasks were rejected?", store)
    want = len({r["task_id"] for r in _jsonl(ROOT / "full" / "stages" / "rejected.jsonl")})
    assert next(f for f in ans["facts"] if f["label"] == "rejected tasks")["value"] == want


def test_qwen_failures_switch_to_the_run_that_has_qwen(store: RunStore) -> None:
    ans = C.ask(store.get("full"), "Which tasks did qwen fail?", store)
    assert ans["run_id"] == "llm"
    cal = _jsonl(ROOT / "llm" / "calibration.jsonl")
    failed = {c["task_id"] for c in cal for a in c["attempts"] if "qwen" in a["solver"] and not a["passed"]}
    assert {c["id"] for c in ans["citations"]} == failed
    assert next(f for f in ans["facts"] if f["label"] == "failed tasks")["value"] == len(failed)


def test_track_answer_numbers_match_summary(store: RunStore) -> None:
    run = store.get("full")
    summary = json.loads((ROOT / "full" / "summary.json").read_text(encoding="utf-8"))
    ans = C.ask(run, "How does ForgeBench meet the track requirements?", store)
    vals = {f["label"]: f["value"] for f in ans["facts"]}
    assert vals["ACs"] == summary["requirements"]["acceptance_criteria"]
    assert vals["ACs mapped"] == summary["requirements"]["criteria_with_tests"]
    assert vals["F2P tests"] == summary["tests"]["fail_to_pass"]
    assert vals["P2P tests"] == summary["tests"]["pass_to_pass"]
    assert vals["mutants killed"] == summary["mutation"]["mutants_killed"]
    assert vals["null passed"] == summary["controls"]["null"]["passed"]
    assert vals["reference passed"] == summary["controls"]["reference"]["passed"]
    for key in C.TRACK_ORDER:
        assert f"**{C.TRACK_LABELS[key]}**" in ans["text"]
    rep = C.ask(run, "Is it repeatable?", store)
    sha = hashlib.sha256((ROOT / "full" / "tasks.jsonl").read_bytes()).hexdigest()
    assert sha[:12] in rep["text"]


# ------------------------------------------------------------------ optional local model
def test_phrase_accepts_grounded_and_rejects_invented_numbers(store: RunStore, monkeypatch) -> None:
    ans = C.ask(store.get("full"), "Is it reliable?", store)
    monkeypatch.setattr(C, "ollama_status", lambda force=False: {"available": True, "model": "fake"})
    ok = C.phrase(ans, generate=lambda model, prompt: "The proof gate passed 243 of 250 candidates.")
    assert ok["text"] and ok["model"] == "fake"
    bad = C.phrase(ans, generate=lambda model, prompt: "The proof gate passed 999 of 250 candidates.")
    assert bad["text"] is None and "999" in bad["rejected_numbers"]
    bad_id = C.phrase(ans, generate=lambda model, prompt: "See synthetic-0000000000 for details.")
    assert bad_id["text"] is None

    def boom(model, prompt):
        raise TimeoutError("slow")

    assert C.phrase(ans, generate=boom)["text"] is None


def test_phrase_without_model_falls_back(store: RunStore, monkeypatch) -> None:
    monkeypatch.setattr(C, "ollama_status", lambda force=False: {"available": False, "reason": "none"})
    out = C.phrase(C.ask(store.get("full"), "help", store))
    assert out["available"] is False and out["text"] is None


# ------------------------------------------------------------------ tour + routes
def test_tour_follows_track_order_and_is_grounded(store: RunStore) -> None:
    t = C.tour(store.get("full"), store)
    ids = [s["id"] for s in t["steps"]]
    assert ids[0] == "overview" and ids[1:1 + len(C.TRACK_ORDER)] == list(C.TRACK_ORDER)
    allowed = C.allowed_numbers({"facts": t["facts"]})
    for s in t["steps"]:
        assert s["path"].startswith("/") and s["path"].count("run=") == 1
        assert "run=full" in s["path"] or s["id"] == "evaluate"  # evaluate opens the run calibrated with a local model
        for txt in (s["caption"], s.get("beyond") or ""):
            assert [n for n in C.numbers_in(txt) if n not in allowed] == [], (s["id"], txt)
        if s["requirement"]:
            assert s["beyond"]
    words = sum(len(f"{s['caption']} {s.get('beyond') or ''}".split()) for s in t["steps"])
    assert words <= 300  # narration fits a 60-90 s demo


def test_routes(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("FB_COPILOT_NO_LLM", "1")
    C._ollama_cache["value"] = None
    st = client.get("/api/copilot/status").json()
    assert st["suggestions"] and st["llm"]["available"] is False
    r = client.post("/api/runs/full/copilot/ask", json={"question": "explain the proof gate"})
    assert r.status_code == 200 and r.json()["intent"] == "explain"
    assert client.post("/api/runs/nope/copilot/ask", json={"question": "x"}).status_code == 404
    assert client.post("/api/runs/full/copilot/ask", json={"question": "x" * 600}).status_code == 422
    ph = client.post("/api/runs/full/copilot/phrase", json={"question": "is it reliable"}).json()
    assert ph["text"] is None and ph["available"] is False
    tour = client.get("/api/runs/full/copilot/tour").json()
    assert len(tour["steps"]) >= 8
    C._ollama_cache["value"] = None
