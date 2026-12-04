"""Tests for the F5 variation engine: every variator on the golden fixtures, validity proven with the real
SubprocessRunner, determinism, engine contract and diversity report sanity."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional, Tuple

import pytest

from conftest import HAS_NODE, files_for, load_golden
from forgebench.io import stable_task_id
from forgebench import models as fb_models
from forgebench.models import FileBlob, Language, Origin, Task, TaskKind
from forgebench.variation import variators as V
from forgebench.variation.diversity import diversity_report, task_distance
from forgebench.variation.engine import VariationEngine

GOLDEN = ["bugfix_valid", "feature_valid", "weak_tests", "js_bugfix_valid"]
SHIPPING_WS = '''def shipping_cost(subtotal, weight_kg):
    """Shipping is free for orders of 50 or more; otherwise 5 plus 2 per kg."""
    if subtotal > 50:
        return 0
    return 5 + 2 * weight_kg
'''
SHIPPING_REF = SHIPPING_WS.replace("subtotal > 50", "subtotal >= 50")
SHIPPING_TESTS = '''from shipping import shipping_cost


def test_free_at_threshold():
    assert shipping_cost(50, 3) == 0


def test_free_above():
    assert shipping_cost(80, 1) == 0


def test_paid_below():
    assert shipping_cost(20, 2) == 9


def test_zero_weight():
    assert shipping_cost(10, 0) == 5


def test_is_free_flag():
    assert not shipping_cost(60, 1)
'''


def shipping_task() -> Task:
    t = Task(task_id="", kind=TaskKind.BUG_FIX, language=Language.PYTHON, origin=Origin.SYNTHETIC,
             title="Fix free-shipping threshold",
             prompt="`shipping_cost(subtotal, weight_kg)` in `shipping.py` must make shipping free for orders of 50 "
                    "or more; otherwise it costs 5 plus 2 per kg. Currently an order of exactly 50 is still charged. "
                    "Fix the bug.",
             workspace=[FileBlob("shipping.py", SHIPPING_WS)], reference_solution=[FileBlob("shipping.py", SHIPPING_REF)],
             tests=fb_models.TestSpec(framework="pytest", files=[FileBlob("tests/test_shipping.py", SHIPPING_TESTS)],
                            command=["python", "-m", "pytest", "-q"]),
             tags=["boundary"], source={"generator": "test-fixture", "license": "MIT"},
             metadata={"requirements": ["AC1: orders of 50 or more ship free", "AC2: otherwise 5 plus 2 per kg"],
                       "ac_to_tests": {"AC1": ["tests/test_shipping.py::test_free_at_threshold"],
                                       "AC2": ["tests/test_shipping.py::test_paid_below"]}})
    t.task_id = stable_task_id(t)
    return t


def all_fixtures() -> Dict[str, Task]:
    out = {n: load_golden(n) for n in GOLDEN if n != "js_bugfix_valid" or HAS_NODE}
    out["shipping"] = shipping_task()
    return out


@pytest.fixture(scope="module")
def runner():
    from forgebench.sandbox.runner import SubprocessRunner
    return SubprocessRunner()


@pytest.fixture(scope="module")
def produced() -> Dict[Tuple[str, str], Optional[Task]]:
    """(variator name, fixture name) -> variant (or None), computed once, in parallel."""
    fixtures = all_fixtures()
    jobs = [(cls, n, t) for cls in V.VARIATOR_CLASSES for n, t in fixtures.items()]

    def one(job):
        cls, n, t = job
        v = cls()
        return (v.name, n), (v.vary(t, seed=3) if v.applies(t) else None)

    with ThreadPoolExecutor(max_workers=6) as ex:
        return dict(ex.map(one, jobs))


def run_ok(runner, task: Task, patch: Optional[List[FileBlob]]) -> bool:
    res = runner.run(files_for(task, patch), list(task.tests.command), 120)
    return bool(res.passed)


# ------------------------------------------------------------------ registry / contract


def test_at_least_ten_variators_across_three_tiers():
    assert len(V.ALL_VARIATORS) >= 10
    assert {v.tier for v in V.ALL_VARIATORS} == {"surface", "structural", "semantic"}
    names = [v.name for v in V.ALL_VARIATORS]
    assert len(names) == len(set(names))
    for v in V.ALL_VARIATORS:
        assert callable(v.vary) and v.tier in V.TIERS and v.name
    assert {v.tier for v in V.DEFAULT_VARIATORS} == {"surface", "structural", "semantic"}
    table = V.variator_table()
    assert len(table) == len(V.ALL_VARIATORS) and all("description" in r for r in table)


def test_registry_lookup_finds_variators_by_name():
    # registry._variators matches class attribute `name` or the class name (lower-cased)
    found = {}
    for attr in dir(V):
        obj = getattr(V, attr)
        if isinstance(obj, type) and callable(getattr(obj, "vary", None)):
            found[str(getattr(obj, "name", "")).lower()] = obj
    for v in V.ALL_VARIATORS:
        assert v.name in found


# ------------------------------------------------------------------ every variator produces valid variants


def test_each_variator_produces_a_valid_variant_somewhere(produced):
    by_variator: Dict[str, int] = {}
    for (name, _), child in produced.items():
        by_variator[name] = by_variator.get(name, 0) + (child is not None)
    expected = {v.name for v in V.ALL_VARIATORS} - {"requirement_change"}  # needs F3 templates (own test)
    missing = sorted(n for n in expected if not by_variator.get(n))
    assert not missing, f"variators that produced nothing on the fixtures: {missing}"


def test_variants_are_valid_when_run_with_subprocess_runner(produced, runner):
    items = [(k, c) for k, c in sorted(produced.items(), key=lambda kv: kv[0]) if c is not None]
    assert len(items) >= 20

    def check(item):
        key, child = item
        # one retry for the reference: on a loaded machine a sandbox start can fail (seen with 16 agents)
        ref_ok = run_ok(runner, child, child.reference_solution) or run_ok(runner, child, child.reference_solution)
        orig_ok = run_ok(runner, child, None)
        return key, ref_ok, orig_ok

    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(check, items))
    bad = [(k, r, o) for k, r, o in results if not r or o]
    assert not bad, f"invalid variants (key, reference passes, original passes): {bad}"


def test_variant_metadata_contract(produced):
    fixtures = all_fixtures()
    for (name, fx), child in produced.items():
        if child is None:
            continue
        parent = fixtures[fx]
        var = child.metadata["variation"]
        assert var["variator"] == name
        assert var["tier"] in V.TIERS
        assert f"tier:{var['tier']}" in child.tags
        assert 0.0 <= var["distance"] <= 1.0
        assert var["distance"] == pytest.approx(task_distance(parent, child), abs=1e-4)
        assert isinstance(var["params"], dict) and var["check"]["ok"] is True
        assert child.origin == Origin.VARIANT and child.parent_id == parent.task_id
        assert child.metadata["family_id"] == parent.task_id
        assert child.task_id == stable_task_id(child) and child.task_id != parent.task_id
        assert child.metadata["fail_to_pass"], (name, fx)
        assert child.source.get("license")
        json.dumps(child.to_dict())  # JSON contract
        if var["tier"] != "semantic":
            assert child.kind == parent.kind
        ac = child.metadata.get("ac_to_tests")
        if ac:
            known = set(child.metadata["fail_to_pass"]) | set(child.metadata["pass_to_pass"])
            assert all(t in known for ids in ac.values() for t in ids), (name, fx, ac)


def test_rename_keeps_prompt_and_code_in_sync(produced):
    child = produced[("rename", "bugfix_valid")]
    assert child is not None
    mapping = child.metadata["variation"]["params"]["module_level"]
    new_name = mapping["count_in_range"]
    assert new_name in child.prompt and "count_in_range" not in child.prompt
    assert all("count_in_range" not in b.content for b in child.tests.files + child.reference_solution)


def test_bug_swap_changes_the_bug_and_hides_the_fix(produced):
    child = produced[("bug_swap", "bugfix_valid")]
    assert child is not None
    parent = load_golden("bugfix_valid")
    assert child.workspace != parent.workspace
    bug = child.metadata["bug"]
    assert bug["operator"] and bug["tag"] and bug["file"] == "stats.py"
    assert bug["description"] not in child.prompt  # the operator description would give the fix away
    assert child.kind == TaskKind.BUG_FIX


def test_constant_change_regenerates_expected_values(produced):
    child = produced[("constant_change", "shipping")]
    assert child is not None
    p = child.metadata["variation"]["params"]
    assert p["assertions_rewritten"] >= 1 and p["from"] != p["to"]
    assert str(p["to"]) in child.prompt
    beh = child.metadata["variation"]["behavior"]
    assert 0 < beh["semantic_delta"] <= 1


def test_module_move_rewrites_imports(produced):
    child = produced[("module_move", "bugfix_valid")]
    assert child is not None
    p = child.metadata["variation"]["params"]
    paths = {b.path for b in child.workspace}
    assert p["to"] in paths and p["from"] not in paths
    assert p["to"] in child.prompt
    assert any(p["module_to"] in b.content for b in child.tests.files)


def test_invalid_parent_gives_no_variant():
    t = load_golden("invalid_original_passes")
    # behaviour-preserving variators inherit the parent's invalidity, so the oracle must refuse them
    for cls in (V.IdentifierRename, V.PromptParaphrase, V.SplitFunction, V.DistractorCode, V.ModuleMove):
        assert cls().vary(t, seed=0) is None, cls.name


def test_variators_are_deterministic():
    t = load_golden("bugfix_valid")
    for cls in (V.IdentifierRename, V.PromptParaphrase, V.DistractorCode, V.BugSwap):
        a, b = cls().vary(t, seed=11), cls().vary(t, seed=11)
        assert a is not None and b is not None
        assert a.task_id == b.task_id and a.to_dict() == b.to_dict()


def test_requirement_change_skips_cleanly_without_template():
    t = load_golden("feature_valid")
    t.metadata["template"] = "no_such_template"
    t.metadata["params"] = {"x": 1}
    t.source["repo"] = "no_such_repo"
    assert V.RequirementChange().vary(t, seed=0) is None


def test_requirement_change_on_repo_feature_task():
    try:
        from forgebench.generators.repo_feature import RepoFeatureGenerator
        gen = RepoFeatureGenerator()
        names = gen.templates()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"repo_feature generator unavailable: {exc}")
    if not names:
        pytest.skip("repo_feature has no templates yet (F3)")
    parent = gen.make_task(names[0], seed=1)
    child = V.RequirementChange().vary(parent, seed=0)
    assert child is not None
    var = child.metadata["variation"]
    assert var["tier"] == "semantic" and var["params"]["changed"]
    assert child.metadata["params"] != parent.metadata["params"]
    assert set(child.metadata["ac_to_tests"]) and child.metadata["fail_to_pass"]


# ------------------------------------------------------------------ engine


def test_engine_respects_k_and_is_deterministic():
    eng = VariationEngine()
    for name in ("bugfix_valid", "feature_valid"):
        t = load_golden(name)
        a = eng.expand(t, k=3, seed=5)
        b = VariationEngine().expand(t, k=3, seed=5)
        assert 1 <= len(a) <= 3
        assert [x.task_id for x in a] == [x.task_id for x in b]
        assert len({x.task_id for x in a}) == len(a)
        assert len({x.metadata["variation"]["tier"] for x in a}) == len(a)  # tier-balanced: one per tier
    assert eng.expand(load_golden("bugfix_valid"), k=0) == []


def test_engine_tier_filter_and_names():
    t = load_golden("bugfix_valid")
    eng = VariationEngine(tiers=("structural",))
    out = eng.expand(t, k=2, seed=1)
    assert out and all(x.metadata["variation"]["tier"] == "structural" for x in out)
    named = VariationEngine(variators=["paraphrase", "bug_swap"]).expand(t, k=2, seed=1)
    assert sorted(x.metadata["variation"]["variator"] for x in named) == ["bug_swap", "paraphrase"]
    with pytest.raises(ValueError):
        VariationEngine(variators=["nope"])


def test_engine_k1_spreads_tiers_over_a_run():
    eng = VariationEngine()
    tiers = set()
    t = load_golden("bugfix_valid")
    for seed in range(6):
        out = eng.expand(t, k=1, seed=seed)
        assert len(out) == 1
        tiers.add(out[0].metadata["variation"]["tier"])
    assert len(tiers) >= 2


def test_engine_self_checks_foreign_variators():
    class Broken:
        name, tier = "broken", "surface"

        def vary(self, task, seed=0):
            child = Task.from_dict(task.to_dict())
            child.reference_solution = list(child.workspace)  # reference == buggy workspace: invalid
            child.prompt += " (copy)"
            return child

    class Paraphrase:
        name, tier = "foreign_paraphrase", "surface"

        def vary(self, task, seed=0):
            child = Task.from_dict(task.to_dict())
            child.prompt = "Please help: " + child.prompt
            return child

    t = load_golden("bugfix_valid")
    assert VariationEngine(variators=[Broken()]).expand(t, k=2) == []
    out = VariationEngine(variators=[Paraphrase()]).expand(t, k=1)
    assert len(out) == 1 and out[0].metadata["variation"]["tier"] == "surface"
    assert out[0].metadata["fail_to_pass"] and out[0].origin == Origin.VARIANT


# ------------------------------------------------------------------ diversity


def test_diversity_report_per_tier_distributions(produced):
    fixtures = all_fixtures()
    tasks = list(fixtures.values()) + [c for c in produced.values() if c is not None]
    rep = diversity_report(tasks)
    assert rep["n_tasks"] == len(tasks)
    assert 0 < rep["lexical_diversity"] <= 1 and 0 < rep["coverage_entropy"] <= 1
    by_tier = rep["variants"]["distance_by_tier"]
    assert set(by_tier) == {"surface", "structural", "semantic"}
    for stats in by_tier.values():
        assert stats["n"] >= 1 and 0 <= stats["min"] <= stats["p25"] <= stats["median"] <= stats["p75"] <= stats["max"] <= 1
        assert sum(stats["histogram"].values()) == stats["n"]
    assert by_tier["semantic"]["mean"] > by_tier["structural"]["mean"]
    nd = rep["near_duplicates"]
    assert nd["near_dup_rate"] < 0.05 and nd["meets_target"] is True
    assert 0 <= nd["near_dup_rate_any_pair_at_strict"] <= 1
    assert rep["families"]["multi_tier_families"] >= 1
    assert diversity_report(tasks) == rep  # deterministic


def _flagship():
    try:
        from forgebench.generators.repo_feature import RepoFeatureGenerator
        gen = RepoFeatureGenerator()
        if "discount_codes" not in gen.templates():
            pytest.skip("discount_codes template not available (F3)")
        return gen.make_task("discount_codes", seed=1)
    except pytest.skip.Exception:
        raise
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"repo_feature generator unavailable: {exc}")


def test_engine_on_flagship_discount_codes_family(runner):
    parent = _flagship()
    out = VariationEngine().expand(parent, k=3, seed=0)
    assert 2 <= len(out) <= 3
    assert len({c.metadata["variation"]["tier"] for c in out}) == len(out)
    for child in out:
        assert child.metadata["family_id"] == parent.task_id and child.metadata["variation"]["check"]["ok"]
    semantic = [c for c in out if c.metadata["variation"]["tier"] == "semantic"]
    for child in semantic[:1]:  # prove one repo-level variant with the real runner
        assert run_ok(runner, child, child.reference_solution)
        assert not run_ok(runner, child, None)
