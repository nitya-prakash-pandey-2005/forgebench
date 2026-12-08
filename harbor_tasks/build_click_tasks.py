"""ForgeBench -> Harbor 0.25 task factory for pallets/click (Innodata Track 1 submission format).

Reads a local clone of pallets/click at a fixed release commit and writes five feature-development task packages
(instruction.md, solution/, tests/ with fail_to_pass.json + pass_to_pass.json, environment/Dockerfile, task.toml).
Each feature is applied to a scratch copy of the repository, the reference patch is produced with `git diff`, and the
package is validated locally before it is written: the feature tests must FAIL on the base commit and PASS with the
reference patch, and the repository's own test suite must stay green (the Harbor nop/oracle matrix, run locally).

usage:  python harbor_tasks/build_click_tasks.py --repo out/ext/click --out harbor_tasks/click
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

BASE_COMMIT = "cf19179e8e2fd54c601378cec9e0d21bb12b6fb1"  # click 8.5.1 release tag
REPO_URL = "https://github.com/pallets/click"

# ---------------------------------------------------------------- feature specs
# Each feature: new parameter type with its own parsing rules (behaviour, rules and interactions differ per task).
FEATURES = [
    {
        "slug": "duration-param-type",
        "cls": "Duration",
        "title": "Add a `click.Duration` parameter type for human-readable time spans",
        "story": "CLI users want to pass timeouts such as `--timeout 1h30m` instead of raw seconds.",
        "rules": [
            "`click.Duration()` converts strings made of one or more `<integer><unit>` parts into a total number of seconds (`int`). Units: `d` (86400), `h` (3600), `m` (60), `s` (1). Example: `1h30m` -> `5400`, `45s` -> `45`, `2d` -> `172800`.",
            "Parts may appear in any order but each unit at most once (`1h1h` is invalid). Upper-case units are accepted (`10M` -> `600`).",
            "A plain integer string such as `90` is accepted as seconds.",
            "Anything else (empty string, `abc`, `5x`, `-5s`, `1.5h`) fails with a `BadParameter` whose message contains `is not a valid duration`.",
            "An `int` value passes through unchanged. The type's `name` is `duration`.",
        ],
        "impl": '''
class Duration(ParamType):
    """Human-readable time span such as ``1h30m`` converted to whole seconds."""

    name = "duration"
    _UNITS = {"d": 86400, "h": 3600, "m": 60, "s": 1}

    def convert(self, value, param, ctx):
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        import re

        text = str(value).strip()
        if text.isdigit():
            return int(text)
        parts = re.findall(r"(\\d+)([dhmsDHMS])", text)
        if not text or not parts or "".join(n + u for n, u in parts) != text:
            self.fail(f"{value!r} is not a valid duration.", param, ctx)
        seen = set()
        total = 0
        for number, unit in parts:
            unit = unit.lower()
            if unit in seen:
                self.fail(f"{value!r} is not a valid duration.", param, ctx)
            seen.add(unit)
            total += int(number) * self._UNITS[unit]
        return total
''',
        "tests": '''
import click
import pytest
from click.testing import CliRunner


def _run(*args):
    @click.command()
    @click.option("--timeout", type=click.Duration())
    def cli(timeout):
        click.echo(repr(timeout))

    return CliRunner().invoke(cli, list(args))


@pytest.mark.parametrize("raw,seconds", [("1h30m", 5400), ("45s", 45), ("2d", 172800), ("30m1h", 5400), ("10M", 600), ("90", 90)])
def test_valid_durations(raw, seconds):
    r = _run("--timeout", raw)
    assert r.exit_code == 0, r.output
    assert r.output.strip() == str(seconds)


@pytest.mark.parametrize("raw", ["abc", "5x", "-5s", "1.5h", "1h1h", ""])
def test_invalid_durations(raw):
    r = _run("--timeout", raw)
    assert r.exit_code == 2
    assert "is not a valid duration" in r.output


def test_int_passthrough_and_name():
    t = click.Duration()
    assert t.convert(7, None, None) == 7
    assert t.name == "duration"
''',
    },
    {
        "slug": "key-value-param-type",
        "cls": "KeyValue",
        "title": "Add a `click.KeyValue` parameter type for `KEY=VALUE` options",
        "story": "Tools often take repeated `--set key=value` options; today every project re-implements the parsing.",
        "rules": [
            "`click.KeyValue()` converts `KEY=VALUE` into a `(key, value)` tuple of strings, splitting on the first `=` only (`a=b=c` -> `('a', 'b=c')`).",
            "Whitespace around the key is stripped; the value is kept verbatim. An empty value is allowed (`k=` -> `('k', '')`).",
            "A missing `=` or an empty key (`=v`) fails with a `BadParameter` whose message contains `expected KEY=VALUE`.",
            "`click.KeyValue(value_type=int)` converts the value with that type (`n=3` -> `('n', 3)`); a conversion failure is reported for the value.",
            "With `multiple=True` on an option the result is a tuple of pairs, so `dict(...)` works. A tuple value passes through unchanged. The type's `name` is `key=value`.",
        ],
        "impl": '''
class KeyValue(ParamType):
    """``KEY=VALUE`` converted to a ``(key, value)`` tuple; the value can be converted with ``value_type``."""

    name = "key=value"

    def __init__(self, value_type=None):
        self.value_type = convert_type(value_type) if value_type is not None else None

    def convert(self, value, param, ctx):
        if isinstance(value, tuple):
            return value
        text = str(value)
        key, sep, raw = text.partition("=")
        key = key.strip()
        if not sep or not key:
            self.fail(f"{value!r}: expected KEY=VALUE.", param, ctx)
        if self.value_type is not None:
            raw = self.value_type.convert(raw, param, ctx)
        return (key, raw)
''',
        "tests": '''
import click
from click.testing import CliRunner


def _cli(value_type=None):
    @click.command()
    @click.option("--set", "pairs", type=click.KeyValue(value_type), multiple=True)
    def cli(pairs):
        click.echo(repr(dict(pairs)))

    return cli


def test_pairs_and_first_equals_split():
    r = CliRunner().invoke(_cli(), ["--set", "a=1", "--set", " b =x=y", "--set", "empty="])
    assert r.exit_code == 0, r.output
    assert r.output.strip() == repr({"a": "1", "b": "x=y", "empty": ""})


def test_missing_equals_or_key_fails():
    for bad in ["novalue", "=v"]:
        r = CliRunner().invoke(_cli(), ["--set", bad])
        assert r.exit_code == 2
        assert "expected KEY=VALUE" in r.output


def test_value_type_conversion():
    r = CliRunner().invoke(_cli(int), ["--set", "n=3"])
    assert r.exit_code == 0, r.output
    assert r.output.strip() == repr({"n": 3})
    bad = CliRunner().invoke(_cli(int), ["--set", "n=three"])
    assert bad.exit_code == 2


def test_passthrough_and_name():
    t = click.KeyValue()
    assert t.convert(("k", "v"), None, None) == ("k", "v")
    assert t.name == "key=value"
''',
    },
    {
        "slug": "comma-list-param-type",
        "cls": "CommaList",
        "title": "Add a `click.CommaList` parameter type for comma-separated values",
        "story": "Users want `--tags a,b,c` in one option instead of repeating `--tag` three times.",
        "rules": [
            "`click.CommaList()` splits a string on `,` into a tuple of strings, stripping whitespace around each item (`' a, b ,c'` -> `('a', 'b', 'c')`).",
            "Empty items are an error (`a,,b`, `a,`), reported as a `BadParameter` whose message contains `empty item`. An empty string gives an empty tuple.",
            "`click.CommaList(item_type=int)` converts every item (`1,2,3` -> `(1, 2, 3)`); an invalid item fails with the item type's error.",
            "`click.CommaList(unique=True)` rejects duplicates after conversion with a message containing `duplicate item`.",
            "A list or tuple value is converted item by item and returned as a tuple. The type's `name` is `list`.",
        ],
        "impl": '''
class CommaList(ParamType):
    """Comma-separated values converted to a tuple, optionally typed and unique."""

    name = "list"

    def __init__(self, item_type=None, unique=False):
        self.item_type = convert_type(item_type) if item_type is not None else None
        self.unique = unique

    def convert(self, value, param, ctx):
        if isinstance(value, (list, tuple)):
            items = [str(v) if self.item_type is None else v for v in value]
        else:
            text = str(value)
            if text.strip() == "":
                return ()
            items = [part.strip() for part in text.split(",")]
            if any(part == "" for part in items):
                self.fail(f"{value!r} contains an empty item.", param, ctx)
        if self.item_type is not None:
            items = [self.item_type.convert(item, param, ctx) for item in items]
        if self.unique and len(set(items)) != len(items):
            self.fail(f"{value!r} contains a duplicate item.", param, ctx)
        return tuple(items)
''',
        "tests": '''
import click
from click.testing import CliRunner


def _cli(**kw):
    @click.command()
    @click.option("--items", type=click.CommaList(**kw), default="")
    def cli(items):
        click.echo(repr(items))

    return cli


def test_split_and_strip():
    r = CliRunner().invoke(_cli(), ["--items", " a, b ,c"])
    assert r.exit_code == 0, r.output
    assert r.output.strip() == repr(("a", "b", "c"))


def test_empty_string_and_empty_items():
    assert CliRunner().invoke(_cli(), []).output.strip() == repr(())
    for bad in ["a,,b", "a,"]:
        r = CliRunner().invoke(_cli(), ["--items", bad])
        assert r.exit_code == 2 and "empty item" in r.output


def test_typed_items():
    r = CliRunner().invoke(_cli(item_type=int), ["--items", "1,2,3"])
    assert r.output.strip() == repr((1, 2, 3))
    assert CliRunner().invoke(_cli(item_type=int), ["--items", "1,x"]).exit_code == 2


def test_unique_and_sequence_input():
    r = CliRunner().invoke(_cli(unique=True), ["--items", "a,b,a"])
    assert r.exit_code == 2 and "duplicate item" in r.output
    t = click.CommaList(item_type=int)
    assert t.convert(["4", "5"], None, None) == (4, 5)
    assert t.name == "list"
''',
    },
    {
        "slug": "byte-size-param-type",
        "cls": "ByteSize",
        "title": "Add a `click.ByteSize` parameter type for sizes such as `10MB` or `512KiB`",
        "story": "Options such as `--max-upload 25MB` should be validated and converted to bytes by Click itself.",
        "rules": [
            "`click.ByteSize()` converts `<number><unit>` to an `int` number of bytes. Decimal units: `B`, `KB`, `MB`, `GB` (powers of 1000). Binary units: `KiB`, `MiB`, `GiB` (powers of 1024).",
            "Units are case-insensitive and may be separated from the number by spaces (`10 mb` -> `10000000`). A bare integer means bytes.",
            "Decimal numbers are allowed and the result is rounded down (`1.5KB` -> `1500`, `0.5KiB` -> `512`).",
            "Negative numbers, unknown units and empty input fail with a `BadParameter` whose message contains `is not a valid size`.",
            "`click.ByteSize(max=...)` rejects larger values with a message containing `exceeds the maximum`. An `int` passes through (still checked against `max`). The type's `name` is `size`.",
        ],
        "impl": '''
class ByteSize(ParamType):
    """Sizes such as ``10MB`` or ``512KiB`` converted to an ``int`` number of bytes."""

    name = "size"
    _UNITS = {"": 1, "b": 1, "kb": 1000, "mb": 1000**2, "gb": 1000**3, "kib": 1024, "mib": 1024**2, "gib": 1024**3}

    def __init__(self, max=None):
        self.max = max

    def convert(self, value, param, ctx):
        if isinstance(value, int) and not isinstance(value, bool):
            size = value
        else:
            import re

            m = re.fullmatch(r"\\s*(\\d+(?:\\.\\d+)?)\\s*([A-Za-z]*)\\s*", str(value))
            unit = m.group(2).lower() if m else None
            if not m or unit not in self._UNITS:
                self.fail(f"{value!r} is not a valid size.", param, ctx)
            size = int(float(m.group(1)) * self._UNITS[unit])
        if size < 0:
            self.fail(f"{value!r} is not a valid size.", param, ctx)
        if self.max is not None and size > self.max:
            self.fail(f"{value!r} exceeds the maximum of {self.max} bytes.", param, ctx)
        return size
''',
        "tests": '''
import click
import pytest
from click.testing import CliRunner


def _run(*args, **kw):
    @click.command()
    @click.option("--size", type=click.ByteSize(**kw))
    def cli(size):
        click.echo(repr(size))

    return CliRunner().invoke(cli, list(args))


@pytest.mark.parametrize("raw,n", [("10MB", 10_000_000), ("512KiB", 524_288), ("10 mb", 10_000_000), ("2GiB", 2 * 1024**3), ("1.5KB", 1500), ("0.5KiB", 512), ("42", 42), ("7B", 7)])
def test_valid_sizes(raw, n):
    r = _run("--size", raw)
    assert r.exit_code == 0, r.output
    assert r.output.strip() == str(n)


@pytest.mark.parametrize("raw", ["-1MB", "10XB", "", "MB"])
def test_invalid_sizes(raw):
    r = _run("--size", raw)
    assert r.exit_code == 2 and "is not a valid size" in r.output


def test_max_and_passthrough():
    r = _run("--size", "2MB", max=1_000_000)
    assert r.exit_code == 2 and "exceeds the maximum" in r.output
    t = click.ByteSize(max=10)
    assert t.convert(5, None, None) == 5
    assert t.name == "size"
''',
    },
    {
        "slug": "regex-param-type",
        "cls": "Regex",
        "title": "Add a `click.Regex` parameter type that compiles and validates regular expressions",
        "story": "Search-style CLIs take a pattern option; invalid patterns should give a clean usage error, not a traceback.",
        "rules": [
            "`click.Regex()` compiles the value with `re.compile` and returns the compiled `re.Pattern`.",
            "An invalid pattern (e.g. `a(`) fails with a `BadParameter` whose message contains `is not a valid regular expression` followed by the `re` error text.",
            "`click.Regex(flags=re.IGNORECASE)` compiles with those flags.",
            "`click.Regex(groups=N)` requires exactly `N` capture groups, otherwise it fails with a message containing `capture group`.",
            "An already compiled pattern passes through unchanged (still checked against `groups`). The type's `name` is `regex`.",
        ],
        "impl": '''
class Regex(ParamType):
    """A regular expression, compiled; optionally with flags and a required number of capture groups."""

    name = "regex"

    def __init__(self, flags=0, groups=None):
        self.flags = flags
        self.groups = groups

    def convert(self, value, param, ctx):
        import re

        if isinstance(value, re.Pattern):
            pattern = value
        else:
            try:
                pattern = re.compile(str(value), self.flags)
            except re.error as e:
                self.fail(f"{value!r} is not a valid regular expression: {e}", param, ctx)
        if self.groups is not None and pattern.groups != self.groups:
            self.fail(f"{value!r} must have exactly {self.groups} capture group(s), found {pattern.groups}.", param, ctx)
        return pattern
''',
        "tests": '''
import re

import click
from click.testing import CliRunner


def _run(*args, **kw):
    @click.command()
    @click.option("--pattern", type=click.Regex(**kw))
    @click.argument("text")
    def cli(pattern, text):
        click.echo(repr(bool(pattern.search(text))))

    return CliRunner().invoke(cli, list(args))


def test_compiles_and_matches():
    r = _run("--pattern", r"ab+c", "xxabbbc")
    assert r.exit_code == 0, r.output
    assert r.output.strip() == "True"


def test_invalid_pattern_is_usage_error():
    r = _run("--pattern", "a(", "x")
    assert r.exit_code == 2
    assert "is not a valid regular expression" in r.output


def test_flags():
    assert _run("--pattern", "HELLO", "say hello", flags=re.IGNORECASE).output.strip() == "True"
    assert _run("--pattern", "HELLO", "say hello").output.strip() == "False"


def test_groups_and_passthrough():
    r = _run("--pattern", r"(\\w+)", "x", groups=2)
    assert r.exit_code == 2 and "capture group" in r.output
    p = re.compile(r"(a)(b)")
    t = click.Regex(groups=2)
    assert t.convert(p, None, None) is p
    assert t.name == "regex"
''',
    },
]

RUN_TESTS = r'''#!/bin/bash
# Harbor verifier: feature tests (FAIL_TO_PASS) + the repository's own suite (PASS_TO_PASS regression).
# reward = 0.0 if any regression test fails; otherwise the share of feature tests that pass.
cd /app
mkdir -p /logs/verifier
cp /tests/test_feature.py tests/test_forgebench_feature.py
python -m pytest -q -p no:cacheprovider tests/test_forgebench_feature.py --junitxml=/logs/verifier/feature.xml > /logs/verifier/feature.log 2>&1
python -m pytest -q -p no:cacheprovider tests --ignore=tests/test_forgebench_feature.py --junitxml=/logs/verifier/regression.xml > /logs/verifier/regression.log 2>&1
python /tests/reward.py /logs/verifier/feature.xml /logs/verifier/regression.xml /tests/pass_to_pass.json > /logs/verifier/reward.txt
cat /logs/verifier/reward.txt
'''

REWARD_PY = r'''"""Reward from JUnit XML: 0.0 if any listed regression test fails, else passed/total feature tests."""
import json
import sys
import xml.etree.ElementTree as ET


def outcomes(path):
    try:
        root = ET.parse(path).getroot()
    except Exception:
        return {}
    res = {}
    for tc in root.iter("testcase"):
        name = f"{tc.get('classname', '')}::{tc.get('name', '')}"
        bad = any(child.tag in ("failure", "error") for child in tc)
        skipped = any(child.tag == "skipped" for child in tc)
        res[name] = None if skipped else not bad
    return res


feature, regression, p2p_file = sys.argv[1:4]
f = outcomes(feature)
r = outcomes(regression)
p2p = set(json.load(open(p2p_file)))
if not r or any(r.get(t) is False for t in p2p) or any(v is False for v in r.values()):
    print(0.0)
elif not f:
    print(0.0)
else:
    vals = [v for v in f.values() if v is not None]
    print(round(sum(vals) / len(vals), 4) if vals else 0.0)
'''

DOCKERFILE = f'''FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git less && rm -rf /var/lib/apt/lists/*
RUN git clone {REPO_URL} /app && cd /app && git checkout {BASE_COMMIT}
WORKDIR /app
RUN pip install --no-cache-dir -e . "pytest>=8"
'''


def sh(cmd, cwd, check=True):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, shell=isinstance(cmd, str), check=check)


def pytest_ids(cwd, target):
    import os

    env = {**os.environ, "PYTHONPATH": str(Path(cwd) / "src")}
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *target.split(), "-rA"], cwd=cwd,
                         capture_output=True, text=True, env=env).stdout
    passed = sorted({line.split(" ", 1)[1].strip() for line in out.splitlines() if line.startswith("PASSED ")})
    failed = sorted({line.split(" ", 1)[1].split(" - ")[0].strip() for line in out.splitlines() if line.startswith(("FAILED ", "ERROR "))})
    return passed, failed


def build(repo: Path, out: Path) -> None:
    head = sh(["git", "rev-parse", "HEAD"], repo).stdout.strip()
    assert head == BASE_COMMIT, f"{repo} is at {head}, expected {BASE_COMMIT}"
    out.mkdir(parents=True, exist_ok=True)
    # regression list: the existing suite at the base commit (must be green)
    base_pass, base_fail = pytest_ids(repo, "tests")
    if base_fail:
        raise SystemExit(f"base commit is not green: {base_fail[:5]}")
    print(f"base commit {BASE_COMMIT[:12]}: {len(base_pass)} existing tests pass")
    summary = []
    for i, ft in enumerate(FEATURES, start=1):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "click"
            shutil.copytree(repo, work, ignore=shutil.ignore_patterns(".venv", "__pycache__", "*.egg-info"))
            (work / "tests" / "test_forgebench_feature.py").write_text(textwrap.dedent(ft["tests"]).lstrip(), encoding="utf-8", newline="\n")
            # nop: feature tests must fail on the untouched repository
            _, nop_fail = pytest_ids(work, "tests/test_forgebench_feature.py")
            # reference implementation
            types_py = work / "src" / "click" / "types.py"
            types_py.write_text(types_py.read_text(encoding="utf-8").rstrip() + "\n\n" + textwrap.dedent(ft["impl"]).strip() + "\n", encoding="utf-8", newline="\n")
            init_py = work / "src" / "click" / "__init__.py"
            src = init_py.read_text(encoding="utf-8")
            anchor = "from .types import BOOL as BOOL\n"
            init_py.write_text(src.replace(anchor, anchor + f"from .types import {ft['cls']} as {ft['cls']}\n", 1), encoding="utf-8", newline="\n")
            oracle_pass, oracle_fail = pytest_ids(work, "tests/test_forgebench_feature.py")
            reg_pass, reg_fail = pytest_ids(work, "tests --ignore=tests/test_forgebench_feature.py")
            patch = sh(["git", "diff", "--", "src"], work).stdout
            ok = not oracle_fail and len(nop_fail) == len(oracle_pass) and not reg_fail
            print(f"[{i}] {ft['slug']}: nop fails {len(nop_fail)}, oracle passes {len(oracle_pass)}/{len(oracle_pass) + len(oracle_fail)}, regression failures {len(reg_fail)} -> {'OK' if ok else 'REJECTED'}")
            if not ok:
                continue
        name = f"click-{i:02d}-{ft['slug']}"
        d = out / name
        if d.exists():
            shutil.rmtree(d)
        (d / "environment").mkdir(parents=True)
        (d / "solution").mkdir()
        (d / "tests").mkdir()
        (d / "environment" / "Dockerfile").write_text(DOCKERFILE, encoding="utf-8", newline="\n")
        (d / "solution" / "solution.patch").write_text(patch, encoding="utf-8", newline="\n")
        (d / "solution" / "solve.sh").write_text("#!/bin/bash\nset -e\ncd /app\ngit apply /solution/solution.patch\n", encoding="utf-8", newline="\n")
        (d / "tests" / "test_feature.py").write_text(textwrap.dedent(ft["tests"]).lstrip(), encoding="utf-8", newline="\n")
        (d / "tests" / "test.sh").write_text(RUN_TESTS, encoding="utf-8", newline="\n")
        (d / "tests" / "reward.py").write_text(REWARD_PY, encoding="utf-8", newline="\n")
        f2p = [t.replace("tests/test_forgebench_feature.py", "tests/test_feature.py") for t in oracle_pass]
        (d / "tests" / "fail_to_pass.json").write_text(json.dumps(f2p, indent=1), encoding="utf-8", newline="\n")
        (d / "tests" / "pass_to_pass.json").write_text(json.dumps(base_pass, indent=1), encoding="utf-8", newline="\n")
        rules = "\n".join(f"{n}. {r}" for n, r in enumerate(ft["rules"], start=1))
        (d / "instruction.md").write_text(
            f"# {ft['title']}\n\nRepository: `/app` (pallets/click at `{BASE_COMMIT}`).\n\n{ft['story']}\n\n"
            f"## Requirements\n\n{rules}\n\nExport the new type from the top-level `click` package (`click.{ft['cls']}`), "
            "alongside the existing parameter types. Do not change existing behaviour: the current test suite must keep passing.\n",
            encoding="utf-8", newline="\n")
        (d / "task.toml").write_text(f'''schema_version = "1.4"
artifacts = []

[task]
name = "anvilproof/{name}"
version = "1.0.0"
description = "{ft['title'].replace('`', '')}"
authors = []
keywords = ["click", "python", "feature", "forgebench"]

[metadata]
author_name = "Anvilproof (ForgeBench)"
author_email = "unknown"
difficulty = "medium"
category = "software_engineering"
tags = ["feature", "param-type", "click"]
expert_time_estimate_min = 20.0
junior_time_estimate_min = 60.0
repository = "{REPO_URL}"
base_commit = "{BASE_COMMIT}"
base_ref = "8.5.1"
license = "BSD-3-Clause"
license_file = "LICENSE.txt"
task_kind = "feature"
fail_to_pass = {len(f2p)}
pass_to_pass = {len(base_pass)}

[verifier]
timeout_sec = 900.0
environment_mode = "shared"
collect = []

[verifier.env]

[agent]
timeout_sec = 1800.0

[environment]
network_mode = "public"
build_timeout_sec = 900.0
os = "linux"
mcp_servers = []

[environment.env]

[solution.env]
''', encoding="utf-8", newline="\n")
        summary.append({"task": name, "fail_to_pass": len(f2p), "pass_to_pass": len(base_pass), "nop_feature_failures": len(nop_fail)})
    (out / "MANIFEST.json").write_text(json.dumps({"repository": REPO_URL, "base_commit": BASE_COMMIT, "tasks": summary}, indent=1), encoding="utf-8", newline="\n")
    print(f"{len(summary)} task packages -> {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="out/ext/click")
    ap.add_argument("--out", default="harbor_tasks/click")
    a = ap.parse_args()
    build(Path(a.repo).resolve(), Path(a.out).resolve())
