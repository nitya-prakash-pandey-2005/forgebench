"""Spec-driven feature tasks: implement a documented function from its spec (owner F2).

``SpecFeatureGenerator(seeds_dir=None, languages=None)`` (registry alias ``spec``)
turns every documented seed function into a FEATURE task:

* workspace: the seed module with the target function's body replaced by a stub
  (``raise NotImplementedError`` / ``throw new Error(...)``); the signature, the
  docstring / JSDoc and all other functions stay, like a half-finished module;
* prompt: signature, module context and the acceptance criteria ``AC1..ACn`` from
  the seed's documented behaviour (``seed.json``); no test code, no implementation;
* reference: the original implementation; hidden tests: the seed's test-suite;
* metadata: ``requirements``, ``ac_to_tests`` (every AC -> its tests),
  ``fail_to_pass`` (tests the stub fails, measured by running them) and
  ``pass_to_pass``.

Deterministic: ``generate(n, seed)`` is a prefix of ``generate(n + k, seed)``; the
seed only decides the order in which functions are offered.
"""
from __future__ import annotations

import ast
import random
from typing import Dict, List, Optional, Sequence, Tuple

from forgebench.generators import bug_ops
from forgebench.generators.synthetic import (
    LICENSE,
    SeedFunction,
    SeedModule,
    SuiteResult,
    function_span,
    js_body_span,
    load_seeds,
    node_available,
    run_js_suite,
    run_python_suite,
)
from forgebench.io import stable_task_id
from forgebench.models import FileBlob, Language, Origin, Task, TaskKind

__all__ = ["SpecFeatureGenerator", "stub_function", "spec"]


def stub_function(language: str, source: str, name: str) -> Optional[Tuple[str, str]]:
    """Return ``(stubbed_source, signature)`` with the body of top-level ``name`` stubbed."""
    lang = bug_ops.normalise_language(language)
    if lang == "javascript":
        body = js_body_span(source, name)
        if body is None:
            return None
        s, e, sig = body
        stub = f"\n  throw new Error('{name} is not implemented yet');\n"
        return source[:s] + stub + source[e:], sig
    tree = ast.parse(source)
    fnode = next((st for st in tree.body if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef))
                  and st.name == name), None)
    if fnode is None:
        return None
    lines = source.splitlines(keepends=True)
    body = fnode.body
    has_doc = (isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
               and isinstance(body[0].value.value, str))
    if has_doc and len(body) == 1:
        return None
    first = body[1] if has_doc else body[0]
    if first.lineno == fnode.lineno:  # one-line `def f(): return x`
        return None
    indent = lines[first.lineno - 1][: len(lines[first.lineno - 1]) - len(lines[first.lineno - 1].lstrip())]
    start = sum(len(x) for x in lines[: first.lineno - 1])
    end = sum(len(x) for x in lines[: fnode.end_lineno])
    stub = f'{indent}raise NotImplementedError("{name} is not implemented yet")\n'
    sig = f"{name}({ast.unparse(fnode.args)})"
    return source[:start] + stub + source[end:], sig


class SpecFeatureGenerator:
    """FEATURE tasks "implement this function from its spec" over the seed library."""

    name = "spec"

    def __init__(self, seeds_dir: Optional[str] = None, languages: Optional[Sequence[str]] = None) -> None:
        langs = [bug_ops.normalise_language(x) for x in (languages or ["python", "javascript"])]
        if "javascript" in langs and not node_available():
            langs = [x for x in langs if x != "javascript"]
        self.languages = sorted(set(langs))
        self.modules = load_seeds(seeds_dir, self.languages)
        self._cache: Dict[Tuple[str, str, str], Optional[Task]] = {}

    def entries(self) -> List[Tuple[SeedModule, SeedFunction]]:
        return [(m, f) for m in self.modules for f in m.functions.values()]

    def _run(self, mod: SeedModule, sources: Sequence[str]) -> List[SuiteResult]:
        if mod.language == "python":
            return [run_python_suite(mod.name, s, mod.tests_source) for s in sources]
        return run_js_suite(mod.name, sources, mod.tests_source)

    def make_task(self, mod: SeedModule, fn: SeedFunction, seed: int = 0) -> Optional[Task]:
        key = (mod.language, mod.name, fn.name)
        if key in self._cache:
            task = self._cache[key]
            if task is not None:
                task = Task.from_dict(task.to_dict())
                task.source["seed"] = seed
            return task
        task = self._make(mod, fn, seed)
        self._cache[key] = task
        return task

    def _make(self, mod: SeedModule, fn: SeedFunction, seed: int) -> Optional[Task]:
        stubbed = stub_function(mod.language, mod.source, fn.name)
        if stubbed is None or not fn.requirements:
            return None
        work, sig = stubbed
        base, res = self._run(mod, [mod.source, work])
        if base.failed or base.load_error or res.load_error or not res.failed:
            return None
        lang = mod.language
        requirements = fn.requirement_lines()
        ac_map = fn.ac_to_tests()
        others = [f for f in sorted(mod.functions) if f != fn.name]
        fence = "python" if lang == "python" else "js"
        lines = [f"## Feature: implement `{fn.name}()` in `{mod.path}`", ""]
        if mod.summary:
            lines.append(f"`{mod.path}` contains: {mod.summary.rstrip('.')}.")
        lines.append(f"The function `{fn.name}` is only a stub. Implement it:")
        lines += ["", f"```{fence}", sig, "```", ""]
        lines.append("Acceptance criteria:")
        lines.append("")
        lines += [f"- {r}" for r in requirements]
        lines.append("")
        stub_note = "`raise NotImplementedError`" if lang == "python" else "`throw new Error(...)`"
        tail = (f"Replace the {stub_note} stub, keep the signature unchanged and follow the function's "
                f"documentation in the file.")
        if others:
            tail += " Do not change the other functions (" + ", ".join(f"`{o}`" for o in others) + ")."
        tail += " Hidden tests check every acceptance criterion."
        lines.append(tail)
        prompt = "\n".join(lines) + "\n"
        span = function_span(lang, mod.source, fn.name)
        loc = mod.source[span[0]:span[1]].count("\n") if span else 0
        task = Task(
            task_id="", kind=TaskKind.FEATURE, language=Language(lang), origin=Origin.SYNTHETIC,
            title=f"Implement {fn.name}() in {mod.path}", prompt=prompt,
            workspace=[FileBlob(mod.path, work)], reference_solution=[FileBlob(mod.path, mod.source)],
            tests=mod.tests_spec(), tags=["feature", "implement-function", mod.domain, lang],
            source={"generator": "spec", "seed": seed, "seed_id": fn.qualname, "repo": "forgebench-seeds",
                    "path": mod.repo_path, "license": LICENSE},
            metadata={
                "requirements": requirements,
                "ac_to_tests": ac_map,
                "fail_to_pass": [mod.test_id(t) for t in res.failed],
                "pass_to_pass": [mod.test_id(t) for t in res.passed],
                "difficulty_knobs": {"acceptance_criteria": len(requirements), "reference_loc": loc,
                                     "fail_to_pass": len(res.failed), "module_functions": len(mod.functions)},
                "entrypoint": fn.name,
                "signature": sig,
                "domain": mod.domain,
                "files_touched": [mod.path],
                "seed_module": mod.name,
            },
        )
        task.task_id = stable_task_id(task)
        return task

    def generate(self, n: int, seed: int = 0) -> List[Task]:
        if n <= 0:
            return []
        entries = self.entries()
        random.Random(f"forgebench-spec-order:{seed}").shuffle(entries)
        out: List[Task] = []
        for mod, fn in entries:
            task = self.make_task(mod, fn, seed)
            if task is not None:
                out.append(task)
            if len(out) >= n:
                break
        return out


spec = SpecFeatureGenerator
