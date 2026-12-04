"""Solver, LLM-cache and Calibrator tests. No network: LLM calls use a fake backend or the committed cache."""
from __future__ import annotations

from pathlib import Path

import pytest
from conftest import load_golden

from forgebench.calibrate import _compat
from forgebench.calibrate.calibrator import Calibrator, patch_matches_reference
from forgebench.calibrate.llm_backends import BackendError, Completion
from forgebench.calibrate.solvers import (HeuristicSolver, LiteLLMSolver, NullSolver, OllamaSolver,
                                          OpenAICompatSolver, ReferenceSolver, make_solver)
from forgebench.models import FileBlob

ROOT = Path(__file__).resolve().parent.parent
COMMITTED_CACHE = ROOT / "out" / "llm_cache"


class FakeBackend:
    """Returns the task's reference solution as a fenced file block; counts calls."""

    def __init__(self, text: str = "", fail: bool = False):
        self.text, self.fail, self.calls = text, fail, 0

    def chat(self, model, messages, params):
        self.calls += 1
        if self.fail:
            raise BackendError("connection", "endpoint down")
        return Completion(self.text, {"wall_s": 0.01})


def _reference_reply(task) -> str:
    lang = task.language.value
    return "\n".join(f"### FILE: {b.path}\n```{lang}\n{b.content}```" for b in task.reference_solution)


def test_make_solver_specs(monkeypatch):
    assert isinstance(make_solver("null"), NullSolver) and isinstance(make_solver("oracle"), ReferenceSolver)
    h = make_solver("heuristic?max_checked=3&self_check=false")
    assert isinstance(h, HeuristicSolver) and h.max_checked == 3 and h.self_check is False
    o = make_solver("ollama")
    assert isinstance(o, OllamaSolver) and o.model == "qwen2.5:7b" and o.name == "ollama:qwen2.5:7b"
    o2 = make_solver("ollama:llama3:8b?temperature=0.7&seed=7")
    assert o2.model == "llama3:8b" and o2.stochastic and o2.name == "ollama:llama3:8b@t0.7"
    monkeypatch.delenv("FORGEBENCH_LLM_MODEL", raising=False)
    with pytest.raises(ValueError):
        make_solver("openai")
    assert isinstance(make_solver("openai:gpt-x", base_url="http://127.0.0.1:9/v1"), OpenAICompatSolver)
    with pytest.raises(ValueError):
        make_solver("litellm")
    with pytest.raises(ValueError):
        make_solver("mystery")
    try:
        assert isinstance(make_solver("litellm:some-model"), LiteLLMSolver)
    except ImportError:
        pass                                         # litellm is optional


def test_controls_return_expected_patches():
    t = load_golden("bugfix_valid")
    assert NullSolver().attempt(t).files == []
    assert [b.path for b in ReferenceSolver().attempt(t).files] == [b.path for b in t.reference_solution]


def test_llm_cache_write_then_offline_replay(tmp_path):
    t = load_golden("bugfix_valid")
    fake = FakeBackend(_reference_reply(t))
    s = OllamaSolver(cache_dir=str(tmp_path))
    s.backend = fake
    first = s.attempt(t)
    assert fake.calls == 1 and first.meta["cached"] is False and [b.path for b in first.files] == ["stats.py"]
    replay = OllamaSolver(cache_dir=str(tmp_path), cache_mode="replay")
    replay.backend = FakeBackend(fail=True)
    again = replay.attempt(t)
    assert again.meta["cached"] is True and again.meta["cache_key"] == first.meta["cache_key"]
    assert [b.content for b in again.files] == [b.content for b in first.files]
    miss = replay.attempt(load_golden("weak_tests"))
    assert miss.error_kind == "backend_error" and "replay mode" in miss.error


def test_backend_error_is_infrastructure_not_a_failure(tmp_path, local_runner):
    t = load_golden("bugfix_valid")
    s = OllamaSolver(cache_dir=str(tmp_path))
    s.backend = FakeBackend(fail=True)
    res = Calibrator(local_runner, [make_solver("null"), make_solver("reference"), s]).calibrate(t)
    assert res.details["excluded_solvers"] == {s.name: "every attempt hit a backend error"}
    assert res.details["solvers"][s.name]["n"] == 0 and res.difficulty.value == "unsolved"


@pytest.mark.parametrize("fixture", ["bugfix_valid", "js_bugfix_valid", "feature_valid"])
def test_committed_live_cache_replays_offline(fixture, any_runner):
    """The cached qwen2.5:7b completions from the live smoke replay with no network."""
    t = load_golden(fixture)
    s = OllamaSolver(cache_dir=str(COMMITTED_CACHE), cache_mode="replay")
    s.backend = FakeBackend(fail=True)
    key = s.request(t)["key"]
    if not (COMMITTED_CACHE / key[:2] / f"{key}.json").exists():
        pytest.skip("live-smoke cache not present in this checkout")
    out = s.attempt(t)
    assert out.meta["cached"] is True and out.files


def test_calibrator_end_to_end_with_heuristic(any_runner):
    t = load_golden("bugfix_valid")
    res = Calibrator(any_runner, [make_solver("null"), make_solver("reference"), make_solver("heuristic")]
                     ).calibrate(t)
    d = res.details
    assert d["harness_ok"] is True and d["controls"]["null"]["ok"] and d["controls"]["reference"]["ok"]
    h = d["solvers"]["heuristic"]
    assert h["c"] == 1 and h["attempts"][0]["matches_reference"] is True
    assert d["pass_at_k"]["heuristic"]["1"] == 1.0 and res.difficulty.value == "easy"


def test_patch_matches_reference_ignores_comments_only():
    t = load_golden("bugfix_valid")
    ref = t.reference_solution[0]
    commented = FileBlob(ref.path, ref.content.replace("\n", "  # note\n", 1))
    assert patch_matches_reference(t, [commented]) is True
    assert patch_matches_reference(t, []) is False
