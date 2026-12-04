"""IRT, metrics and memorisation-probe tests (pure Python, no sandbox, no network)."""
from __future__ import annotations

import math

from forgebench.calibrate import memorization
from forgebench.calibrate.irt import annotate as irt_annotate
from forgebench.calibrate.irt import fit_from_calibrations
from forgebench.calibrate.metrics import mcnemar_exact, pass_at_k, spearman


def _cal(task_id, per_solver):
    """Calibration dict in the Calibrator's details shape: per_solver = {name: (c, n)}."""
    return {"task_id": task_id, "attempts": [], "pass_rate": 0.0, "difficulty": "medium",
            "details": {"solvers": {s: {"n": n, "c": c, "control": s in ("null", "reference")}
                                    for s, (c, n) in per_solver.items()}}}


def test_pass_at_k_matches_closed_form():
    assert pass_at_k(10, 0, 1) == 0.0
    assert pass_at_k(10, 10, 5) == 1.0
    assert math.isclose(pass_at_k(10, 3, 1), 0.3)
    assert math.isclose(pass_at_k(5, 2, 2), 1 - math.comb(3, 2) / math.comb(5, 2))


def test_irt_recovers_known_ordering():
    abilities = {"weak": -1.5, "mid": 0.0, "strong": 1.5}
    difficulties = {f"t{i}": d for i, d in enumerate([-2.0, -1.0, -0.3, 0.4, 1.2, 2.2])}
    n = 40
    cals = []
    for tid, b in difficulties.items():
        per = {s: (round(n / (1 + math.exp(-(a - b)))), n) for s, a in abilities.items()}
        per["null"] = (0, 1)              # controls are excluded from the fit
        cals.append(_cal(tid, per))
    fit = fit_from_calibrations(cals)
    assert fit["converged"] is True
    est_b = fit["task_difficulty"]
    order = sorted(difficulties)
    assert spearman([difficulties[t] for t in order], [est_b[t] for t in order]) == 1.0
    ab = fit["solver_ability"]
    assert set(ab) == set(abilities)
    assert ab["weak"] < ab["mid"] < ab["strong"]
    assert irt_annotate(cals, fit) == len(cals)
    assert all("irt_difficulty" in c["details"] for c in cals)


def test_mcnemar_exact():
    assert mcnemar_exact(0, 0) == 1.0
    assert math.isclose(mcnemar_exact(6, 0), 2 / 64)


def _task(tid, tier=None, family=None):
    meta = {}
    if tier:
        meta = {"variation": {"tier": tier, "variator": "rename"}, "family_id": family}
    return {"task_id": tid, "metadata": meta, "tags": []}


def test_memorization_insufficient_pairs_has_no_ci():
    tasks = [_task("o1"), _task("v1", "surface", "o1"), _task("o2"), _task("v2", "surface", "o2"),
             _task("s1", "semantic", "o1")]
    cals = [_cal("o1", {"llm": (1, 1)}), _cal("v1", {"llm": (0, 1)}),
            _cal("o2", {"llm": (1, 1)}), _cal("v2", {"llm": (1, 1)}), _cal("s1", {"llm": (0, 1)})]
    res = memorization.probe(tasks, cals)
    assert res["n_pairs"] == 2 and res["n_variants"] == 2          # semantic tier not paired
    s = res["solvers"]["llm"]
    assert s["ci95"] is None and "insufficient pairs" in s["ci_note"]
    assert s["gap"] == 0.5
    assert s["mcnemar"]["b_original_only"] == 1 and s["mcnemar"]["c_variant_only"] == 0
    assert "insufficient pairs" in s["verdict"]
    assert res["flagged_families"] == ["o1"]
    assert "insufficient pairs" in res["summary"]
    assert memorization.annotate(cals, res) == 2
    assert cals[1]["details"]["robustness"]["flags"][0]["role"] == "variant"


def test_memorization_ci_with_enough_pairs_is_deterministic():
    tasks, cals = [], []
    for i in range(8):
        tasks += [_task(f"o{i}"), _task(f"v{i}", "surface", f"o{i}")]
        cals += [_cal(f"o{i}", {"heuristic": (1, 1), "null": (0, 1)}),
                 _cal(f"v{i}", {"heuristic": (0 if i < 6 else 1, 1), "null": (0, 1)})]
    a = memorization.probe(tasks, cals)
    b = memorization.probe(tasks, cals)
    assert a == b
    s = a["solvers"]["heuristic"]
    assert "null" not in a["solvers"]                              # controls excluded
    assert s["n_pairs"] == 8 and s["gap"] == 0.75
    lo, hi = s["ci95"]
    assert 0 < lo <= 0.75 <= hi <= 1
    assert s["mcnemar"]["p_value"] < 0.05
    assert "possible reliance on surface form" in s["verdict"]
    assert "memorisation" in a["caveat"]


def test_memorization_handles_unpaired_and_empty():
    res = memorization.probe([_task("v9", "surface", "missing")], [])
    assert res["n_pairs"] == 0 and res["unpaired_variants"][0]["variant"] == "v9"
    assert "not applicable" in res["summary"]
    assert memorization.probe([], [])["n_pairs"] == 0


def test_memorization_per_task_matches_annotate_shape():
    tasks = [_task("o1"), _task("v1", "surface", "o1")]
    cals = [_cal("o1", {"llm": (1, 1)}), _cal("v1", {"llm": (0, 1)})]
    res = memorization.probe(tasks, cals)
    assert set(res["per_task"]) == {"o1", "v1"}
    memorization.annotate(cals, res)
    assert cals[1]["details"]["robustness"] == res["per_task"]["v1"]
