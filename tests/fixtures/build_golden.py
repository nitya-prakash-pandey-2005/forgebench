"""Regenerate the golden Task fixtures in this folder.

Run from the project root:

    .venv/Scripts/python tests/fixtures/build_golden.py

Each fixture is a hand-written, frozen-contract `Task` serialised with
`Task.to_dict()`. The expected behaviour of every fixture is recorded in
`metadata["golden"]` so any module's tests can assert against it:

    expected_reference_passes  workspace + reference_solution -> tests pass
    expected_original_fails    untouched workspace -> tests fail
    expected_flaky             reference outcome changes between reruns
    expected_valid             final Validator verdict
    expected_mutation          "strong" | "weak" | None (relative test strength)

Fixtures (file name -> purpose):
    bugfix_valid.json             valid Python bug-fix (inclusive-bound off-by-one), strong tests
    feature_valid.json            valid Python feature task (implement slugify from docstring)
    invalid_original_passes.json  INVALID: workspace already correct, so the original passes
    flaky.json                    INVALID: one hidden test is a coin flip (~50% pass per run)
    weak_tests.json               valid Python bug-fix but a single weak test (low mutation score)
    js_bugfix_valid.json          valid JavaScript bug-fix graded with `node --test`
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))

from forgebench.models import (  # noqa: E402
    FileBlob, Language, Origin, Task, TaskKind,
)
from forgebench import models as m  # noqa: E402

PYTEST_CMD = ["python", "-m", "pytest", "-q"]


def tid(origin: Origin, name: str) -> str:
    return f"{origin.value}-{hashlib.sha1(name.encode()).hexdigest()[:10]}"


def golden(**kw):
    base = {
        "expected_reference_passes": True,
        "expected_original_fails": True,
        "expected_flaky": False,
        "expected_valid": True,
        "expected_mutation": None,
        "fixture": True,
    }
    base.update(kw)
    return {"golden": base}


# ------------------------------------------------------------------ bug-fix
STATS_REF = '''def count_in_range(values, lo, hi):
    """Return how many values v satisfy lo <= v <= hi (both bounds inclusive)."""
    count = 0
    for v in values:
        if lo <= v <= hi:
            count += 1
    return count
'''
STATS_BUG = STATS_REF.replace("if lo <= v <= hi:", "if lo <= v < hi:")
STATS_TESTS = '''from stats import count_in_range


def test_basic():
    assert count_in_range([1, 2, 3, 4, 5], 2, 4) == 3


def test_inclusive_upper_bound():
    assert count_in_range([5, 5, 5], 1, 5) == 3


def test_inclusive_lower_bound():
    assert count_in_range([1], 1, 3) == 1


def test_empty():
    assert count_in_range([], 0, 10) == 0


def test_none_in_range():
    assert count_in_range([1, 2, 30], 5, 9) == 0


def test_negative_values():
    assert count_in_range([-3, -2, -1, 0], -2, 0) == 3
'''

bugfix_valid = Task(
    task_id=tid(Origin.SYNTHETIC, "golden-bugfix-valid"),
    kind=TaskKind.BUG_FIX, language=Language.PYTHON, origin=Origin.SYNTHETIC,
    title="Fix inclusive upper bound in count_in_range",
    prompt=("`count_in_range(values, lo, hi)` in `stats.py` should count values with "
            "lo <= v <= hi (both bounds inclusive) but it under-counts values equal to `hi`. "
            "Fix the bug without changing the function signature."),
    workspace=[FileBlob("stats.py", STATS_BUG)],
    reference_solution=[FileBlob("stats.py", STATS_REF)],
    tests=m.TestSpec(framework="pytest", files=[FileBlob("tests/test_stats.py", STATS_TESTS)],
                     command=list(PYTEST_CMD), timeout_s=60),
    tags=["off-by-one", "comparison", "golden"],
    source={"generator": "golden-fixture", "license": "MIT", "author": "forgebench-tests"},
    metadata=golden(expected_mutation="strong"),
)

# ------------------------------------------------------------------ feature
SLUG_STUB = '''def slugify(text):
    """Convert text into a URL slug.

    - lowercase everything
    - every run of non-alphanumeric characters becomes a single "-"
    - no leading or trailing "-"

    >>> slugify("Hello, World!")
    'hello-world'
    """
    raise NotImplementedError
'''
SLUG_REF = '''def slugify(text):
    """Convert text into a URL slug.

    - lowercase everything
    - every run of non-alphanumeric characters becomes a single "-"
    - no leading or trailing "-"

    >>> slugify("Hello, World!")
    'hello-world'
    """
    out = []
    prev_dash = False
    for ch in text.lower():
        if ch.isalnum():
            out.append(ch)
            prev_dash = False
        elif not prev_dash:
            out.append("-")
            prev_dash = True
    return "".join(out).strip("-")
'''
SLUG_TESTS = '''from textutils import slugify


def test_simple():
    assert slugify("Hello World") == "hello-world"


def test_punctuation_runs_collapse():
    assert slugify("Hello,   World!!") == "hello-world"


def test_strip_edges():
    assert slugify("  --A--B--  ") == "a-b"


def test_digits_kept():
    assert slugify("Python 3.12 Release") == "python-3-12-release"


def test_empty():
    assert slugify("") == ""


def test_only_symbols():
    assert slugify("!!!") == ""
'''

feature_valid = Task(
    task_id=tid(Origin.SYNTHETIC, "golden-feature-valid"),
    kind=TaskKind.FEATURE, language=Language.PYTHON, origin=Origin.SYNTHETIC,
    title="Implement slugify",
    prompt="Implement `slugify(text)` in `textutils.py` so that it follows its docstring.",
    workspace=[FileBlob("textutils.py", SLUG_STUB)],
    reference_solution=[FileBlob("textutils.py", SLUG_REF)],
    tests=m.TestSpec(framework="pytest", files=[FileBlob("tests/test_textutils.py", SLUG_TESTS)],
                     command=list(PYTEST_CMD), timeout_s=60),
    tags=["string", "feature", "golden"],
    source={"generator": "golden-fixture", "license": "MIT", "author": "forgebench-tests"},
    metadata=golden(expected_mutation="strong"),
)

# ------------------------------------------------------ invalid: original passes
invalid_original_passes = Task(
    task_id=tid(Origin.SYNTHETIC, "golden-invalid-original-passes"),
    kind=TaskKind.BUG_FIX, language=Language.PYTHON, origin=Origin.SYNTHETIC,
    title="(INVALID) count_in_range with no bug",
    prompt="Fix the bug in `count_in_range` in `stats.py`.",
    workspace=[FileBlob("stats.py", STATS_REF)],          # already correct
    reference_solution=[FileBlob("stats.py", STATS_REF)],
    tests=m.TestSpec(framework="pytest", files=[FileBlob("tests/test_stats.py", STATS_TESTS)],
                     command=list(PYTEST_CMD), timeout_s=60),
    tags=["golden", "invalid"],
    source={"generator": "golden-fixture", "license": "MIT", "author": "forgebench-tests"},
    metadata=golden(expected_original_fails=False, expected_valid=False),
)

# ------------------------------------------------------------------ flaky
ADD_REF = '''def add(a, b):
    """Return a + b."""
    return a + b
'''
ADD_BUG = ADD_REF.replace("return a + b", "return a - b")
FLAKY_TESTS = '''import random

from calc import add


def test_add():
    assert add(2, 3) == 5


def test_coin_flip():
    # Deliberately nondeterministic: passes in roughly half of all runs.
    assert random.SystemRandom().random() < 0.5
'''

flaky = Task(
    task_id=tid(Origin.SYNTHETIC, "golden-flaky"),
    kind=TaskKind.BUG_FIX, language=Language.PYTHON, origin=Origin.SYNTHETIC,
    title="(INVALID) add() with a flaky hidden test",
    prompt="Fix `add(a, b)` in `calc.py` so it returns the sum.",
    workspace=[FileBlob("calc.py", ADD_BUG)],
    reference_solution=[FileBlob("calc.py", ADD_REF)],
    tests=m.TestSpec(framework="pytest", files=[FileBlob("tests/test_calc.py", FLAKY_TESTS)],
                     command=list(PYTEST_CMD), timeout_s=60),
    tags=["golden", "invalid", "flaky"],
    source={"generator": "golden-fixture", "license": "MIT", "author": "forgebench-tests"},
    metadata=golden(expected_flaky=True, expected_valid=False,
                    notes="reference passes ~50% of runs; detection is probabilistic with a real runner"),
)

# ------------------------------------------------------------------ weak tests
LEAP_REF = '''def is_leap(year):
    """Gregorian leap year: divisible by 4, except centuries unless divisible by 400."""
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
'''
LEAP_BUG = '''def is_leap(year):
    """Gregorian leap year: divisible by 4, except centuries unless divisible by 400."""
    return year % 4 == 0
'''
LEAP_TESTS = '''from calendar_utils import is_leap


def test_century_is_not_leap():
    # The only hidden test: deliberately weak, many mutants survive.
    assert not is_leap(1900)
'''

weak_tests = Task(
    task_id=tid(Origin.SYNTHETIC, "golden-weak-tests"),
    kind=TaskKind.BUG_FIX, language=Language.PYTHON, origin=Origin.SYNTHETIC,
    title="Fix century rule in is_leap (weak tests)",
    prompt="`is_leap(year)` in `calendar_utils.py` ignores the century rule. Fix it.",
    workspace=[FileBlob("calendar_utils.py", LEAP_BUG)],
    reference_solution=[FileBlob("calendar_utils.py", LEAP_REF)],
    tests=m.TestSpec(framework="pytest", files=[FileBlob("tests/test_calendar_utils.py", LEAP_TESTS)],
                     command=list(PYTEST_CMD), timeout_s=60),
    tags=["golden", "weak-tests", "boolean-logic"],
    source={"generator": "golden-fixture", "license": "MIT", "author": "forgebench-tests"},
    metadata=golden(expected_mutation="weak"),
)

# ------------------------------------------------------------------ JavaScript
JS_REF = '''function lastIndexOf(arr, x) {
  for (let i = arr.length - 1; i >= 0; i--) {
    if (arr[i] === x) return i;
  }
  return -1;
}

module.exports = { lastIndexOf };
'''
JS_BUG = JS_REF.replace("i >= 0", "i > 0")
JS_TESTS = '''const test = require('node:test');
const assert = require('node:assert');
const { lastIndexOf } = require('./arrayutils');

test('finds the last occurrence', () => {
  assert.strictEqual(lastIndexOf([1, 2, 1], 1), 2);
});

test('finds an element at index 0', () => {
  assert.strictEqual(lastIndexOf([7, 8, 9], 7), 0);
});

test('returns -1 when missing', () => {
  assert.strictEqual(lastIndexOf([1, 2], 5), -1);
});
'''

js_bugfix_valid = Task(
    task_id=tid(Origin.SYNTHETIC, "golden-js-bugfix-valid"),
    kind=TaskKind.BUG_FIX, language=Language.JAVASCRIPT, origin=Origin.SYNTHETIC,
    title="Fix lastIndexOf missing index 0",
    prompt="`lastIndexOf(arr, x)` in `arrayutils.js` never finds an element at index 0. Fix it.",
    workspace=[FileBlob("arrayutils.js", JS_BUG)],
    reference_solution=[FileBlob("arrayutils.js", JS_REF)],
    tests=m.TestSpec(framework="node:test", files=[FileBlob("arrayutils.test.js", JS_TESTS)],
                     command=["node", "--test"], timeout_s=60),
    tags=["golden", "off-by-one", "javascript"],
    source={"generator": "golden-fixture", "license": "MIT", "author": "forgebench-tests"},
    metadata=golden(expected_mutation="strong"),
)

FIXTURES = {
    "bugfix_valid": bugfix_valid,
    "feature_valid": feature_valid,
    "invalid_original_passes": invalid_original_passes,
    "flaky": flaky,
    "weak_tests": weak_tests,
    "js_bugfix_valid": js_bugfix_valid,
}


def main() -> None:
    for name, task in FIXTURES.items():
        path = HERE / f"{name}.json"
        path.write_text(json.dumps(task.to_dict(), indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"wrote {path.relative_to(ROOT)}  ({task.task_id})")


if __name__ == "__main__":
    main()
