"""Tests for the function-level generators (owner F2): seed library, SyntheticBugGenerator,
SpecFeatureGenerator. Includes a small real-sandbox verification (SubprocessRunner)."""
from __future__ import annotations

import ast
import json
import re
import shutil
import sys

import pytest

from forgebench.generators import bug_ops
from forgebench.generators.spec import SpecFeatureGenerator, stub_function
from forgebench.generators.synthetic import (
    SEEDS_ROOT,
    SyntheticBugGenerator,
    eval_examples,
    load_seeds,
    run_js_suite,
    run_python_suite,
)
from forgebench.io import stable_task_id
from forgebench.models import Language, Origin, Task, TaskKind

NODE = shutil.which("node")
LANGS = ["python", "javascript"] if NODE else ["python"]


@pytest.fixture(scope="module")
def seeds():
    return load_seeds(languages=LANGS)


@pytest.fixture(scope="module")
def syn_tasks():
    return SyntheticBugGenerator(languages=LANGS).generate(24, seed=7)


@pytest.fixture(scope="module")
def spec_tasks():
    return SpecFeatureGenerator(languages=LANGS).generate(200, seed=3)


def _module_tests(mod):
    if mod.language == "python":
        return run_python_suite(mod.name, mod.source, mod.tests_source)
    return run_js_suite(mod.name, [mod.source], mod.tests_source)[0]


# ----------------------------------------------------------------- seed library

def test_seed_library_size_and_spread(seeds):
    py = [f for m in seeds if m.language == "python" for f in m.functions]
    assert len(py) >= 40
    domains = {m.domain for m in seeds}
    assert len(domains) >= 12, domains
    if NODE:
        js = [f for m in seeds if m.language == "javascript" for f in m.functions]
        assert len(js) >= 10


def test_seed_files_are_original_mit_and_well_formed(seeds):
    names = set()
    for m in seeds:
        assert (m.language, m.name) not in names
        names.add((m.language, m.name))
        assert m.name not in sys.stdlib_module_names, f"{m.name} would shadow the stdlib"
        assert "MIT licence, ForgeBench contributors" in " ".join(m.source.replace("//", " ").split()), m.name
        assert m.summary and m.domain and m.functions
        for fn in m.functions.values():
            assert len(fn.requirements) >= 2 and len(fn.examples) >= 4, fn.qualname
            assert all(r["text"] and r["tests"] for r in fn.requirements)
        if m.language == "python":
            tree = ast.parse(m.tests_source)
            for node in tree.body:
                if isinstance(node, ast.FunctionDef) and node.name.startswith("test"):
                    assert not node.args.args and not node.decorator_list, f"{m.name}.{node.name}: plain tests only"
            top = {n.name for n in ast.parse(m.source).body if isinstance(n, ast.FunctionDef)}
            assert set(m.functions) <= top


def test_every_seed_suite_passes_and_ac_tests_exist(seeds):
    for m in seeds:
        res = _module_tests(m)
        assert res.load_error is None and not res.runaway, m.name
        assert res.tests and not res.failed, (m.name, res.failed)
        for fn in m.functions.values():
            for r in fn.requirements:
                missing = set(r["tests"]) - set(res.tests)
                assert not missing, (fn.qualname, missing)


def test_every_ac_test_fails_on_the_stub(seeds):
    """The acceptance criteria are real: each mapped test fails when the function is a stub."""
    for m in seeds:
        stubs = {fn: stub_function(m.language, m.source, fn) for fn in m.functions}
        assert all(stubs.values()), m.name
        if m.language == "python":
            results = {fn: run_python_suite(m.name, s[0], m.tests_source) for fn, s in stubs.items()}
        else:
            rows = run_js_suite(m.name, [s[0] for s in stubs.values()], m.tests_source)
            results = dict(zip(stubs, rows))
        for fn_name, res in results.items():
            fn = m.functions[fn_name]
            ac_tests = {t for r in fn.requirements for t in r["tests"]}
            assert not (ac_tests & set(res.passed)), (fn.qualname, sorted(ac_tests & set(res.passed)))


def test_examples_run_cleanly_on_reference(seeds):
    for m in seeds:
        for fn in m.functions.values():
            out = eval_examples(m.language, m.name, m.source, fn.examples)
            assert len(out) == len(fn.examples)
            for expr, (key, _display) in zip(fn.examples, out):
                assert key not in ("runaway", "load-error"), (fn.qualname, expr)
                assert key not in ("exc:NameError", "exc:SyntaxError", "exc:ReferenceError"), (fn.qualname, expr)


def test_python_harness_matches_semantics():
    src = "def f(x):\n    return x + 1\n\ndef spin():\n    while True:\n        pass\n"
    tests = ("from m1 import f, spin\nimport pytest\n\n"
             "def test_ok():\n    assert f(1) == 2\n\n"
             "def test_bad():\n    assert f(1) == 3\n\n"
             "def test_raises_missing():\n    with pytest.raises(ValueError):\n        f(1)\n\n"
             "def test_spin():\n    spin()\n")
    res = run_python_suite("m1", src, tests, ["f(41)", "f('x')"])
    assert res.tests == {"test_ok": True, "test_bad": False, "test_raises_missing": False, "test_spin": False}
    assert res.runaway
    assert res.examples[0] == ("ret:42", "returns `42`")
    assert res.examples[1][0] == "exc:TypeError"
    assert "m1" not in sys.modules


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_js_harness_matches_semantics():
    src = "function f(x) { return x + 1; }\nfunction spin() { for (;;) {} }\nmodule.exports = { f, spin };\n"
    tests = ("const test = require('node:test');\nconst assert = require('node:assert');\n"
             "const { f, spin } = require('./m1');\n"
             "test('ok', () => { assert.strictEqual(f(1), 2); });\n"
             "test('bad', () => { assert.deepStrictEqual([f(1)], [3]); });\n"
             "test('spin', () => { spin(); });\n")
    res = run_js_suite("m1", [src], tests, ["f(41)", "g(1)"])[0]
    assert res.tests == {"ok": True, "bad": False, "spin": False}
    assert res.runaway
    assert res.examples[0] == ("ret:42", "returns `42`")
    assert res.examples[1][0] == "exc:ReferenceError"


# ------------------------------------------------------------------ synthetic

def _check_common(t: Task, kind: TaskKind):
    assert t.kind == kind and t.origin == Origin.SYNTHETIC
    assert t.task_id == stable_task_id(t)
    assert t.source["license"] == "MIT" and t.source["generator"] in ("synthetic", "spec")
    md = t.metadata
    for key in ("requirements", "ac_to_tests", "fail_to_pass", "pass_to_pass", "difficulty_knobs", "entrypoint",
                "domain", "files_touched"):
        assert key in md, key
    assert md["fail_to_pass"], "every task has FAIL_TO_PASS tests"
    assert not set(md["fail_to_pass"]) & set(md["pass_to_pass"])
    ids = set(md["fail_to_pass"]) | set(md["pass_to_pass"])
    assert [f"AC{i}" for i in range(1, len(md["requirements"]) + 1)] == list(md["ac_to_tests"])
    for i, req in enumerate(md["requirements"], 1):
        assert req.startswith(f"AC{i}: ")
    for tests in md["ac_to_tests"].values():
        assert tests and set(tests) <= ids
    assert [b.path for b in t.workspace] == [b.path for b in t.reference_solution] == md["files_touched"]
    assert t.workspace[0].content != t.reference_solution[0].content
    test_file = t.tests.files[0]
    if t.language == Language.PYTHON:
        assert test_file.path.startswith("tests/test_") and t.tests.command == ["python", "-m", "pytest", "-q"]
        assert all(i.startswith(test_file.path + "::test") for i in ids)
    else:
        assert test_file.path.endswith(".test.js") and t.tests.framework == "node:test"
        assert all(i.startswith(test_file.path + "::") for i in ids)
    # the prompt never quotes hidden test code
    for line in test_file.content.splitlines():
        if line.strip().startswith(("assert", "def test", "test(")) and len(line.strip()) > 15:
            assert line.strip() not in t.prompt


def test_synthetic_tasks_follow_conventions(syn_tasks):
    assert len(syn_tasks) == 24
    assert len({t.task_id for t in syn_tasks}) == 24
    for t in syn_tasks:
        _check_common(t, TaskKind.BUG_FIX)
        bug = t.metadata["bug"]
        assert set(bug) == {"operator", "tag", "file", "lineno", "function", "description"}
        assert bug["operator"] in bug_ops.OPERATORS and bug["tag"] == bug_ops.OPERATORS[bug["operator"]]
        assert bug["tag"] in t.tags and t.metadata["domain"] in t.tags
        assert t.metadata["difficulty_knobs"]["n_bugs"] == 1
        # issue-style report: symptom + reproducible example, never the fix / operator
        assert "Steps to reproduce" in t.prompt and "Expected:" in t.prompt and "Actual:" in t.prompt
        assert bug["operator"] not in t.prompt
        assert bug["description"] not in t.prompt
        orig = t.metadata["bugs"][0]["original_snippet"]
        if len(orig.strip()) >= 10:
            assert orig not in t.prompt


def test_synthetic_mix_spreads_over_seeds_and_bug_families(syn_tasks):
    assert len({t.metadata["seed_module"] for t in syn_tasks}) >= 8
    assert len({t.metadata["bug"]["tag"] for t in syn_tasks}) >= 5
    if NODE:
        assert {t.language for t in syn_tasks} == {Language.PYTHON, Language.JAVASCRIPT}


def test_synthetic_repro_example_is_real(syn_tasks):
    """Re-run every reported call on the buggy and the reference code."""
    for t in syn_tasks[:12]:
        rep = t.metadata["repro"][0]
        mod = t.metadata["seed_module"]
        bad = eval_examples(t.language.value, mod, t.workspace[0].content, [rep["call"]])[0]
        good = eval_examples(t.language.value, mod, t.reference_solution[0].content, [rep["call"]])[0]
        assert bad[0] != good[0]
        assert bad[1] == rep["actual"] and good[1] == rep["expected"]
        assert rep["call"] in t.prompt


def test_synthetic_in_process_f2p_matches_rerun(syn_tasks, seeds):
    by_name = {(m.language, m.name): m for m in seeds}
    for t in syn_tasks[:10]:
        m = by_name[(t.language.value, t.metadata["seed_module"])]
        if m.language == "python":
            res = run_python_suite(m.name, t.workspace[0].content, m.tests_source)
        else:
            res = run_js_suite(m.name, [t.workspace[0].content], m.tests_source)[0]
        assert [m.test_id(x) for x in res.failed] == t.metadata["fail_to_pass"]


def test_synthetic_is_deterministic_and_prefix_stable():
    a = SyntheticBugGenerator(languages=["python"]).generate(10, seed=11)
    b = SyntheticBugGenerator(languages=["python"]).generate(10, seed=11)
    assert [json.dumps(x.to_dict(), sort_keys=True) for x in a] == [json.dumps(x.to_dict(), sort_keys=True) for x in b]
    longer = SyntheticBugGenerator(languages=["python"]).generate(14, seed=11)
    assert [x.task_id for x in longer[:10]] == [x.task_id for x in a]
    other = SyntheticBugGenerator(languages=["python"]).generate(10, seed=12)
    assert [x.task_id for x in other] != [x.task_id for x in a]
    assert SyntheticBugGenerator(languages=["python"]).generate(0) == []


def test_synthetic_filters_and_seeds_dir(tmp_path):
    gen = SyntheticBugGenerator(languages=["python"], exclude_tags=("boundary", "logic"))
    for t in gen.generate(8, seed=1):
        assert t.metadata["bug"]["tag"] not in ("boundary", "logic")
    gen = SyntheticBugGenerator(languages=["python"], operators=["arith_add_sub_swap"])
    tasks = gen.generate(5, seed=1)
    assert tasks and all(t.metadata["bug"]["operator"] == "arith_add_sub_swap" for t in tasks)
    # a custom seeds_dir with a single module
    src = SEEDS_ROOT / "functions" / "grading"
    dst = tmp_path / "functions" / "grading"
    shutil.copytree(src, dst)
    tasks = SyntheticBugGenerator(seeds_dir=str(tmp_path), languages=["python"]).generate(5, seed=0)
    assert tasks and {t.metadata["seed_module"] for t in tasks} == {"grading"}
    assert SyntheticBugGenerator(seeds_dir=str(tmp_path / "nothing")).generate(3) == []


def test_multi_bug_knob():
    tasks = SyntheticBugGenerator(languages=["python"], n_bugs=2).generate(6, seed=5)
    assert len(tasks) == 6
    for t in tasks:
        _check_common(t, TaskKind.BUG_FIX)
        bugs = t.metadata["bugs"]
        assert len(bugs) == 2 and t.metadata["difficulty_knobs"]["n_bugs"] == 2
        assert len({b["function"] for b in bugs}) == 2, "bugs sit in different functions"
        assert "multi-bug" in t.tags and len(t.metadata["repro"]) == 2
        assert t.prompt.count("Steps to reproduce") == 2
        # both injected changes are present in the workspace
        ws = t.workspace[0].content
        for b in bugs:
            if b["mutated_snippet"]:
                assert b["mutated_snippet"] in ws


# ----------------------------------------------------------------------- spec

def test_spec_tasks_cover_every_seed_function(spec_tasks, seeds):
    total = sum(len(m.functions) for m in seeds)
    assert len(spec_tasks) == total
    assert len({t.task_id for t in spec_tasks}) == total


def test_spec_tasks_follow_conventions(spec_tasks, seeds):
    by_name = {(m.language, m.name): m for m in seeds}
    for t in spec_tasks:
        _check_common(t, TaskKind.FEATURE)
        m = by_name[(t.language.value, t.metadata["seed_module"])]
        fn = t.metadata["entrypoint"]
        assert t.reference_solution[0].content == m.source
        ws = t.workspace[0].content
        if t.language == Language.PYTHON:
            assert f'raise NotImplementedError("{fn} is not implemented yet")' in ws
            ast.parse(ws)
        else:
            assert f"throw new Error('{fn} is not implemented yet');" in ws
        assert t.metadata["signature"] in t.prompt
        for req in t.metadata["requirements"]:
            assert req in t.prompt
        # every AC test fails on the stub (it is in FAIL_TO_PASS)
        f2p = set(t.metadata["fail_to_pass"])
        for tests in t.metadata["ac_to_tests"].values():
            assert set(tests) <= f2p
        # the reference body is not leaked in the prompt
        body_lines = [ln.strip() for ln in m.source.splitlines() if len(ln.strip()) > 25]
        assert not any(ln in t.prompt for ln in body_lines if not ln.startswith(('"""', "*", "//", "def ", "function ")))


def test_spec_is_deterministic():
    a = SpecFeatureGenerator(languages=["python"]).generate(8, seed=4)
    b = SpecFeatureGenerator(languages=["python"]).generate(8, seed=4)
    assert [x.to_dict() for x in a] == [x.to_dict() for x in b]
    c = SpecFeatureGenerator(languages=["python"]).generate(12, seed=4)
    assert [x.task_id for x in c[:8]] == [x.task_id for x in a]
    assert [x.task_id for x in SpecFeatureGenerator(languages=["python"]).generate(8, seed=5)] != \
        [x.task_id for x in a]


def test_stub_function_keeps_docstring_and_other_functions():
    src = 'import math\n\n\ndef a(x):\n    """Doc."""\n    y = x + 1\n    return y\n\n\ndef b():\n    return 2\n'
    out, sig = stub_function("python", src, "a")
    assert sig == "a(x)"
    assert '"""Doc."""' in out and "def b():\n    return 2" in out and "y = x + 1" not in out
    js = "// c\nfunction a(x, y = 2) {\n  return x + y;\n}\nfunction b() { return 1; }\nmodule.exports = { a, b };\n"
    out, sig = stub_function("javascript", js, "a")
    assert sig == "a(x, y = 2)" and "return x + y" not in out and "function b() { return 1; }" in out


# ------------------------------------------------------------- real sandbox proof

def _sandbox_sample(syn_tasks, spec_tasks):
    sample = []
    for lang in LANGS:
        sample.append(next(t for t in syn_tasks if t.language.value == lang))
        sample.append(next(t for t in spec_tasks if t.language.value == lang))
    sample.append(SyntheticBugGenerator(languages=["python"], n_bugs=2).generate(1, seed=2)[0])
    return sample


def test_real_sandbox_workspace_fails_and_reference_passes(syn_tasks, spec_tasks):
    from forgebench.sandbox.results import per_test_outcomes
    from forgebench.sandbox.runner import SubprocessRunner, overlay

    runner = SubprocessRunner()
    for t in _sandbox_sample(syn_tasks, spec_tasks):
        files = t.workspace + t.tests.files
        start = runner.run(files, t.tests.command, t.tests.timeout_s)
        ref = runner.run(overlay(files, t.reference_solution), t.tests.command, t.tests.timeout_s)
        assert not start.passed, t.task_id
        assert ref.passed and not ref.timed_out, (t.task_id, ref.stdout[-500:], ref.stderr[-500:])
        before = per_test_outcomes(start, t.tests.framework)
        after = per_test_outcomes(ref, t.tests.framework)
        f2p, p2p = set(t.metadata["fail_to_pass"]), set(t.metadata["pass_to_pass"])
        assert set(after) == f2p | p2p, t.task_id
        assert all(after.values())
        assert {k for k, ok in before.items() if not ok} == f2p
        assert {k for k, ok in before.items() if ok} == p2p


def test_registry_resolves_function_generators():
    from forgebench import registry

    paths = registry.GENERATOR_PATHS
    assert registry.load_object(paths["synthetic"]) is SyntheticBugGenerator
    assert registry.load_object(paths["spec"]) is SpecFeatureGenerator
    reg = registry.Registry(allow_fallbacks=False)
    gen = reg.generator("synthetic", languages=["python"])
    assert isinstance(gen, SyntheticBugGenerator) and not registry.is_fallback(gen)
    assert isinstance(reg.generator("spec", languages=["python"]), SpecFeatureGenerator)
