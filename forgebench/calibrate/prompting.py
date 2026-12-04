"""Prompt construction for the LLM solvers.

Design (see docs/status/F6.md for the rationale and sources):
- **Whole-file edit format.** The model returns the complete content of every file it
  changes under a ``### FILE: <path>`` header. Aider's edit-format benchmarks found
  whole-file replies the easiest format for weaker models; diff formats save tokens
  but fail more often to apply (https://aider.chat/docs/benchmarks.html). The parser
  still accepts diffs and partial snippets as a safety net.
- **Only visible information.** Task title + prompt + acceptance criteria + workspace
  files. Hidden tests are never shown; the test command is.
- **Relevance-ranked context within a token budget.** Files named in the prompt, files
  defining identifiers mentioned in the prompt, then other sources; visible tests are
  included last and marked read-only. Files that do not fit are listed by name.
- **Deterministic.** Same task -> byte-identical messages (stable sort orders), which
  is what makes the on-disk cache key reproducible.
"""
from __future__ import annotations

import posixpath
import re
from typing import Any, Dict, List, Sequence, Tuple

from forgebench.models import FileBlob, Task

from ._compat import is_test_path
from .parsing import defined_names

PROMPT_VERSION = "forgebench-prompt/1"
CHARS_PER_TOKEN = 3.2          # conservative for code (Qwen / GPT BPE average is ~3.5-4)
MAX_LISTED_FILES = 80

_FENCE = {"python": "python", "javascript": "javascript"}
_LANG_NAME = {"python": "Python", "javascript": "JavaScript"}
_SKIP_CONTEXT = re.compile(r"(^|/)(\.|__pycache__/|node_modules/)|\.(lock|png|jpg|gif|ico|pdf|zip|gz)$")

SYSTEM_PROMPT = """You are an expert {lang} software engineer. You fix bugs and implement features in an existing code base so that a hidden automated test suite passes.

Rules:
1. Read the task and the files carefully. Infer the intended behaviour from the task text, acceptance criteria, docstrings, names and any existing tests.
2. Change only what is needed. Keep every public name, function signature, module path, return type and error type unless the task says otherwise.
3. Never modify, delete or create test files or test configuration.
4. Output the COMPLETE updated content of every file you change: no diffs, no "..." placeholders, no omitted parts.
5. Use exactly this format for each changed file:

### FILE: path/relative/to/repo{ext}
```{fence}
<complete file content>
```

6. Before the files write at most three short sentences about the fix. Write nothing after the last file."""

KIND_INSTRUCTIONS = {
    "bug_fix": ("Find the root cause of the bug described in the task and fix it. The fix is usually small, "
                "often a single line, but every behaviour described in the docstrings must still hold."),
    "feature": ("Implement the requested feature completely. Follow the task and acceptance criteria exactly "
                "(names, signatures, error types, rounding and edge cases). Create a new module only if the task "
                "asks for one."),
    "refactor": "Refactor the code as requested without changing its observable behaviour.",
    "test_writing": "Write the requested tests in the test file(s) named by the task.",
}


def estimate_tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN) + 1


def _lang(task: Task) -> str:
    return getattr(task.language, "value", task.language) or "python"


def _kind(task: Task) -> str:
    return getattr(task.kind, "value", task.kind) or "bug_fix"


def prompt_identifiers(text: str) -> List[str]:
    """Identifiers the task text points at: `backticked` names and call-like ``name(``."""
    found = set()
    for m in re.finditer(r"`([^`\n]{1,120})`", text):
        for ident in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", m.group(1)):
            found.add(ident)
    for m in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]{2,})\s*\(", text):
        found.add(m.group(1))
    return sorted(found)


def rank_files(task: Task) -> List[Tuple[float, str, str]]:
    """``[(score, path, reason)]`` most relevant first (deterministic)."""
    text = f"{task.title}\n{task.prompt}\n" + "\n".join(str(r) for r in task.metadata.get("requirements") or [])
    idents = set(prompt_identifiers(text))
    lang = _lang(task)
    exts = (".py",) if lang == "python" else (".js", ".mjs", ".cjs")
    out: List[Tuple[float, str, str]] = []
    for blob in task.workspace:
        path = blob.path.replace("\\", "/")
        if _SKIP_CONTEXT.search(path):
            continue
        base = posixpath.basename(path)
        module = path[:-3].replace("/", ".") if path.endswith(".py") else None
        score, reasons = 0.0, []
        if path in text:
            score += 100
            reasons.append("path named in task")
        elif re.search(r"(?<![\w./])" + re.escape(base) + r"(?![\w])", text):
            score += 80
            reasons.append("file named in task")
        elif module and "." in module and module in text:
            score += 60
            reasons.append("module named in task")
        is_src = path.endswith(exts)
        if is_src:
            defs = set(defined_names(blob.content, lang))
            hits = sorted(idents & defs)
            if hits:
                score += 40 + 5 * min(len(hits), 6)
                reasons.append("defines " + ", ".join(hits[:4]))
            used = [i for i in idents if len(i) > 3 and re.search(r"\b" + re.escape(i) + r"\b", blob.content)]
            if used and not hits:
                score += min(30, 10 * len(used))
                reasons.append("uses " + ", ".join(sorted(used)[:3]))
            score += 5
        else:
            score -= 30
        if is_test_path(path):
            score -= 50
            reasons.append("existing test (read-only)")
        score -= len(blob.content) / 20000.0
        out.append((round(score, 4), path, "; ".join(reasons) or "other source"))
    out.sort(key=lambda r: (-r[0], r[1]))
    return out


def build_messages(task: Task, max_prompt_tokens: int = 5500) -> Tuple[List[Dict[str, str]], Dict[str, Any]]:
    """System + user messages for ``task`` and a summary of the context that was packed."""
    lang = _lang(task)
    fence = _FENCE.get(lang, "")
    ext = ".py" if lang == "python" else ".js"
    system = SYSTEM_PROMPT.format(lang=_LANG_NAME.get(lang, lang), fence=fence, ext=ext)
    kind = _kind(task)
    reqs = [str(r) for r in task.metadata.get("requirements") or []]
    head: List[str] = [f"## Task: {task.title.strip()}", "", task.prompt.strip(), ""]
    missing_reqs = [r for r in reqs if r.strip() and r.strip() not in task.prompt]
    if missing_reqs:
        head += ["## Acceptance criteria"] + [f"- {r}" for r in missing_reqs] + [""]
    entry = task.metadata.get("entrypoint")
    if isinstance(entry, str) and entry.strip():
        head += [f"Entry point: `{entry.strip()}`", ""]
    cmd = " ".join(str(c) for c in task.tests.command)
    head += ["## Repository", f"Language: {_LANG_NAME.get(lang, lang)}. The hidden tests are run with `{cmd}` "
             "from the repository root (they are not shown to you)."]

    ranked = rank_files(task)
    contents = {b.path.replace("\\", "/"): b.content for b in task.workspace}
    tail = ["", "## Instructions", KIND_INSTRUCTIONS.get(kind, KIND_INSTRUCTIONS["bug_fix"]),
            "Reply with the complete new content of every file you change, using the `### FILE:` format "
            "from the rules."]
    budget = max_prompt_tokens - estimate_tokens(system) - estimate_tokens("\n".join(head + tail)) - 200
    included: List[str] = []
    omitted: List[str] = []
    sections: List[str] = []
    for i, (_score, path, reason) in enumerate(ranked):
        body = contents.get(path, "")
        label = " (existing test, read-only)" if is_test_path(path) else ""
        block = f"### FILE: {path}{label}\n```{fence if path.endswith(('.py', '.js', '.mjs', '.cjs')) else ''}\n" \
                f"{body.rstrip()}\n```\n"
        cost = estimate_tokens(block)
        if i == 0 or cost <= budget:      # the most relevant file is always shown in full
            sections.append(block)
            included.append(path)
            budget -= cost
        else:
            omitted.append(path)
    listing = [f"- {p}" + (" (read-only test)" if is_test_path(p) else "") + ("" if p in included else " (not shown)")
               for _s, p, _r in sorted(ranked, key=lambda r: r[1])[:MAX_LISTED_FILES]]
    if len(ranked) > MAX_LISTED_FILES:
        listing.append(f"- ... {len(ranked) - MAX_LISTED_FILES} more files")
    user = "\n".join(head + ["Files:"] + listing + ["", "## Relevant files", ""]) + "\n".join(sections) + \
        "\n".join(tail) + "\n"
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    est = estimate_tokens(system) + estimate_tokens(user)
    meta = {"prompt_version": PROMPT_VERSION, "files_included": included, "files_omitted": omitted,
            "est_prompt_tokens": est, "budget_tokens": max_prompt_tokens, "over_budget": est > max_prompt_tokens,
            "ranking": [{"path": p, "score": s, "why": r} for s, p, r in ranked[:12]]}
    return messages, meta


def workspace_language_paths(workspace: Sequence[FileBlob], language: str) -> List[str]:
    exts = (".py",) if language == "python" else (".js", ".mjs", ".cjs")
    return sorted(b.path for b in workspace if b.path.endswith(exts) and not is_test_path(b.path))
