"""Report-card tests: full and partial inputs, false-pass audit, no invented numbers."""
from __future__ import annotations

from conftest import load_golden

from forgebench.calibrate import report_card
from forgebench.models import CalibrationResult, Difficulty, SolverAttempt, ValidationReport


def _cal(tid, solvers, details_extra=None):
    det = {"solvers": {}}
    for name, (c, n, match) in solvers.items():
        atts = [{"passed": i < c, "matches_reference": match if i < c else None} for i in range(n)]
        det["solvers"][name] = {"n": n, "c": c, "control": name in ("null", "reference"),
                                "modes": {"passed": c, "tests_failed": n - c}, "attempts": atts}
    det.update(details_extra or {})
    return CalibrationResult(task_id=tid, attempts=[], pass_rate=0.5, difficulty=Difficulty.MEDIUM, details=det)


def test_full_card_on_golden_tasks():
    bug, feat, weak = load_golden("bugfix_valid"), load_golden("feature_valid"), load_golden("weak_tests")
    feat.metadata["requirements"] = ["AC1: a", "AC2: b"]
    feat.metadata["ac_to_tests"] = {"AC1": ["tests/test_x.py::test_a"], "AC2": []}
    reports = [
        ValidationReport(task_id=bug.task_id, reference_passes=True, original_fails=True, flaky=False,
                         mutation_score=0.9, mutants_total=10, mutants_killed=9, valid=True,
                         details={"checks": {"reference_passes": {"ok": True}}, "fail_to_pass": ["a", "b"],
                                  "pass_to_pass": ["c"], "amplification": {"before": 0.5, "after": 0.9,
                                                                           "added_tests": ["t1", "t2"]}}),
        ValidationReport(task_id=weak.task_id, reference_passes=True, original_fails=True, flaky=False,
                         mutation_score=0.2, valid=False, reasons=["mutation score 0.20 below 0.6"],
                         details={"checks": {"reference_passes": {"ok": True}}}),
    ]
    cals = [
        _cal(bug.task_id, {"null": (0, 1, None), "reference": (1, 1, None), "heuristic": (1, 1, True),
                           "ollama:qwen2.5:7b": (1, 1, True)},
             {"contamination_match": {"id": "MBPP/1", "source": "MBPP", "score": 0.12, "contaminated": False},
              "irt_difficulty": -1.0}),
        _cal(weak.task_id, {"null": (0, 1, None), "reference": (1, 1, None), "heuristic": (1, 1, False),
                            "ollama:qwen2.5:7b": (0, 1, None)},
             {"contamination_match": {"id": "HumanEval/3", "source": "HumanEval", "score": 0.85,
                                      "contaminated": True}, "irt_difficulty": 0.5}),
        _cal(feat.task_id, {"null": (1, 1, None), "reference": (1, 1, None), "heuristic": (0, 1, None)}),
    ]
    card = report_card.build([bug, feat, weak], reports, cals)
    assert card["counts"]["tasks"] == 3 and card["counts"]["kind"] == {"bug_fix": 2, "feature": 1}
    assert card["counts"]["tier"] == {"original": 3} and card["counts"]["difficulty"] == {"medium": 3}
    v = card["validity"]
    assert v["reports"] == 2 and v["valid"] == 1 and v["valid_rate"] == 0.5 and v["tasks_without_report"] == 1
    m = card["mutation"]
    assert m["n"] == 2 and m["below_threshold_ids"] == [weak.task_id] and m["histogram"]["0.8-1.0"] == 1
    assert card["amplification"] == {"tasks_amplified": 1, "tests_added": 2, "mean_before": 0.5, "mean_after": 0.9}
    assert card["ac_coverage"]["acs_total"] >= 2 and card["ac_coverage"]["acs_covered"] >= 1
    assert card["tests"]["fail_to_pass_total"] >= 2 and card["tests"]["pass_to_pass_total"] >= 1
    ladder = {e["solver"]: e for e in card["solver_ladder"]}
    assert ladder["reference"]["pass_rate"] == 1.0 and ladder["ollama:qwen2.5:7b"]["pass_rate"] == 0.5
    assert ladder["heuristic"]["pass_at_k"]["1"] == round(2 / 3, 4)
    assert card["irt"]["available"] and card["irt"]["tasks"] == 2
    s = card["near_duplicate_screen"]
    assert s["label"].startswith("near-duplicate screen") and s["flagged_ids"] == [weak.task_id]
    assert s["screened"] == 2 and s["max_score"] == 0.85 and s["threshold"] == 0.8
    assert {c["name"] for c in s["corpora"]} == {"HumanEval", "MBPP"}
    fp = card["false_pass_audit"]
    flagged = {(i["task_id"], i["solver"]) for i in fp["items"]}
    assert flagged == {(weak.task_id, "heuristic"), (feat.task_id, "null")}
    assert fp["genuine_pattern_fixes"] == [{"task_id": bug.task_id, "solver": "heuristic"}]
    assert fp["false_pass_rate"] == round(2 / 3, 4)
    assert set(card["review_queue"]) == {weak.task_id, feat.task_id}


def test_partial_and_empty_inputs_never_raise():
    empty = report_card.build([], [], [])
    assert empty["counts"]["tasks"] == 0 and empty["validity"]["valid_rate"] is None
    assert empty["false_pass_audit"]["false_pass_rate"] is None and empty["notes"]
    task = load_golden("bugfix_valid").to_dict()
    task["metadata"] = None
    weird = report_card.build([task, None], [{"task_id": task["task_id"], "details": None}],
                              [{"task_id": task["task_id"],
                                "attempts": [{"solver": "heuristic", "passed": True},
                                             {"solver": "ollama:x", "passed": False,
                                              "error": "backend_error: down"}]}])
    assert weird["counts"]["tasks"] == 1
    ladder = {e["solver"]: e for e in weird["solver_ladder"]}
    assert ladder["ollama:x"]["graded_tasks"] == 0 and ladder["ollama:x"]["pass_rate"] is None
    assert weird["false_pass_audit"]["items"][0]["reason"].startswith("weak-solver patch passes (no reference")


def test_card_includes_memorization_and_irt_fit_when_given():
    card = report_card.build([], [], [], irt={"task_difficulty": {"a": -1.0, "b": 1.0},
                                              "solver_ability": {"h": 0.2}, "converged": True},
                             memorization={"n_pairs": 0, "summary": "none", "flagged_families": [], "caveat": "c"})
    assert card["irt"]["source"] == "fit" and card["irt"]["difficulty"]["n"] == 2
    assert card["memorization"]["summary"] == "none"


def test_card_fits_irt_and_probes_memorization_when_not_given():
    tasks = [{"task_id": "o1", "metadata": {}}, {"task_id": "v1", "metadata": {
        "variation": {"tier": "surface"}, "family_id": "o1"}}]
    cals = [_cal("o1", {"heuristic": (1, 1, True), "ollama:m": (1, 1, True)}),
            _cal("v1", {"heuristic": (0, 1, None), "ollama:m": (1, 1, True)})]
    card = report_card.build(tasks, [], cals)
    assert card["irt"]["available"] and card["irt"]["source"].startswith("fit")
    assert card["memorization"]["n_pairs"] == 1 and card["memorization"]["flagged_families"] == ["o1"]
    assert card["counts"]["tier"] == {"original": 1, "surface": 1}
