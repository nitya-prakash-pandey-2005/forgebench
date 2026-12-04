"""Item response theory for coding tasks: a regularised 1PL (Rasch) model, stdlib only.

Model: for solver s with ability theta_s and task t with difficulty b_t, each of the
n_st graded attempts passes independently with

    P(pass) = sigmoid(theta_s - b_t)

so c_st passes out of n_st are Binomial(n_st, p_st) (pass@k sampling plugs straight in).

Estimation: joint maximum a posteriori with Gaussian priors theta ~ N(0, sd_a^2),
b ~ N(0, sd_b^2). The priors make every estimate finite, including tasks every solver
passes (or fails) and solvers that pass (or fail) everything, which plain maximum
likelihood cannot handle. The log posterior is concave, so alternating per-parameter
Newton-Raphson steps (exact, the Hessian is diagonal within each block) converge;
steps are clipped to +-1 logit for robustness.

Outputs per task: difficulty b, standard error 1/sqrt(info) (diagonal approximation),
infit / outfit mean squares (Rasch fit statistics: ~1 is expected; infit > 1.5 or
outfit > 2 flags an unexpected solve pattern worth an expert look, e.g. a weak solver
passing while strong ones fail: flaky test, shortcut, or mislabelled task). Per solver:
ability theta + SE. Summary: separation reliability (share of variance in b that is not
measurement error), expected vs observed pass rates, and a Wright map (persons and
items on one logit scale) ready for the dashboard.

Background: Rasch (1960); IRT for evaluation sets, e.g. Rodriguez et al. (2021)
"Evaluation Examples are not Equally Informative" and tinyBenchmarks (Polo et al.,
2024, arXiv:2402.14992).
"""
from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from .metrics import is_control

INFRA_MODES = {"backend_error"}


def _sigmoid(x: float) -> float:
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def responses_from_calibrations(calibrations: Iterable[Any], include_controls: bool = False
                                ) -> Dict[Tuple[str, str], Tuple[int, int]]:
    """``{(solver, task_id): (passes, attempts)}`` from CalibrationResults (objects or dicts).

    Uses ``details.solvers[*].n/c`` when present (infra errors already excluded), else
    counts ``attempts`` by solver name. Controls are excluded unless asked for.
    """
    out: Dict[Tuple[str, str], Tuple[int, int]] = {}
    for cal in calibrations:
        tid = str(_get(cal, "task_id", ""))
        if not tid:
            continue
        details = _get(cal, "details", {}) or {}
        per = details.get("solvers") if isinstance(details, Mapping) else None
        if isinstance(per, Mapping) and per:
            for name, d in per.items():
                if not isinstance(d, Mapping):
                    continue
                if not include_controls and (d.get("control") or is_control(name)):
                    continue
                n, c = int(d.get("n") or 0), int(d.get("c") or 0)
                if n > 0:
                    out[(str(name), tid)] = (c, n)
            continue
        counts: Dict[str, List[int]] = {}
        for a in _get(cal, "attempts", []) or []:
            name = str(_get(a, "solver", "?"))
            if not include_controls and is_control(name):
                continue
            err = str(_get(a, "error", "") or "")
            if err.startswith("backend_error"):
                continue
            cn = counts.setdefault(name, [0, 0])
            cn[0] += int(bool(_get(a, "passed", False)))
            cn[1] += 1
        for name, (c, n) in counts.items():
            if n > 0:
                out[(name, tid)] = (c, n)
    return out


def _logit(p: float) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def fit_rasch(responses: Mapping[Tuple[str, str], Tuple[int, int]], prior_sd_ability: float = 1.5,
              prior_sd_difficulty: float = 1.5, max_iter: int = 500, tol: float = 1e-6) -> Dict[str, Any]:
    """Fit the regularised Rasch model to ``{(solver, task): (passes, attempts)}``."""
    solvers = sorted({s for s, _ in responses})
    tasks = sorted({t for _, t in responses})
    base: Dict[str, Any] = {
        "model": "rasch-1pl", "estimator": "MAP with Gaussian priors, alternating Newton-Raphson",
        "prior_sd": {"ability": prior_sd_ability, "difficulty": prior_sd_difficulty},
        "n_tasks": len(tasks), "n_solvers": len(solvers),
        "n_responses": sum(n for _c, n in responses.values()),
    }
    if not responses:
        base.update(task_difficulty={}, solver_ability={}, task_se={}, solver_se={}, task_fit={}, solver_fit={},
                    misfit_tasks=[], converged=True, iterations=0, log_likelihood=0.0, log_posterior=0.0,
                    separation_reliability={"tasks": None, "solvers": None}, solver_expected_vs_observed={},
                    wright_map=wright_map({}, {}), notes=["no graded responses"])
        return base
    by_solver: Dict[str, List[Tuple[str, int, int]]] = {s: [] for s in solvers}
    by_task: Dict[str, List[Tuple[str, int, int]]] = {t: [] for t in tasks}
    for (s, t), (c, n) in responses.items():
        c, n = int(c), int(n)
        if n <= 0:
            continue
        by_solver[s].append((t, c, n))
        by_task[t].append((s, c, n))
    va, vb = prior_sd_ability ** 2, prior_sd_difficulty ** 2
    # starting values from marginal pass rates (shrunk towards 0.5)
    theta = {s: _logit((sum(c for _, c, _ in rows) + 0.5) / (sum(n for _, _, n in rows) + 1.0)) * 0.5
             for s, rows in by_solver.items()}
    b = {t: -_logit((sum(c for _, c, _ in rows) + 0.5) / (sum(n for _, _, n in rows) + 1.0)) * 0.5
         for t, rows in by_task.items()}
    converged, it = False, 0
    for it in range(1, max_iter + 1):
        delta = 0.0
        for s, rows in by_solver.items():
            g, h = -theta[s] / va, 1.0 / va
            for t, c, n in rows:
                p = _sigmoid(theta[s] - b[t])
                g += c - n * p
                h += n * p * (1 - p)
            step = max(-1.0, min(1.0, g / h))
            theta[s] += step
            delta = max(delta, abs(step))
        for t, rows in by_task.items():
            g, h = -b[t] / vb, 1.0 / vb
            for s, c, n in rows:
                p = _sigmoid(theta[s] - b[t])
                g -= c - n * p
                h += n * p * (1 - p)
            step = max(-1.0, min(1.0, g / h))
            b[t] += step
            delta = max(delta, abs(step))
        if delta < tol:
            converged = True
            break
    # standard errors (diagonal of the observed information incl. prior) and fit statistics
    loglik = 0.0
    task_se, solver_se, task_fit, solver_fit = {}, {}, {}, {}
    for s, rows in by_solver.items():
        info = 1.0 / va
        for t, c, n in rows:
            p = _sigmoid(theta[s] - b[t])
            info += n * p * (1 - p)
        solver_se[s] = round(1.0 / math.sqrt(info), 4)
        solver_fit[s] = _fit_stats([(c, n, _sigmoid(theta[s] - b[t])) for t, c, n in rows])
    for t, rows in by_task.items():
        info = 1.0 / vb
        for s, c, n in rows:
            p = _sigmoid(theta[s] - b[t])
            info += n * p * (1 - p)
            loglik += _binom_loglik(c, n, p)
        task_se[t] = round(1.0 / math.sqrt(info), 4)
        task_fit[t] = _fit_stats([(c, n, _sigmoid(theta[s] - b[t])) for s, c, n in rows])
    logpost = loglik - sum(v * v for v in theta.values()) / (2 * va) - sum(v * v for v in b.values()) / (2 * vb)
    misfit = sorted(t for t, f in task_fit.items()
                    if f["n"] >= 3 and ((f["infit"] or 0) > 1.5 or (f["outfit"] or 0) > 2.0))
    exp_obs = {}
    for s, rows in by_solver.items():
        tot = sum(n for _, _, n in rows)
        exp_obs[s] = {"observed": round(sum(c for _, c, _ in rows) / tot, 4),
                      "expected": round(sum(n * _sigmoid(theta[s] - b[t]) for t, _, n in rows) / tot, 4)}
    notes = []
    if len(solvers) < 2:
        notes.append("fewer than 2 graded solvers: difficulties only re-express pass rates (priors dominate)")
    if not converged:
        notes.append(f"did not converge within {max_iter} iterations")
    base.update(
        task_difficulty={t: round(v, 4) for t, v in sorted(b.items())},
        solver_ability={s: round(v, 4) for s, v in sorted(theta.items())},
        task_se=task_se, solver_se=solver_se, task_fit=task_fit, solver_fit=solver_fit, misfit_tasks=misfit,
        converged=converged, iterations=it, log_likelihood=round(loglik, 4), log_posterior=round(logpost, 4),
        separation_reliability={"tasks": _reliability(b, task_se), "solvers": _reliability(theta, solver_se)},
        solver_expected_vs_observed=exp_obs,
        wright_map=wright_map(theta, b, solver_se, task_se), notes=notes,
    )
    return base


def _binom_loglik(c: int, n: int, p: float) -> float:
    p = min(max(p, 1e-12), 1 - 1e-12)
    return math.lgamma(n + 1) - math.lgamma(c + 1) - math.lgamma(n - c + 1) + c * math.log(p) + (n - c) * math.log(1 - p)


def _fit_stats(rows: List[Tuple[int, int, float]]) -> Dict[str, Any]:
    """Infit / outfit mean squares over the responses of one task (or solver)."""
    z2, num, den = [], 0.0, 0.0
    for c, n, p in rows:
        var = n * p * (1 - p)
        if var <= 1e-12:
            continue
        resid = c - n * p
        z2.append(resid * resid / var)
        num += resid * resid
        den += var
    if len(z2) < 2 or den <= 0:
        return {"n": len(rows), "infit": None, "outfit": None}
    return {"n": len(rows), "infit": round(num / den, 4), "outfit": round(sum(z2) / len(z2), 4)}


def _reliability(est: Mapping[str, float], se: Mapping[str, float]) -> Optional[float]:
    vals = list(est.values())
    if len(vals) < 2:
        return None
    mean = sum(vals) / len(vals)
    var = sum((v - mean) ** 2 for v in vals) / (len(vals) - 1)
    if var <= 0:
        return 0.0
    mse = sum(se[k] ** 2 for k in est) / len(vals)
    return round(max(0.0, (var - mse) / var), 4)


def wright_map(abilities: Mapping[str, float], difficulties: Mapping[str, float],
               ability_se: Optional[Mapping[str, float]] = None, difficulty_se: Optional[Mapping[str, float]] = None,
               bin_width: float = 0.5, max_ids_per_bin: int = 50) -> Dict[str, Any]:
    """Persons (solvers) and items (tasks) on one logit scale, binned for a side-by-side plot."""
    ability_se = ability_se or {}
    difficulty_se = difficulty_se or {}
    values = list(abilities.values()) + list(difficulties.values())
    points = {
        "solvers": [{"name": s, "theta": round(v, 4), "se": ability_se.get(s)}
                    for s, v in sorted(abilities.items(), key=lambda kv: (kv[1], kv[0]))],
        "tasks": [{"task_id": t, "b": round(v, 4), "se": difficulty_se.get(t)}
                  for t, v in sorted(difficulties.items(), key=lambda kv: (kv[1], kv[0]))],
    }
    if not values:
        return {"bin_width": bin_width, "range": None, "bins": [], "points": points}
    lo = math.floor(min(values) / bin_width) * bin_width
    hi = math.ceil(max(values) / bin_width) * bin_width
    if hi <= lo:
        hi = lo + bin_width
    bins = []
    edge = lo
    while edge < hi - 1e-9:
        top = edge + bin_width
        last = top >= hi - 1e-9
        in_bin = (lambda v: edge <= v <= top) if last else (lambda v: edge <= v < top)  # noqa: E731
        task_ids = sorted(t for t, v in difficulties.items() if in_bin(v))
        bins.append({"lo": round(edge, 4), "hi": round(top, 4),
                     "solvers": sorted(s for s, v in abilities.items() if in_bin(v)),
                     "n_tasks": len(task_ids), "task_ids": task_ids[:max_ids_per_bin]})
        edge = top
    return {"bin_width": bin_width, "range": [round(lo, 4), round(hi, 4)], "bins": bins, "points": points}


def fit_from_calibrations(calibrations: Iterable[Any], include_controls: bool = False,
                          prior_sd_ability: float = 1.5, prior_sd_difficulty: float = 1.5,
                          max_iter: int = 500, tol: float = 1e-6) -> Dict[str, Any]:
    """Fit the Rasch model to pipeline CalibrationResults (objects or plain dicts)."""
    resp = responses_from_calibrations(calibrations, include_controls=include_controls)
    out = fit_rasch(resp, prior_sd_ability=prior_sd_ability, prior_sd_difficulty=prior_sd_difficulty,
                    max_iter=max_iter, tol=tol)
    out["controls_included"] = include_controls
    return out


def annotate(calibrations: Iterable[Any], fit: Mapping[str, Any]) -> int:
    """Write ``details.irt_difficulty`` (+ SE, fit) into each CalibrationResult in place."""
    n = 0
    diff = fit.get("task_difficulty") or {}
    for cal in calibrations:
        tid = str(_get(cal, "task_id", ""))
        if tid not in diff:
            continue
        details = _get(cal, "details", None)
        if details is None:
            continue
        details["irt_difficulty"] = diff[tid]
        details["irt_se"] = (fit.get("task_se") or {}).get(tid)
        f = (fit.get("task_fit") or {}).get(tid) or {}
        details["irt_fit"] = {"infit": f.get("infit"), "outfit": f.get("outfit"),
                              "misfit": tid in set(fit.get("misfit_tasks") or [])}
        n += 1
    return n
