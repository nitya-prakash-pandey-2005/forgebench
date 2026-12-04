"""Per-test outcomes for ForgeBench sandbox runs.

Every runner in :mod:`forgebench.sandbox` asks the test framework for a
machine-readable report (pytest ``--junitxml``, node:test ``--test-reporter=junit``)
written *outside* the task workspace, parses it right after the run and attaches
the result to the returned :class:`~forgebench.models.RunResult` (attribute
``forgebench_tests``; ``RunResult`` is a frozen contract so no field is added).

:func:`per_test_outcomes` then works from any ``RunResult``:

1. the attached junit-derived outcomes (exact), else
2. a best-effort parse of ``stdout`` / ``stderr`` (pytest ``-rA`` / ``-v`` lines and the
   short test summary, node TAP, node spec reporter).

Test ids:
- pytest: the node id relative to the workspace root, e.g. ``tests/test_x.py::TestA::test_b[1]``.
- node:test: ``<file relative to the workspace>::<test name>`` (``::<suite> > <name>`` when the
  same name occurs twice in one file), matching ``forgebench.report.diffs.js_test_ids``.

Outcome strings: ``passed``, ``failed`` (assertion / test body failed), ``error``
(setup / teardown / collection error), ``skipped`` (skip, xfail, todo).
"""
from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

__all__ = [
    "PASSED", "FAILED", "ERROR", "SKIPPED", "ATTR",
    "attach", "attached", "test_results", "per_test_outcomes", "outcome_source",
    "parse_pytest_junit", "parse_node_junit", "parse_pytest_stdout", "parse_node_stdout",
    "normalize_framework", "summarize",
]

PASSED, FAILED, ERROR, SKIPPED = "passed", "failed", "error", "skipped"
ATTR = "forgebench_tests"
MAX_XML_BYTES = 32 * 1024 * 1024


def normalize_framework(framework: Optional[str]) -> str:
    """Map framework spellings to ``"pytest"`` or ``"node"``."""
    f = (framework or "pytest").strip().lower()
    if f.startswith("node") or f in ("js", "javascript", "node:test", "nodetest", "tap"):
        return "node"
    return "pytest"


# ------------------------------------------------------------------ attaching

def attach(run_result: Any, framework: str, outcomes: Dict[str, str], source: str) -> Any:
    """Store parsed outcomes on a RunResult (best effort, never raises)."""
    try:
        setattr(run_result, ATTR, {"framework": normalize_framework(framework), "source": source,
                                   "outcomes": dict(outcomes)})
    except Exception:  # pragma: no cover - e.g. a slotted foreign result type
        pass
    return run_result


def attached(run_result: Any) -> Optional[Dict[str, Any]]:
    data = getattr(run_result, ATTR, None)
    return data if isinstance(data, dict) and isinstance(data.get("outcomes"), dict) else None


def outcome_source(run_result: Any) -> str:
    """``junit`` / ``harness`` when exact outcomes were attached, ``stdout`` otherwise."""
    data = attached(run_result)
    return str(data.get("source")) if data else "stdout"


def test_results(run_result: Any, framework: str = "pytest") -> Dict[str, str]:
    """Outcome string per test id (see module doc). Empty dict when nothing is known."""
    data = attached(run_result)
    if data is not None:
        return dict(data["outcomes"])
    text = "\n".join(x for x in (getattr(run_result, "stdout", "") or "",
                                 getattr(run_result, "stderr", "") or "") if x)
    if normalize_framework(framework) == "node":
        return parse_node_stdout(text)
    return parse_pytest_stdout(text)


def per_test_outcomes(run_result: Any, framework: str = "pytest") -> Dict[str, bool]:
    """``{test_id: passed}`` for every test that ran; skipped tests are omitted."""
    return {tid: (o == PASSED) for tid, o in test_results(run_result, framework).items() if o != SKIPPED}


def summarize(outcomes: Dict[str, str]) -> Dict[str, int]:
    out = {PASSED: 0, FAILED: 0, ERROR: 0, SKIPPED: 0}
    for o in outcomes.values():
        out[o] = out.get(o, 0) + 1
    return out


# ------------------------------------------------------------------ junit

def _read_xml(text_or_path: str) -> Optional[ET.Element]:
    text = text_or_path
    if text and not text.lstrip().startswith("<") and os.path.isfile(text):
        try:
            if os.path.getsize(text) > MAX_XML_BYTES:
                return None
            with open(text, "rb") as fh:
                text = fh.read().decode("utf-8", errors="replace")
        except OSError:
            return None
    if not text or not text.strip():
        return None
    try:
        return ET.fromstring(text)
    except ET.ParseError:
        return None


def _case_outcome(case: ET.Element) -> str:
    tags = {child.tag for child in case}
    if "failure" in tags:
        return FAILED
    if "error" in tags:
        return ERROR
    if "skipped" in tags:
        return SKIPPED
    if case.get("failure"):  # node puts the message in an attribute too
        return FAILED
    return PASSED


def _merge(out: Dict[str, str], tid: str, outcome: str) -> None:
    """A test reported twice (e.g. pytest call failure + teardown error) keeps the worst outcome."""
    rank = {PASSED: 0, SKIPPED: 1, FAILED: 3, ERROR: 2}
    prev = out.get(tid)
    if prev is None or rank[outcome] > rank[prev]:
        out[tid] = outcome


def _pytest_nodeid(classname: str, name: str, known: Sequence[str]) -> str:
    """Rebuild a pytest node id from junit ``classname`` + ``name``.

    ``classname`` is the dotted module path plus any class chain
    (``tests.test_x.TestA``). The longest dotted prefix that names a known test
    file decides where the module ends; otherwise a ``Test*``-style tail is
    taken as the class chain.
    """
    if not classname:
        # collection error: name is the dotted module path ("tests.test_x")
        return name.replace(".", "/") + ".py" if name and "/" not in name else name
    parts = classname.split(".")
    known_set = {k.replace("\\", "/") for k in known}
    for i in range(len(parts), 0, -1):
        cand = "/".join(parts[:i]) + ".py"
        if cand in known_set:
            return "::".join([cand] + parts[i:] + [name])
    split = len(parts)
    while split > 1 and parts[split - 1][:1].isupper():
        split -= 1
    return "::".join(["/".join(parts[:split]) + ".py"] + parts[split:] + [name])


def parse_pytest_junit(xml_text_or_path: str, known_files: Iterable[str] = ()) -> Dict[str, str]:
    """Parse pytest's junit XML into ``{nodeid: outcome}``."""
    root = _read_xml(xml_text_or_path)
    if root is None:
        return {}
    known = [k for k in known_files if str(k).endswith(".py")]
    out: Dict[str, str] = {}
    for case in root.iter("testcase"):
        name = case.get("name") or ""
        tid = _pytest_nodeid(case.get("classname") or "", name, known)
        _merge(out, tid, _case_outcome(case))
    return out


def _rel_to(path: str, root: Optional[str], known: Sequence[str]) -> str:
    p = str(path or "")
    if root and p:
        try:
            a = os.path.normcase(os.path.realpath(p))
            b = os.path.normcase(os.path.realpath(root))
            rel = os.path.relpath(a, b)
            if not rel.startswith(".."):
                rel = rel.replace("\\", "/")
                for k in known:  # restore the original spelling (normcase lower-cases on Windows)
                    if k.replace("\\", "/").lower() == rel.lower():
                        return k.replace("\\", "/")
                return rel
        except (OSError, ValueError):
            pass
    base = os.path.basename(p.replace("\\", "/"))
    for k in known:
        if os.path.basename(k.replace("\\", "/")) == base:
            return k.replace("\\", "/")
    return base or p


def parse_node_junit(xml_text_or_path: str, root_dir: Optional[str] = None,
                     known_files: Iterable[str] = ()) -> Dict[str, str]:
    """Parse node:test's junit reporter output into ``{file::name: outcome}``."""
    root = _read_xml(xml_text_or_path)
    if root is None:
        return {}
    known = [str(k) for k in known_files]
    rows: List[Tuple[str, List[str], str, str]] = []  # (file, suites, name, outcome)

    def walk(el: ET.Element, suites: List[str]) -> None:
        for child in el:
            if child.tag == "testsuite":
                walk(child, suites + [child.get("name") or ""])
            elif child.tag == "testcase":
                rows.append((_rel_to(child.get("file") or "", root_dir, known), suites,
                             child.get("name") or "", _case_outcome(child)))

    walk(root, [])
    counts: Dict[Tuple[str, str], int] = {}
    for f, _s, n, _o in rows:
        counts[(f, n)] = counts.get((f, n), 0) + 1
    out: Dict[str, str] = {}
    for f, suites, name, outcome in rows:
        label = name if counts[(f, name)] == 1 or not suites else " > ".join(suites + [name])
        _merge(out, f"{f}::{label}" if f else label, outcome)
    return out


# ------------------------------------------------------------------ stdout

_PYTEST_LINE_RE = re.compile(
    r"^(?P<a>PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\s+(?P<id>\S+?::\S.*?)(?:\s+-\s+.*)?$")
_PYTEST_VERBOSE_RE = re.compile(
    r"^(?P<id>\S+?::\S.*?)\s+(?P<a>PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)(?:\s+\[\s*\d+%\])?\s*$")
_PYTEST_WORD = {"PASSED": PASSED, "FAILED": FAILED, "ERROR": ERROR, "SKIPPED": SKIPPED,
                "XFAIL": SKIPPED, "XPASS": PASSED}


def parse_pytest_stdout(text: str) -> Dict[str, str]:
    """Outcomes named in pytest output (``-rA`` / ``-v`` lines and the short summary).

    With plain ``-q`` output only failing tests are named; callers that need
    the passing ones combine this with static test ids.
    """
    out: Dict[str, str] = {}
    for raw in (text or "").splitlines():
        line = raw.strip()
        m = _PYTEST_LINE_RE.match(line) or _PYTEST_VERBOSE_RE.match(line)
        if m:
            tid = m.group("id").strip()
            if " " in tid.split("::", 1)[0]:
                continue
            _merge(out, tid, _PYTEST_WORD[m.group("a")])
    return out


_TAP_RE = re.compile(r"^(?P<indent>\s*)(?P<not>not )?ok \d+(?: - (?P<name>.*?))?(?:\s+#\s*(?P<dir>SKIP|TODO)\b.*)?$",
                     re.I)
_SPEC_RE = re.compile(r"^\s*(?P<sym>✔|✖|﹣|ℹ︎?)\s+(?P<name>.+?)(?:\s+\([\d.]+m?s\))?(?:\s+#\s*(?P<dir>SKIP|TODO).*)?$")


def parse_node_stdout(text: str) -> Dict[str, str]:
    """Outcomes from node:test TAP (preferred) or spec-reporter output; ids are bare names."""
    out: Dict[str, str] = {}
    lines = (text or "").splitlines()
    tap = [m for m in (_TAP_RE.match(ln) for ln in lines) if m]
    if tap:
        # TAP v13 prints a suite's indented children BEFORE the suite's own "ok" line;
        # a line whose predecessor is more indented is a parent (suite) and is skipped.
        for i, m in enumerate(tap):
            name = (m.group("name") or "").strip()
            if not name:
                continue
            if i > 0 and len(tap[i - 1].group("indent")) > len(m.group("indent")):
                continue
            if m.group("dir"):
                outcome = SKIPPED
            else:
                outcome = FAILED if m.group("not") else PASSED
            _merge(out, name, outcome)
        return out
    for ln in lines:
        m = _SPEC_RE.match(ln)
        if not m or m.group("sym").startswith("ℹ"):
            continue
        name = m.group("name").strip()
        if m.group("dir") or m.group("sym") == "﹣":
            outcome = SKIPPED
        else:
            outcome = PASSED if m.group("sym") == "✔" else FAILED
        _merge(out, name, outcome)
    return out
