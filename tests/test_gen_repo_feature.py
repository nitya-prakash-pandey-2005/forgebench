"""RepoFeatureGenerator: feature packs on the bundled ShopCart / LendLib codebases (owner: F3).

Every template is rendered AND executed: F2P fail on the base repo and pass with the
reference, P2P (the repo's own suite) passes on both.
"""
from __future__ import annotations

import pytest

from forgebench.generators.repo_feature import LOAD_ERRORS, RepoFeatureGenerator, load_templates
from forgebench.generators.repo_utils import verify_tasks
from forgebench.models import Origin, TaskKind

SHOPCART = {"discount_codes", "free_shipping", "loyalty_points", "bulk_pricing", "low_stock_alerts", "regional_tax"}
LENDLIB = {"renewal_limits", "hold_priority", "fine_caps"}


@pytest.fixture(scope="module")
def gen():
    return RepoFeatureGenerator()


@pytest.fixture(scope="module")
def seed0_tasks(gen):
    return [gen.make_task(name, None, seed=0) for name in gen.templates()]


def test_templates_flagship_first_and_both_repos(gen):
    names = gen.templates()
    assert names[0] == "discount_codes"
    assert SHOPCART | LENDLIB <= set(names)
    assert not LOAD_ERRORS


def test_task_shape_and_conventions(seed0_tasks):
    for task in seed0_tasks:
        meta = task.metadata
        assert task.kind is TaskKind.FEATURE and task.origin is Origin.SYNTHETIC
        assert task.task_id.startswith("synthetic-")
        reqs = meta["requirements"]
        assert len(reqs) >= 5, meta["template"]
        assert [r.split(":", 1)[0] for r in reqs] == [f"AC{i}" for i in range(1, len(reqs) + 1)]
        assert all("Given" in r and "then" in r for r in reqs), meta["template"]
        assert set(meta["ac_to_tests"]) == {f"AC{i}" for i in range(1, len(reqs) + 1)}
        assert all(meta["ac_to_tests"].values())
        assert sorted(meta["fail_to_pass"]) == sorted(t for ids in meta["ac_to_tests"].values() for t in ids)
        assert len(meta["pass_to_pass"]) >= 40 and meta["pass_to_pass_method"] == "executed"
        assert not set(meta["fail_to_pass"]) & set(meta["pass_to_pass"])
        assert meta["files_touched"] == sorted(b.path for b in task.reference_solution)
        assert task.source["license"] == "MIT" and task.source["generator"] == "repo_feature"
        assert meta["domain"] in ("e-commerce", "library-loans")
        assert task.source["path"] not in {b.path for b in task.workspace}   # hidden acceptance tests
        for ref in task.reference_solution:          # no reference line pasted into the prompt
            added = [ln.strip() for ln in ref.content.splitlines() if len(ln.strip()) > 30]
            assert not any(ln in task.prompt for ln in added if ln.startswith(("return ", "raise ", "if "))), ref.path


def test_flagship_is_multi_file_with_full_shopcart_suite(gen):
    task = gen.generate(1, seed=0)[0]
    meta = task.metadata
    assert meta["template"] == "discount_codes" and meta["params"]["percent"] == 20
    assert "shopcart/discounts.py" in meta["files_added"]
    assert len(meta["files_touched"]) >= 4
    assert len(meta["requirements"]) >= 8
    assert len(meta["pass_to_pass"]) == 78          # the whole ShopCart suite


def test_every_template_verifies_for_real(seed0_tasks):
    reports = verify_tasks(seed0_tasks)
    bad = {t.metadata["template"]: r["problems"][:3] for t, r in zip(seed0_tasks, reports) if not r["ok"]}
    assert not bad


def test_discount_code_family_is_meaningfully_different(gen):
    base = gen.make_task("discount_codes", {"kind": "percent", "percent": 20, "min_spend": None, "expiry": None,
                                            "usage_limit": None, "stacking": "stack"}, seed=1)
    variants = {
        "fixed": gen.make_task("discount_codes", dict(base.metadata["params"], kind="fixed", amount="10.00"), seed=1),
        "min_spend": gen.make_task("discount_codes", dict(base.metadata["params"], min_spend="50.00"), seed=1),
        "expiry": gen.make_task("discount_codes", dict(base.metadata["params"], expiry="2026-03-31T23:59"), seed=1),
        "exclusive": gen.make_task("discount_codes", dict(base.metadata["params"], stacking="exclusive"), seed=1),
    }
    ids = {base.task_id} | {t.task_id for t in variants.values()}
    assert len(ids) == 5
    assert any("minimum" in r for r in variants["min_spend"].metadata["requirements"])
    assert any("expired" in r for r in variants["expiry"].metadata["requirements"])
    assert "shopcart/pricing.py" in variants["exclusive"].metadata["files_touched"]
    assert "shopcart/pricing.py" not in base.metadata["files_touched"]
    reports = verify_tasks([base, *variants.values()])
    assert all(r["ok"] for r in reports), [r["problems"][:2] for r in reports]


def test_vary_params_changes_one_knob(gen):
    params = gen.sample_params("discount_codes", seed=3)
    varied = gen.vary_params("discount_codes", params, seed=5)
    assert varied is not None and varied != params
    assert set(gen.param_space("discount_codes")) >= {"kind", "min_spend", "expiry", "usage_limit", "stacking"}


def test_superseded_tests_leave_pass_to_pass(gen):
    task = gen.make_task("renewal_limits", {"renew_from": "now", "max_renewals": 1}, seed=0)
    sup = task.metadata["superseded_tests"]
    assert "tests/test_loans.py::test_renewal_extends_from_the_due_date" in sup
    assert not set(sup) & set(task.metadata["pass_to_pass"])
    updated = {b.path: b.content for b in task.tests.files}["tests/test_loans.py"]
    assert "def test_renewal_extends_from_the_due_date" not in updated
    assert "def test_overdue_or_returned_loans_cannot_be_renewed" in updated


def test_generate_is_deterministic_and_prefix_stable():
    a = RepoFeatureGenerator().generate(4, seed=7)
    b = RepoFeatureGenerator().generate(4, seed=7)
    assert [t.task_id for t in a] == [t.task_id for t in b]
    assert [t.prompt for t in a] == [t.prompt for t in b]
    c = RepoFeatureGenerator().generate(2, seed=7)
    assert [t.task_id for t in c] == [t.task_id for t in a[:2]]
    d = RepoFeatureGenerator().generate(4, seed=8)
    assert [t.task_id for t in d] != [t.task_id for t in a]


def test_broken_pack_is_skipped(tmp_path):
    repo = tmp_path / "toy"
    (repo / "features").mkdir(parents=True)
    (repo / "features" / "broken.py").write_text("def oops(:\n", encoding="utf-8")
    assert load_templates([repo]) == {}
    assert any("broken.py" in key for key in LOAD_ERRORS)
    LOAD_ERRORS.clear()
