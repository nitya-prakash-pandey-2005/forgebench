"""Tests for the shared bug-operator library (forgebench.generators.bug_ops, owner F2).

Covers: every operator produces parseable, behaviour-changing code on a corpus that
exercises it; deterministic candidate order; ``inject_bug`` with rng / exclude_tags /
function filter; ``inverse_candidates`` repairs injected bugs; the JavaScript path
(syntax-checked and executed with Node when it is installed).
"""
from __future__ import annotations

import ast
import copy
import json
import random
import shutil
import subprocess
import sys
from collections import defaultdict
from typing import Any, Dict, List, Tuple

import pytest

from forgebench.generators import bug_ops
from forgebench.generators.bug_ops import (
    OPERATOR_INFO,
    OPERATORS,
    TAGS,
    Injection,
    candidate_injections,
    inject_bug,
    inverse_candidates,
)

# --------------------------------------------------------------------------- corpus

PY_CORPUS = '''\
import math


def count_in_range(values, lo, hi):
    """Count values with lo <= v < hi."""
    count = 0
    for v in values:
        if lo <= v < hi:
            count += 1
    return count


def at_least(values, threshold):
    return [v for v in values if v >= threshold]


def strictly_above(values, threshold):
    return [v for v in values if v > threshold]


def at_most(values, threshold):
    return [v for v in values if v <= threshold]


def long_words(words):
    out = []
    for w in words:
        if len(w) > 3:
            out.append(w)
    return out


def pairwise_gaps(xs):
    gaps = []
    for i in range(len(xs) - 1):
        gaps.append(xs[i + 1] - xs[i])
    return gaps


def preview(text, n):
    return text[:n]


def index_of(items, target):
    for i in range(len(items)):
        if items[i] == target:
            return i
    return -1


def clamp(x, lo, hi):
    return max(lo, min(x, hi))


def top_scores(scores, k):
    return sorted(scores, reverse=True)[:k]


def by_length(words):
    return sorted(words, key=len)


def line_total(price, qty, fee):
    return price * qty + fee


def unit_price(total, qty):
    return total / qty


def nearest_int(x):
    return round(x)


def pages_needed(items, per_page):
    return math.ceil(items / per_page)


def distance(a, b):
    return abs(a - b)


def average_floor(total, n):
    return total // n


def both_positive(a, b):
    if a > 0 and b > 0:
        return True
    return False


def has_key(d, k):
    if k in d:
        return "yes"
    return "no"


def contains(items, target):
    found = False
    for item in items:
        if item == target:
            found = True
    return found


def describe_name(first, last):
    full = first + " " + last
    initials = first[:1] + last[:1]
    return full + " (" + initials + ")"


def split_pay(amount, parts):
    q, r = divmod(amount, parts)
    return [q + 1] * r + [q] * (parts - r)


def cached_square(x, cache):
    if x in cache:
        return cache[x]
    cache[x] = x * x
    return x * x


def safe_len(x):
    if x is None:
        return 0
    return len(x)


def first_word_len(text):
    if not text:
        return 0
    return len(text.split()[0])


def stock_of(inventory, sku):
    return inventory.get(sku, 0)


def append_tag(tag, tags=None):
    if tags is None:
        tags = []
    tags.append(tag)
    return tags


def max_and_min(values):
    hi = values[0]
    lo = values[0]
    for v in values:
        if v > hi:
            hi = v
        if v < lo:
            lo = v
    return hi


def total_cost(prices):
    total = 0
    for p in prices:
        total += p
    return total


def normalise(text):
    return text.strip().lower()


def is_command(text):
    return text.startswith("/")


def words(text):
    return text.split()


def last_item(items):
    return items[-1]


def sum_from_second(xs):
    total = 0
    for i in range(1, len(xs)):
        total += xs[i]
    return total


def every_other(xs):
    out = []
    for i in range(0, len(xs), 2):
        out.append(xs[i])
    return out


def sum_until_negative(xs):
    total = 0
    for x in xs:
        if x == 0:
            continue
        if x < 0:
            break
        total += x
    return total


def first_even(xs):
    result = None
    for x in xs:
        if x % 2 == 0:
            result = x
            break
    return result


def sum_positive(xs):
    total = 0
    for x in xs:
        if x > 0:
            total += x
    return total


def checked_sqrt(x):
    if x < 0:
        raise ValueError("negative")
    return x ** 0.5


def lookup(d, key):
    try:
        return d[key]
    except KeyError:
        raise ValueError("missing " + str(key))


def is_blank(value):
    if value is not None and value.strip() == "":
        return True
    return False


def keep_listed(items, allowed):
    return [i for i in items if i not in allowed]
'''

# function -> list of argument tuples (called in order on ONE module instance, so
# shared-state bugs such as a mutable default argument show up on later calls)
PY_INPUTS: Dict[str, List[Tuple[Any, ...]]] = {
    "count_in_range": [([1, 2, 3, 4, 5], 2, 4), ([5, 5], 1, 5), ([0, 9], 0, 9), ([], 0, 1)],
    "at_least": [([1, 2, 3, 4], 3), ([5], 5), ([0, -1], 0)],
    "strictly_above": [([1, 2, 3, 4], 3), ([5], 5), ([7, 8], 1)],
    "at_most": [([1, 2, 3, 4], 3), ([5], 5)],
    "long_words": [(["a", "abc", "abcd", "hello"],), (["four", "xyz", "q"],)],
    "pairwise_gaps": [([1, 4, 9, 16],), ([2, 2],), ([5],)],
    "preview": [("hello world", 5), ("abc", 2), ("", 3)],
    "index_of": [([3, 4, 5], 5), ([3, 4, 5], 3), ([1], 9)],
    "clamp": [(5, 0, 10), (-3, 0, 10), (42, 0, 10)],
    "top_scores": [([3, 9, 1, 7], 2), ([5, 6], 1)],
    "by_length": [(["zz", "a", "ccc"],), (["zz", "y"],)],
    "line_total": [(2.5, 4, 1.0), (10, 3, 2)],
    "unit_price": [(12, 4), (9, 3), (10, 4)],
    "nearest_int": [(2.4,), (2.6,), (-1.7,)],
    "pages_needed": [(10, 3), (9, 3), (1, 5)],
    "distance": [(3, 7), (7, 3), (-2, 2)],
    "average_floor": [(7, 2), (9, 4), (-7, 2)],
    "both_positive": [(1, 2), (1, -2), (-1, 2), (0, 0)],
    "has_key": [({"a": 1}, "a"), ({"a": 1}, "b")],
    "contains": [([1, 2, 3], 2), ([1, 2, 3], 9), ([], 1)],
    "describe_name": [("Ada", "Lovelace"), ("Alan", "Turing")],
    "split_pay": [(10, 3), (7, 2), (3, 5)],
    "cached_square": [(3, {}), (4, {4: 99}), (5, {5: 1})],
    "safe_len": [(None,), ("abc",), ([1, 2],)],
    "first_word_len": [("", ), ("hello big world",), ("  hi there",)],
    "stock_of": [({"a": 3}, "a"), ({"a": 3}, "b")],
    "append_tag": [("x",), ("y",), ("z", ["w"])],
    "max_and_min": [([3, 9, 1],), ([5],), ([-2, -8, -1],)],
    "total_cost": [([1, 2, 3],), ([10],), ([],)],
    "normalise": [("  Hello ",), ("ABC",), ("x  ",)],
    "is_command": [("/start",), ("start/",), ("",)],
    "words": [("a  b\tc",), ("one two",), ("",)],
    "last_item": [([1, 2, 3],), (["x"],)],
    "sum_from_second": [([10, 1, 2],), ([5],), ([1, 2, 3, 4],)],
    "every_other": [([1, 2, 3, 4, 5],), ([9],), ([1, 2],)],
    "sum_until_negative": [([1, 0, 2, -1, 5],), ([3, 4],), ([0, 0, 1],)],
    "first_even": [([1, 3, 4, 6],), ([1, 3],), ([2],)],
    "sum_positive": [([1, -2, 3],), ([-1, -1],), ([5, 5],)],
    "checked_sqrt": [(4,), (-1,), (0,)],
    "lookup": [({"a": 1}, "a"), ({"a": 1}, "z")],
    "is_blank": [(None,), ("  ",), ("x",), ("",)],
    "keep_listed": [([1, 2, 3], {2}), (["a", "b"], {"a", "b"})],
}

PY_FUNCS = sorted(PY_INPUTS)

# ------------------------------------------------------------------ python harness


class _Budget(BaseException):
    """Raised by the tracer when a call runs too long (e.g. an injected endless loop)."""


def _limited(fn, *args, budget: int = 20000):
    steps = [0]

    def tracer(frame, event, arg):
        steps[0] += 1
        if steps[0] > budget:
            raise _Budget()
        return tracer

    old = sys.gettrace()
    sys.settrace(tracer)
    try:
        return fn(*args)
    finally:
        sys.settrace(old)


def _behaviour(source: str, funcs=None) -> Dict[str, List[str]]:
    """Execute ``source`` and record repr(result) / exception type for every input."""
    ns: Dict[str, Any] = {"__name__": "corpus_mod"}
    exec(compile(source, "corpus_mod.py", "exec"), ns)
    out: Dict[str, List[str]] = {}
    for name in funcs or PY_FUNCS:
        rows = []
        for args in PY_INPUTS.get(name, []):
            try:
                rows.append("ok:" + repr(_limited(ns[name], *copy.deepcopy(args))))
            except _Budget:
                rows.append("budget")
            except Exception as exc:  # noqa: BLE001 - behaviour includes the exception type
                rows.append("exc:" + type(exc).__name__)
        out[name] = rows
    return out


@pytest.fixture(scope="module")
def py_cands() -> List[Injection]:
    return candidate_injections(PY_CORPUS)


@pytest.fixture(scope="module")
def py_baseline() -> Dict[str, List[str]]:
    return _behaviour(PY_CORPUS)


def _changes_behaviour(inj: Injection, baseline: Dict[str, List[str]]) -> bool:
    fn = (inj.function or "").split(".")[-1]
    funcs = [fn] if fn in PY_INPUTS else PY_FUNCS
    after = _behaviour(inj.source, funcs)
    return any(after[f] != baseline[f] for f in funcs)


# ------------------------------------------------------------------ api surface


def test_operator_table_is_consistent():
    assert set(OPERATORS) == set(OPERATOR_INFO)
    for name, tag in OPERATORS.items():
        assert tag in TAGS, name
        info = OPERATOR_INFO[name]
        assert info["tag"] == tag
        assert set(info["languages"]) <= {"python", "javascript"} and "python" in info["languages"]
        assert info["pattern"] and info["summary"]
    assert set(TAGS) == set(OPERATORS.values()), "every bug family has at least one operator"


def test_unknown_operator_and_language_rejected():
    with pytest.raises(ValueError):
        candidate_injections(PY_CORPUS, operators=["no_such_operator"])
    with pytest.raises(ValueError):
        candidate_injections(PY_CORPUS, language="cobol")


def test_unparseable_source_gives_no_candidates():
    assert candidate_injections("def broken(:\n    pass\n") == []
    assert inject_bug("def broken(:\n", random.Random(0)) is None
    assert inverse_candidates("def broken(:\n") == []


def test_module_level_code_is_never_mutated():
    src = 'X = 1 + 2\nif X > 2:\n    Y = [1, 2][0]\n\n\ndef f(a):\n    """Doc with < and + in it."""\n    return a + 1\n'
    cands = candidate_injections(src)
    assert cands
    for c in cands:
        assert c.function == "f"
        assert c.source.splitlines()[:3] == src.splitlines()[:3]
        assert '"""Doc with < and + in it."""' in c.source


# ------------------------------------------------------------------ python operators


def test_every_python_operator_fires_on_corpus(py_cands):
    seen = {c.operator for c in py_cands}
    py_ops = {n for n, i in OPERATOR_INFO.items() if "python" in i["languages"]}
    assert py_ops - seen == set(), f"operators without a site in the corpus: {sorted(py_ops - seen)}"


def test_python_candidates_parse_differ_and_carry_metadata(py_cands):
    orig_dump = ast.dump(ast.parse(PY_CORPUS))
    sources = set()
    lines = PY_CORPUS.splitlines()
    for c in py_cands:
        tree = ast.parse(c.source)  # syntactically valid
        compile(tree, "m.py", "exec")
        assert ast.dump(tree) != orig_dump, c
        assert c.source not in sources, "duplicates are removed"
        sources.add(c.source)
        assert OPERATORS[c.operator] == c.tag
        assert c.language == "python"
        assert 1 <= c.lineno <= len(lines)
        assert c.function and c.function in PY_INPUTS
        assert c.description and c.original_snippet != c.mutated_snippet
        assert c.pattern == OPERATOR_INFO[c.operator]["pattern"]
        assert "source" not in c.meta() and c.meta()["operator"] == c.operator


def test_every_python_operator_changes_behaviour(py_cands, py_baseline):
    by_op: Dict[str, List[Injection]] = defaultdict(list)
    for c in py_cands:
        by_op[c.operator].append(c)
    changed_total = 0
    missing = []
    for op, cands in sorted(by_op.items()):
        flags = [_changes_behaviour(c, py_baseline) for c in cands]
        changed_total += sum(flags)
        if not any(flags):
            missing.append(op)
    assert missing == [], f"operators whose mutants never change behaviour: {missing}"
    # equivalent mutants exist, but they must be the exception
    assert changed_total / len(py_cands) >= 0.85, (changed_total, len(py_cands))


def test_candidate_order_is_deterministic_and_positional(py_cands):
    again = candidate_injections(PY_CORPUS)
    assert [c.source for c in again] == [c.source for c in py_cands]
    linenos = [c.lineno for c in py_cands]
    assert linenos == sorted(linenos), "ordered by source position"


def test_operator_and_function_filters(py_cands):
    only = candidate_injections(PY_CORPUS, operators=["eq_ne_swap", "min_max_swap"])
    assert only and {c.operator for c in only} == {"eq_ne_swap", "min_max_swap"}
    assert [c.source for c in only] == [c.source for c in py_cands if c.operator in ("eq_ne_swap", "min_max_swap")]
    single = candidate_injections(PY_CORPUS, operators="eq_ne_swap")
    assert {c.operator for c in single} == {"eq_ne_swap"}
    clamp = candidate_injections(PY_CORPUS, function="clamp")
    assert clamp and {c.function for c in clamp} == {"clamp"}
    assert candidate_injections(PY_CORPUS, function="no_such_function") == []


def test_methods_are_addressable_by_class_qualified_name():
    src = ("class Cart:\n    def __init__(self):\n        self.items = []\n\n"
           "    def total(self):\n        s = 0\n        for p in self.items:\n            s += p\n        return s\n")
    cands = candidate_injections(src, function="Cart.total")
    assert cands and all(c.function == "Cart.total" for c in cands)
    assert {c.function for c in candidate_injections(src, function="total")} == {"Cart.total"}


def test_inject_bug_is_seeded_and_respects_filters():
    a = [inject_bug(PY_CORPUS, random.Random(s)) for s in range(12)]
    b = [inject_bug(PY_CORPUS, random.Random(s)) for s in range(12)]
    assert [x.source for x in a] == [x.source for x in b]
    assert len({x.operator for x in a}) >= 5, "operator-first sampling spreads over operators"
    for s in range(10):
        inj = inject_bug(PY_CORPUS, random.Random(s), exclude_tags=("boundary", "logic", "arithmetic"))
        assert inj is not None and inj.tag not in ("boundary", "logic", "arithmetic")
        inj = inject_bug(PY_CORPUS, random.Random(s), function="split_pay")
        assert inj is not None and inj.function == "split_pay"
        inj = inject_bug(PY_CORPUS, random.Random(s), operators=["string_method_swap"])
        assert inj is not None and inj.operator == "string_method_swap"
    assert inject_bug(PY_CORPUS, random.Random(0), exclude_tags=TAGS) is None
    assert inject_bug("def f():\n    pass\n", random.Random(0)) is None


SELF_INVERSE = {
    "boundary_lt_to_le", "boundary_le_to_lt", "boundary_gt_to_ge", "boundary_ge_to_gt", "comparison_flip",
    "eq_ne_swap", "min_max_swap", "sorted_reverse_toggle", "arith_add_sub_swap", "arith_mul_div_swap",
    "floor_true_div_swap", "negate_condition", "and_or_swap", "membership_negate", "bool_literal_flip",
    "none_check_negate", "swap_call_args", "string_method_swap", "continue_break_swap", "return_in_loop",
    "mutable_default_arg", "split_whitespace_arg", "augassign_to_assign", "rounding_swap",
}


def test_inverse_candidates_repair_injected_bugs(py_cands):
    repaired = attempted = 0
    by_op: Dict[str, bool] = {}
    for c in py_cands:
        if c.operator not in SELF_INVERSE:
            continue
        attempted += 1
        fixes = inverse_candidates(c.source, function=c.function)
        assert all(isinstance(d, str) and isinstance(s, str) for d, s in fixes)
        ok = any(s == PY_CORPUS for _, s in fixes)
        repaired += ok
        by_op[c.operator] = by_op.get(c.operator, False) or ok
    assert attempted > 30
    assert [op for op, ok in by_op.items() if not ok] == []
    assert repaired / attempted >= 0.9, (repaired, attempted)


def test_inverse_candidates_cover_numeric_bugs_via_neighbourhood(py_cands):
    numeric = [c for c in py_cands if c.operator in ("constant_off_by_one", "range_end_off_by_one",
                                                      "slice_bound_off_by_one", "wrong_index",
                                                      "loop_start_off_by_one", "accumulator_init")]
    assert numeric
    hits = sum(any(s == PY_CORPUS for _, s in inverse_candidates(c.source, function=c.function)) for c in numeric)
    assert hits / len(numeric) >= 0.5, (hits, len(numeric))


def test_inverse_candidates_repair_a_set_of_bugs_one_at_a_time(py_cands):
    """Two bugs in different functions: repairing greedily (pick the fix that restores
    behaviour of the affected function) gets back to the original source."""
    pool = [c for c in py_cands if c.operator in SELF_INVERSE]
    first = next(c for c in pool if c.function == "clamp")
    second_pool = [c for c in candidate_injections(first.source, function="count_in_range")
                   if c.operator in SELF_INVERSE]
    assert second_pool
    double = second_pool[0].source
    current = double
    for _ in range(2):
        fixes = inverse_candidates(current)
        nxt = [s for _, s in fixes if _diff_lines(s, PY_CORPUS) < _diff_lines(current, PY_CORPUS)]
        assert nxt, "some single-edit repair moves closer to the original"
        current = nxt[0]
    assert current == PY_CORPUS


def _diff_lines(a: str, b: str) -> int:
    la, lb = a.splitlines(), b.splitlines()
    return sum(1 for x, y in zip(la, lb) if x != y) + abs(len(la) - len(lb))


def test_injection_snippets_locate_the_change(py_cands):
    for c in py_cands[:60]:
        if not c.mutated_snippet:
            continue
        assert c.mutated_snippet in c.source
        assert c.original_snippet in PY_CORPUS


# ------------------------------------------------------------------ javascript

JS_CORPUS = r"""'use strict';

function countInRange(values, lo, hi) {
  let count = 0;
  for (const v of values) {
    if (lo <= v && v < hi) {
      count += 1;
    }
  }
  return count;
}

function atLeast(values, t) {
  return values.filter((v) => v >= t);
}

function above(values, t) {
  return values.filter((v) => v > t);
}

function longWords(words) {
  const out = [];
  for (let i = 0; i < words.length; i++) {
    if (words[i].length > 3) out.push(words[i]);
  }
  return out;
}

function preview(text, n) {
  return text.slice(0, n);
}

function indexOf(items, target) {
  for (let i = 0; i < items.length; i++) {
    if (items[i] === target) return i;
  }
  return -1;
}

function clamp(x, lo, hi) {
  return Math.max(lo, Math.min(x, hi));
}

function topScores(scores, k) {
  return [...scores].sort((a, b) => b - a).slice(0, k);
}

function lineTotal(price, qty, fee) {
  return price * qty + fee;
}

function pagesNeeded(items, perPage) {
  return Math.ceil(items / perPage);
}

function halfFloor(n) {
  return Math.floor(n / 2);
}

function bothPositive(a, b) {
  if (a > 0 && b > 0) {
    return true;
  }
  return false;
}

function contains(items, target) {
  let found = false;
  for (const item of items) {
    if (item === target) {
      found = true;
    }
  }
  return found;
}

function safeLen(x) {
  if (x === null || x === undefined) return 0;
  return x.length;
}

function stockOf(inventory, sku) {
  return inventory[sku] ?? 0;
}

function total(prices) {
  let sum = 0;
  for (const p of prices) {
    sum += p;
  }
  return sum;
}

function normalise(text) {
  return text.trim().toLowerCase();
}

function lastItem(items) {
  return items[items.length - 1];
}

function sumFromSecond(xs) {
  let s = 0;
  for (let i = 1; i < xs.length; i++) {
    s += xs[i];
  }
  return s;
}

function sumUntilNegative(xs) {
  let s = 0;
  for (const x of xs) {
    if (x === 0) continue;
    if (x < 0) break;
    s += x;
  }
  return s;
}

function checkedSqrt(x) {
  if (x < 0) {
    throw new RangeError('negative');
  }
  return Math.sqrt(x);
}

function parseOr(text) {
  try {
    return JSON.parse(text);
  } catch (err) {
    throw new SyntaxError('bad json: ' + text);
  }
}

function describeName(first, last) {
  const full = first + ' ' + last;
  const initials = first.slice(0, 1) + last.slice(0, 1);
  return full + ' (' + initials + ')';
}

function byName(people) {
  return [...people].sort((a, b) => a.name.localeCompare(b.name)).map((p) => p.name);
}

function firstItem(items) {
  if (items.length === 0) return null;
  return items[0];
}

function power(base, exp) {
  return Math.pow(base, exp);
}

function isCommand(text) {
  return text.startsWith('/');
}

function roundPrice(x) {
  return Math.round(x * 100) / 100;
}

function hasItems(items) {
  if (items.length) {
    return 'some';
  }
  return 'none';
}

function discounted(price, discount) {
  const cut = price * discount;
  return price - cut;
}

function spanLength(lo, hi) {
  return hi - lo;
}

function spanOf(a, b) {
  return spanLength(a, b);
}

module.exports = {
  countInRange, atLeast, above, longWords, preview, indexOf, clamp, topScores, lineTotal,
  pagesNeeded, halfFloor, bothPositive, contains, safeLen, stockOf, total, normalise, lastItem,
  sumFromSecond, sumUntilNegative, checkedSqrt, parseOr, describeName, byName, firstItem, power,
  isCommand, roundPrice, hasItems, discounted, spanLength, spanOf,
};
"""

JS_INPUTS: Dict[str, List[List[Any]]] = {
    "countInRange": [[[1, 2, 3, 4, 5], 2, 4], [[5, 5], 1, 5], [[0, 9], 0, 9]],
    "atLeast": [[[1, 2, 3, 4], 3], [[5], 5]],
    "above": [[[1, 2, 3, 4], 3], [[5], 5]],
    "longWords": [[["a", "abc", "abcd", "hello"]]],
    "preview": [["hello world", 5], ["abc", 2]],
    "indexOf": [[[3, 4, 5], 5], [[3, 4, 5], 3], [[1], 9]],
    "clamp": [[5, 0, 10], [-3, 0, 10], [42, 0, 10]],
    "topScores": [[[3, 9, 1, 7], 2], [[5, 6], 1]],
    "lineTotal": [[2.5, 4, 1.0], [10, 3, 2]],
    "pagesNeeded": [[10, 3], [9, 3], [1, 5]],
    "halfFloor": [[7], [8], [-3]],
    "bothPositive": [[1, 2], [1, -2], [-1, 2]],
    "contains": [[[1, 2, 3], 2], [[1, 2, 3], 9]],
    "safeLen": [[None], ["abc"]],
    "stockOf": [[{"a": 3}, "a"], [{"a": 3}, "b"], [{"a": 0}, "a"]],
    "total": [[[1, 2, 3]], [[10]], [[]]],
    "normalise": [["  Hello "], ["ABC"]],
    "lastItem": [[[1, 2, 3]], [["x"]]],
    "sumFromSecond": [[[10, 1, 2]], [[1, 2, 3, 4]]],
    "sumUntilNegative": [[[1, 0, 2, -1, 5]], [[3, 4]]],
    "checkedSqrt": [[4], [-1], [0]],
    "parseOr": [["[1]"], ["{oops"]],
    "describeName": [["Ada", "Lovelace"]],
    "byName": [[[{"name": "b"}, {"name": "a"}, {"name": "c"}]]],
    "firstItem": [[[]], [[4, 5]]],
    "power": [[2, 3], [3, 2]],
    "isCommand": [["/start"], ["start/"]],
    "roundPrice": [[1.005], [2.345], [10]],
    "hasItems": [[[]], [[1]]],
    "discounted": [[100, 0.25], [80, 0.5]],
    "spanLength": [[2, 9], [5, 5]],
    "spanOf": [[2, 9], [1, 4]],
}

NODE = shutil.which("node")

_JS_RUNNER = r"""
const vm = require('vm');
const util = require('util');
const data = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const out = [];
for (const src of data.sources) {
  const row = {ok: true, results: {}};
  try {
    new vm.Script(src);  // syntax check
  } catch (e) {
    row.ok = false; row.error = String(e); out.push(row); continue;
  }
  const ctx = vm.createContext({module: {exports: {}}});
  try {
    vm.runInContext(src, ctx, {timeout: 1000});
  } catch (e) {
    row.ok = false; row.error = String(e); out.push(row); continue;
  }
  const mod = ctx.module.exports;
  for (const [name, inputs] of Object.entries(data.inputs)) {
    row.results[name] = inputs.map((args) => {
      ctx.__args = JSON.parse(JSON.stringify(args));
      ctx.__fn = mod[name];
      try {
        const r = vm.runInContext('__fn(...__args)', ctx, {timeout: 500});
        return 'ok:' + util.inspect(r, {depth: 4});
      } catch (e) {
        return 'exc:' + (e && e.name ? e.name : String(e));
      }
    });
  }
  out.push(row);
}
process.stdout.write(JSON.stringify(out));
"""


def _run_js(sources: List[str]) -> List[Dict[str, Any]]:
    payload = json.dumps({"sources": sources, "inputs": JS_INPUTS})
    proc = subprocess.run([NODE, "-e", _JS_RUNNER], input=payload, capture_output=True, text=True,
                          timeout=120, encoding="utf-8")
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


@pytest.fixture(scope="module")
def js_cands() -> List[Injection]:
    return candidate_injections(JS_CORPUS, language="javascript")


def test_every_javascript_operator_fires_on_corpus(js_cands):
    seen = {c.operator for c in js_cands}
    js_ops = {n for n, i in OPERATOR_INFO.items() if "javascript" in i["languages"]}
    assert js_ops - seen == set(), f"JS operators without a site in the corpus: {sorted(js_ops - seen)}"
    for c in js_cands:
        assert c.language == "javascript" and OPERATORS[c.operator] == c.tag
        assert c.source != JS_CORPUS and c.function


def test_javascript_order_and_filters_are_deterministic(js_cands):
    again = candidate_injections(JS_CORPUS, language="js")
    assert [c.source for c in again] == [c.source for c in js_cands]
    assert [c.lineno for c in js_cands] == sorted(c.lineno for c in js_cands)
    only = candidate_injections(JS_CORPUS, language="javascript", function="clamp")
    assert only and {c.function for c in only} == {"clamp"}
    a = inject_bug(JS_CORPUS, random.Random(3), language="javascript", exclude_tags=("boundary",))
    b = inject_bug(JS_CORPUS, random.Random(3), language="javascript", exclude_tags=("boundary",))
    assert a == b and a.tag != "boundary"


def test_javascript_comments_strings_and_regex_untouched():
    src = ("// a < b + 1 in a comment\nfunction f(s) {\n  const re = /a+b<c/g;\n"
           "  const t = 'x < y + 1';\n  return s.replace(re, '') + t.length + 1;\n}\nmodule.exports = { f };\n")
    cands = candidate_injections(src, language="javascript")
    assert cands
    for c in cands:
        assert "// a < b + 1 in a comment" in c.source
        assert "/a+b<c/g" in c.source and "'x < y + 1'" in c.source


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_javascript_candidates_are_valid_and_change_behaviour(js_cands):
    rows = _run_js([JS_CORPUS] + [c.source for c in js_cands])
    base, rest = rows[0], rows[1:]
    assert base["ok"], base.get("error")
    by_op: Dict[str, bool] = defaultdict(bool)
    changed = 0
    for c, row in zip(js_cands, rest):
        assert row["ok"], (c.operator, c.description, row.get("error"))
        fn = c.function.split(".")[-1]
        names = [fn] if fn in JS_INPUTS else list(JS_INPUTS)
        diff = any(row["results"][n] != base["results"][n] for n in names)
        changed += diff
        by_op[c.operator] |= diff
    assert [op for op, ok in by_op.items() if not ok] == []
    assert changed / len(js_cands) >= 0.8, (changed, len(js_cands))


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_javascript_inverse_candidates_repair(js_cands):
    inv = [c for c in js_cands if c.operator in SELF_INVERSE]
    assert inv
    ok = sum(any(s == JS_CORPUS for _, s in inverse_candidates(c.source, language="javascript", function=c.function))
             for c in inv)
    assert ok / len(inv) >= 0.9, (ok, len(inv))


def test_python_tracer_budget_guard_works():
    src = "def spin():\n    while True:\n        pass\n"
    ns: Dict[str, Any] = {}
    exec(src, ns)
    with pytest.raises(_Budget):
        _limited(ns["spin"], budget=500)


def test_public_api_exports():
    for name in bug_ops.__all__:
        assert hasattr(bug_ops, name)
