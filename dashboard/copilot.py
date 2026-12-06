"""FORGE copilot ("JARVIS"): grounded question answering over a ForgeBench run.

Architecture (works with no model, fully deterministic and testable):

1. ``parse(question, run)`` -> :class:`Query`: a rule-based intent parser that also extracts
   entities (language, kind, tier, difficulty, generator, bug type, domain, solver, task ids).
2. ``answer(run, query, store)`` -> dict: a query engine over the run data (``dashboard.analytics``).
   Every number placed in the answer text is first registered as a *fact* (label, raw value,
   display string), so the grounding test can check that each number in the text comes from the
   run. Tasks are cited inline as ``[[task:<id>]]`` tokens; the UI turns them into links.
3. Optional phrasing: if a local Ollama server answers on ``127.0.0.1:11434`` with an installed
   model, ``/copilot/phrase`` asks it to re-word the engine answer. The reply is accepted only if
   every number in it already appears in the engine answer (otherwise it is dropped silently).

Routes (APIRouter, included by ``dashboard.app``)::

    GET  /api/copilot/status                    engine + local-model availability, suggestions
    POST /api/runs/{run_id}/copilot/ask         {"question": str} -> grounded answer
    POST /api/runs/{run_id}/copilot/phrase      {"question": str} -> optional model phrasing
    GET  /api/runs/{run_id}/copilot/tour        narrated demo tour, captions built from run data
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import analytics as A
from .store import CONTROL_SOLVERS, Run, RunStore, as_dict, as_list

router = APIRouter(tags=["copilot"])

MAX_QUESTION = 500
OLLAMA_URL = os.environ.get("FB_OLLAMA_URL", "http://127.0.0.1:11434")
TIERS = ("surface", "structural", "semantic")
DIFFICULTIES = ("easy", "medium", "hard", "unsolved", "uncalibrated")

SUGGESTIONS = [
    "How does ForgeBench meet the track requirements?",
    "Show the hardest JavaScript bug fixes",
    "Why was the leakage task rejected?",
    "Which tasks did qwen fail?",
    "Compare surface vs semantic variants",
    "Explain the proof gate",
    "How many Python feature tasks are there?",
    "Is the dataset reproducible?",
    "Show the flagship task",
]

# ------------------------------------------------------------------ entity vocabulary
LANG_WORDS = {"javascript": ("javascript", "js", "node", "nodejs", "node.js"), "python": ("python", "py")}
KIND_WORDS = {"bug_fix": ("bug fix", "bug fixes", "bug-fix", "bug-fixes", "bugfix", "bugfixes", "bugs", "bug",
                          "fix", "fixes"),
              "feature": ("feature", "features", "implement", "implementation", "new functionality")}
GEN_WORDS = {"repo_bug": ("repo_bug", "repo bug", "repo-bug", "repo bugs"),
             "repo_feature": ("repo_feature", "repo feature", "repo-feature", "repo features"),
             "git_miner": ("git_miner", "git miner", "git-miner", "mined", "git history", "commit history"),
             "synthetic": ("synthetic",),
             "spec": ("spec generator", "spec tasks", "from spec", "from-spec", "spec")}
CONCEPTS = {
    "proof_gate": ("proof gate", "proof-gate", "validation gate", "validity", "validated", "proof"),
    "mutation": ("mutation", "mutants", "mutant"),
    "variants": ("variant", "variants", "tier", "tiers", "variation", "variator"),
    "calibration": ("calibration", "calibrate", "irt", "item response", "pass@k", "pass at k", "difficulty"),
    "contamination": ("contamination", "contaminated", "memorisation", "memorization", "humaneval", "mbpp",
                      "near-duplicate", "near duplicate"),
    "determinism": ("determinism", "deterministic", "reproducible", "reproducibility", "repeatable", "sha",
                    "seed", "hash"),
    "certificate": ("certificate", "certificates", "certified"),
    "families": ("family", "families"),
    "acceptance": ("acceptance criteria", "acceptance criterion", "traceability", "requirements", "ac coverage"),
    "amplification": ("amplification", "amplify", "amplifier", "amplified"),
}
STOPWORDS = set("""a an the of to in on for and or is are was were be been by with what which who whom why how
show list find give me all any tasks task please did do does that this those these there their it its from
about tell explain hardest easiest most least than vs versus compare between many much count number""".split())
_ID_RE = re.compile(r"\b([a-z][a-z_]*-[0-9a-f]{6,})\b", re.I)
_NUM_RE = re.compile(r"\d+(?:[.,]\d+)*")
# names that contain digits but are not measurements
_NAME_RE = re.compile(r"SHA-256|Track 01|pass@k|qwen2\.5:7b|HumanEval|MBPP", re.I)


# ------------------------------------------------------------------ formatting
def fmt_int(n: int) -> str:
    return f"{int(n):,}"


def fmt_pct(x: Optional[float]) -> str:
    if x is None:
        return "n/a"
    v = round(float(x) * 100, 1)
    return f"{int(v)}%" if float(v).is_integer() else f"{v}%"


def fmt_float(x: Optional[float], nd: int = 3, signed: bool = False) -> str:
    if x is None:
        return "n/a"
    s = f"{float(x):+.{nd}f}" if signed else f"{float(x):.{nd}f}"
    return s


def numbers_in(text: str) -> List[str]:
    """Number tokens in ``text`` with citation tokens removed (used by the grounding checks)."""
    stripped = re.sub(r"\[\[task:[^\]]+\]\]", " ", text or "")
    stripped = _NAME_RE.sub(" ", stripped)
    return [m.group(0).replace(",", "") for m in _NUM_RE.finditer(stripped)]


def _has_word(text: str, word: str) -> bool:
    return re.search(r"(?<![a-z0-9_])" + re.escape(word) + r"(?![a-z0-9_])", text) is not None


# ------------------------------------------------------------------ query model
@dataclass
class Query:
    text: str
    norm: str
    intent: str = "help"
    language: Optional[str] = None
    kind: Optional[str] = None
    tiers: List[str] = field(default_factory=list)
    difficulty: Optional[str] = None
    generator: Optional[str] = None
    bug_type: Optional[str] = None
    domain: Optional[str] = None
    origin: Optional[str] = None
    solver_word: Optional[str] = None
    task_ids: List[str] = field(default_factory=list)
    concept: Optional[str] = None
    compare_dim: Optional[str] = None
    compare_values: List[str] = field(default_factory=list)
    limit: int = 8
    keywords: List[str] = field(default_factory=list)
    track: List[str] = field(default_factory=list)

    def filters(self) -> Dict[str, Any]:
        out = {"language": self.language, "kind": self.kind, "difficulty": self.difficulty,
               "generator": self.generator, "bug_type": self.bug_type, "domain": self.domain,
               "origin": self.origin, "tier": self.tiers[0] if len(self.tiers) == 1 else None}
        return {k: v for k, v in out.items() if v}

    def entities(self) -> Dict[str, Any]:
        return {"filters": self.filters(), "tiers": self.tiers, "solver": self.solver_word,
                "task_ids": self.task_ids, "concept": self.concept, "compare": self.compare_dim,
                "compare_values": self.compare_values}


def _find_any(text: str, table: Dict[str, Sequence[str]]) -> List[str]:
    hits: List[Tuple[int, str]] = []
    for key, words in table.items():
        for w in words:
            m = re.search(r"(?<![a-z0-9_])" + re.escape(w) + r"(?![a-z0-9_])", text)
            if m:
                hits.append((m.start(), key))
                break
    return [k for _, k in sorted(hits)]


def solver_names(run: Run) -> List[str]:
    names = set()
    for cal in run.calibrations.values():
        for a in as_list(cal.get("attempts")):
            if isinstance(a, dict) and a.get("solver"):
                names.add(str(a["solver"]))
    return sorted(names)


def _is_control(solver: str) -> bool:
    return solver.split(":")[0] in CONTROL_SOLVERS


SOLVER_HINTS = ("qwen", "llama", "mistral", "deepseek", "gpt", "claude", "gemma", "phi", "codellama", "starcoder",
                "ollama", "heuristic", "null", "reference", "llm", "model", "ai model", "the model")


def _solver_word(text: str) -> Optional[str]:
    for w in SOLVER_HINTS:
        if _has_word(text, w) or (w in ("qwen", "llama", "gpt", "gemma", "phi") and re.search(re.escape(w) + r"[\w.:-]*", text)):
            return w
    return None


def resolve_solver(run: Run, word: Optional[str]) -> Optional[str]:
    """Map a solver word ('qwen', 'model', 'heuristic') to a solver name in ``run`` (or None)."""
    if not word:
        return None
    names = solver_names(run)
    for n in names:
        if word in n.lower():
            return n
    if word in ("llm", "model", "ai model", "the model", "ollama"):
        real = [n for n in names if not _is_control(n) and n != "heuristic"]
        return real[0] if real else None
    return None


def parse(question: str, run: Optional[Run] = None) -> Query:
    text = " ".join(str(question or "").split())[:MAX_QUESTION]
    norm = text.lower().replace("’", "'")
    q = Query(text=text, norm=norm)
    t = norm

    # --- entities
    langs = _find_any(t, LANG_WORDS)
    kinds = _find_any(t, KIND_WORDS)
    gens = _find_any(t, GEN_WORDS)
    q.tiers = [x for x in sorted(TIERS, key=lambda w: t.find(w)) if _has_word(t, x)]
    diffs = [d for d in ("easy", "medium", "hard", "unsolved") if _has_word(t, d)]
    q.language = langs[0] if len(langs) == 1 else None
    q.kind = kinds[0] if len(kinds) == 1 else None
    q.generator = gens[0] if len(gens) == 1 else None
    q.difficulty = diffs[0] if len(diffs) == 1 else None
    if _has_word(t, "variants") or _has_word(t, "variant tasks"):
        q.origin = "variant"
    if re.search(r"\b(base|original|parent) tasks?\b", t):
        q.origin = "base"
    q.solver_word = _solver_word(t)
    q.task_ids = [m.group(1).lower() for m in _ID_RE.finditer(text)]
    m = re.search(r"\b(?:top|first|show me|list)\s+(\d{1,3})\b", t) or re.search(r"\b(\d{1,3})\s+(?:hardest|easiest|tasks)\b", t)
    if m:
        q.limit = max(1, min(25, int(m.group(1))))
    concepts = _find_any(t, CONCEPTS)
    q.concept = concepts[0] if concepts else None

    if run is not None:
        rows = A.all_rows(run)
        for fld in ("bug_type", "domain"):
            vals = sorted({str(r[fld]) for r in rows if r.get(fld)}, key=len, reverse=True)
            for v in vals:
                if len(v) >= 3 and _has_word(t, v.lower()) and v.lower() not in ("type", "mined", "string", "return"):
                    setattr(q, fld, v)
                    break
        # partial ids ("variant-0d2de0") resolve when unique
        resolved = []
        for tid in q.task_ids:
            if tid in run.tasks:
                resolved.append(tid)
                continue
            cands = [k for k in run.tasks if k.startswith(tid)]
            resolved.append(cands[0] if len(cands) == 1 else tid)
        q.task_ids = resolved
        if "flagship" in t or "discount code" in t:
            fl = A._flagship(run)
            if fl and fl["id"] not in q.task_ids and not q.task_ids:
                q.task_ids = [fl["id"]]

    # --- comparisons
    is_compare = bool(re.search(r"\b(compare|comparison|vs\.?|versus|difference between|differ)\b", t))
    if is_compare:
        if len(q.tiers) >= 2 or ("tier" in t) or (q.origin == "variant" and len(q.tiers) != 1):
            q.compare_dim, q.compare_values = "tier", q.tiers if len(q.tiers) >= 2 else list(TIERS)
            q.origin = None
        elif len(langs) >= 2 or "language" in t:
            q.compare_dim, q.compare_values = "language", langs if len(langs) >= 2 else []
            q.language = None
        elif len(kinds) >= 2 or ("kind" in t):
            q.compare_dim, q.compare_values = "kind", kinds if len(kinds) >= 2 else []
            q.kind = None
        elif len(gens) >= 2 or "generator" in t:
            q.compare_dim, q.compare_values = "generator", gens if len(gens) >= 2 else []
            q.generator = None
        elif q.origin or "base" in t:
            q.compare_dim, q.compare_values = "origin", ["base", "variant"]
            q.origin = None
        elif len(diffs) >= 2:
            q.compare_dim, q.compare_values = "difficulty", diffs
            q.difficulty = None

    q.keywords = [w for w in re.findall(r"[a-z][a-z0-9_]{3,}", t) if w not in STOPWORDS][:6]
    q.intent = _intent(q)
    return q


def _intent(q: Query) -> str:
    t = q.norm
    if not t.strip() or re.fullmatch(r"(help|\?|what can you do\??|hi|hello|hey jarvis|jarvis|commands)", t.strip()):
        return "help"
    explain = bool(re.search(r"\b(explain|what is|what's|whats|what are|how does|how do|define|meaning of|tell me about|why do)\b", t))
    rejectish = bool(re.search(r"\b(reject\w*|leak\w*|dropped|fail(ed)? the (proof )?gate|did not pass|didn't pass)\b", t))
    failish = bool(re.search(r"\b(fail\w*|couldn't|could not|didn't solve|did not solve|miss\w*|unsolved by|not solve)\b", t))
    solveish = bool(re.search(r"\b(solve\w*|pass\w*|succeed\w*|got right|crack\w*)\b", t))
    trackish = re.search(r"\b(track|hackathon|judg\w*|problem statement)\b|\bmeet\w* (the |all |its |every )?(track )?"
                         r"requirements?\b|\bhow does (it|forgebench|this) meet\b|\bsatisf\w+ (the )?(track|requirements?)\b", t)
    asks_property = (
        re.search(r"\b(is|are|how) (it|forgebench|the dataset|the data|the tasks|this|the benchmark|the factory|"
                  r"the challenges|its challenges|tasks)( \w+)? (different|diverse|reliable|repeatable|reproducible|"
                  r"deterministic|trustworthy)\b", t)
        or re.search(r"\b(from|on|of) (an |a |the )?(existing|real) (codebase|code ?base|repo\w*|code)\b", t)
        or re.search(r"\bwhere do (the )?tasks come from\b", t))
    if (trackish or asks_property) and not q.task_ids:
        keys = _find_any(t, TRACK_WORDS)
        if trackish and not asks_property and len(keys) <= 2:
            # "meet the track requirements" names requirements/tests generically: answer the whole track
            keys = [k for k in keys if k not in ("requirements", "reference_tests")] or (
                keys if re.search(r"\b(acceptance|reference)\b", t) else [])
        q.track = [k for k in TRACK_ORDER if k in keys] or list(TRACK_ORDER)
        return "track"
    if q.compare_dim:
        return "compare"
    if q.task_ids:
        if rejectish or "why" in t:
            return "why_rejected"
        if re.search(r"\b(family|variants? of|siblings|children)\b", t):
            return "family"
        return "task"
    if rejectish:
        return "rejections"
    if q.solver_word and failish:
        return "solver_failures"
    if q.solver_word and solveish and not re.search(r"\bpass rate\b", t):
        return "solver_solved"
    if explain and q.concept:
        return "explain"
    if re.search(r"\b(hardest|most difficult|toughest|hard ones|hard tasks|most challenging)\b", t):
        return "hardest"
    if re.search(r"\b(easiest|simplest|least difficult)\b", t):
        return "easiest"
    if re.search(r"\b(weakest|lowest mutation|weak tests?|strongest|highest mutation)\b", t):
        return "mutation_rank"
    if q.solver_word or re.search(r"\b(leaderboard|pass rate|solver ladder|models?|solvers?)\b", t):
        return "solvers"
    if q.concept == "contamination":
        return "contamination"
    if q.concept == "determinism":
        return "determinism"
    if q.concept and explain is False and re.search(r"\b(how|what|why)\b", t):
        return "explain"
    if re.search(r"\b(summary|summari[sz]e|overview|headline|status|big picture|this run|the run|dataset)\b", t) \
            and not (q.filters() or re.search(r"\b(how many|count|show|list|which)\b", t)):
        return "overview"
    if q.filters() or re.search(r"\b(how many|count|number of|show|list|find|which tasks|give me)\b", t):
        return "list"
    if q.concept:
        return "explain"
    return "search"


# ------------------------------------------------------------------ answer builder
class Facts:
    """Registers every number / quoted run string placed in generated text (for grounding checks)."""

    def __init__(self) -> None:
        self.facts: List[Dict[str, Any]] = []

    def _fact(self, label: str, value: Any, display: str) -> str:
        self.facts.append({"label": label, "value": value, "display": display})
        return display

    def n(self, label: str, value: Any) -> str:
        return self._fact(label, value, fmt_int(value))

    def p(self, label: str, value: Optional[float]) -> str:
        return self._fact(label, value, fmt_pct(value))

    def f(self, label: str, value: Optional[float], nd: int = 3, signed: bool = False) -> str:
        return self._fact(label, value, fmt_float(value, nd, signed))

    def quote(self, label: str, s: Any) -> str:
        """Text copied verbatim from the run (titles, reasons, hashes): registered as a fact."""
        return self._fact(label, s, str(s))


class Answer(Facts):
    def __init__(self, run: Run, q: Query, intent: str) -> None:
        super().__init__()
        self.run, self.q, self.intent = run, q, intent
        self.title = ""
        self.parts: List[str] = []
        self.citations: Dict[str, Dict[str, Any]] = {}
        self.actions: List[Dict[str, str]] = []
        self.table: Optional[Dict[str, Any]] = None
        self.suggestions: List[str] = []
        self.notes: List[str] = []

    def cite(self, tid: str, detail: str = "") -> str:
        row = A.rows_by_id(self.run).get(tid) or {}
        if tid not in self.citations:
            self.citations[tid] = {"id": tid, "title": row.get("title") or tid, "detail": detail,
                                   "href": self.href(f"/task/{tid}"), "status": row.get("status"),
                                   "kind": row.get("kind"), "language": row.get("language")}
        elif detail and not self.citations[tid]["detail"]:
            self.citations[tid]["detail"] = detail
        return f"[[task:{tid}]]"

    def href(self, path: str, params: Optional[Dict[str, Any]] = None) -> str:
        qs: Dict[str, Any] = {"run": self.run.id}
        for k, v in (params or {}).items():
            if v:
                qs[k] = v
        return path + "?" + "&".join(f"{k}={_qs(str(v))}" for k, v in qs.items())

    def action(self, label: str, path: str, params: Optional[Dict[str, Any]] = None) -> None:
        self.actions.append({"label": label, "href": self.href(path, params)})

    def say(self, line: str) -> None:
        self.parts.append(line)

    def to_dict(self) -> Dict[str, Any]:
        text = "\n\n".join(p for p in self.parts if p)
        return {"run_id": self.run.id, "question": self.q.text, "intent": self.intent, "title": self.title,
                "text": text, "speech": speech_text(text, self.citations), "facts": self.facts,
                "citations": list(self.citations.values()), "actions": self.actions[:8], "table": self.table,
                "suggestions": self.suggestions[:4], "entities": self.q.entities(), "notes": self.notes,
                "source": "engine"}


def _qs(v: str) -> str:
    from urllib.parse import quote

    return quote(v, safe=",:")


def speech_text(text: str, citations: Dict[str, Dict[str, Any]]) -> str:
    def repl(m: "re.Match[str]") -> str:
        return "this task"

    s = re.sub(r"\[\[task:[^\]]+\]\]", repl, text)
    s = s.replace("**", "").replace("`", "")
    s = re.sub(r"^\s*-\s+", "", s, flags=re.M)
    return " ".join(s.split())[:600]


# ------------------------------------------------------------------ data helpers
def dataset_rows(run: Run) -> List[Dict[str, Any]]:
    rows = A.all_rows(run)
    shipped = [r for r in rows if r["status"] == "exported"]
    return shipped or [r for r in rows if r["valid"]] or rows


def apply_filters(rows: Iterable[Dict[str, Any]], flt: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        ok = True
        for k, v in flt.items():
            if k == "origin":
                val = "variant" if r.get("origin") == "variant" else "base"
            else:
                val = r.get(k)
            if str(val) != str(v):
                ok = False
                break
        if ok:
            out.append(r)
    return out


def filter_phrase(q: Query) -> str:
    bits = []
    if q.difficulty:
        bits.append(q.difficulty)
    if q.language:
        bits.append({"javascript": "JavaScript", "python": "Python"}.get(q.language, q.language))
    if len(q.tiers) == 1:
        bits.append(q.tiers[0])
    if q.generator:
        bits.append(f"{q.generator}-generated")
    if q.domain:
        bits.append(q.domain)
    if q.bug_type:
        bits.append(f"{q.bug_type}-bug")
    noun = {"bug_fix": "bug-fix tasks", "feature": "feature tasks"}.get(q.kind or "", "tasks")
    if q.origin == "variant":
        noun = noun.replace("tasks", "variants")
    elif q.origin == "base":
        noun = "base " + noun
    return " ".join(bits + [noun])


def explorer_params(q: Query) -> Dict[str, str]:
    f = q.filters()
    out = {k: v for k, v in f.items() if k in ("language", "kind", "difficulty", "generator", "bug_type", "domain",
                                                  "tier")}
    if f.get("origin") == "variant":
        out["origin"] = "variant"
    return out


def best_attempt(run: Run, tid: str) -> Optional[Dict[str, Any]]:
    """Closest non-control attempt: (solver, tests_passed, tests_total, pass_fraction)."""
    det = as_dict(as_dict(run.calibrations.get(tid)).get("details"))
    best = None
    for name, blk in as_dict(det.get("solvers")).items():
        blk = as_dict(blk)
        if blk.get("control") or _is_control(name):
            continue
        for a in as_list(blk.get("attempts")):
            a = as_dict(a)
            tp, tf = a.get("tests_passed"), a.get("tests_failed")
            if not isinstance(tp, int) or not isinstance(tf, int) or tp + tf == 0:
                continue
            frac = tp / (tp + tf)
            if best is None or frac > best["fraction"]:
                best = {"solver": name, "passed_tests": tp, "total_tests": tp + tf, "fraction": frac,
                        "solved": bool(a.get("passed"))}
    return best


def solver_outcomes(run: Run, solver: str) -> Dict[str, Tuple[int, int]]:
    out: Dict[str, List[int]] = {}
    for tid, cal in run.calibrations.items():
        for a in as_list(cal.get("attempts")):
            if isinstance(a, dict) and str(a.get("solver")) == solver:
                c = out.setdefault(tid, [0, 0])
                c[0] += 1 if a.get("passed") else 0
                c[1] += 1
    return {k: (v[0], v[1]) for k, v in out.items()}


def hardness_key(run: Run, r: Dict[str, Any]) -> Tuple[float, float, float, float, str]:
    b = r.get("irt_b")
    ba = best_attempt(run, r["id"])
    frac = ba["fraction"] if ba else 1.0
    pr = r.get("pass_rate")
    return (-(b if b is not None else -99.0), pr if pr is not None else 1.0, frac,
            -(r.get("n_tests") or 0), r["id"])


# ------------------------------------------------------------------ intents
def _help(a: Answer) -> None:
    a.title = "FORGE copilot"
    a.say("I answer questions about this run using only its own data, and I cite the tasks I use. "
          "Try one of the questions below, or ask about a task by its id.")
    a.suggestions = list(SUGGESTIONS)


def _search(a: Answer) -> None:
    run, q = a.run, a.q
    rows = dataset_rows(run)
    hits = []
    for r in rows:
        t = run.tasks.get(r["id"]) or {}
        hay = f"{r['title']} {r.get('domain') or ''} {' '.join(r.get('tags') or [])} {t.get('prompt', '')[:400]}".lower()
        score = sum(1 for k in q.keywords if k in hay)
        if score:
            hits.append((score, r))
    hits.sort(key=lambda x: (-x[0], x[1]["id"]))
    a.title = "Search"
    if not hits:
        a.say("I could not match that question to the run data, so I will not guess. "
              "Try one of the suggested questions.")
        a.suggestions = list(SUGGESTIONS)
        return
    top = [r for _, r in hits[: q.limit]]
    a.say(f"I did not recognise a specific question, so I searched task titles and prompts. "
          f"{a.n('matching tasks', len(hits))} tasks match your words; the closest are:")
    a.say("\n".join(f"- {a.cite(r['id'])}" for r in top))
    a.action("Open matches in the explorer", "/tasks", {"q": q.keywords[0] if q.keywords else ""})
    a.suggestions = SUGGESTIONS[:4]


def _overview(a: Answer) -> None:
    run = a.run
    ov = A.overview(run, {})
    k = ov["kpis"]
    rows = dataset_rows(run)
    a.title = "Run overview"
    val = k["validity"]
    kinds = Counter(r["kind"] for r in rows if r["kind"])
    langs = Counter(r["language"] for r in rows if r["language"])
    base = sum(1 for r in rows if r["origin"] != "variant")
    a.say(f"Run `{a.quote('run id', run.id)}` ships **{a.n('tasks exported', len(rows))}** tasks "
          f"({a.n('base tasks', base)} base tasks and {a.n('variants', len(rows) - base)} variants). "
          + (f"{a.n('valid candidates', val['valid'])} of {a.n('candidates checked', val['checked'])} candidates passed the proof gate "
             f"({a.p('validity yield', val['yield'])})." if val.get("valid") is not None and val.get("checked") else ""))
    mix = ", ".join(f"{a.n(f'{x} tasks', c)} {x.replace('_', '-')}" for x, c in kinds.most_common())
    lmix = ", ".join(f"{a.n(f'{x} tasks', c)} {x}" for x, c in langs.most_common())
    a.say(f"- Mix: {mix}; {lmix}.")
    if k["mutation"].get("mean") is not None:
        a.say(f"- Test strength: mean mutation score {a.f('mean mutation score', k['mutation']['mean'])}.")
    det = k["determinism"]
    if det.get("tasks_sha256"):
        a.say(f"- Reproducible: seed {a.quote('seed', det.get('seed'))}, tasks.jsonl SHA-256 "
              f"`{a.quote('tasks sha256 (first 12)', str(det['tasks_sha256'])[:12])}…`"
              + (" matches the recorded hash." if det.get("match") else "."))
    fl = ov.get("flagship")
    if fl:
        a.say(f"- Flagship task: {a.cite(fl['id'], 'flagship')}.")
    a.action("Open overview", "/")
    a.action("Open evidence", "/evidence")
    a.suggestions = ["Explain the proof gate", "Show the hardest JavaScript bug fixes", "Compare surface vs semantic variants"]


def _list(a: Answer, rank: Optional[str] = None) -> None:
    run, q = a.run, a.q
    rows = apply_filters(dataset_rows(run), q.filters())
    phrase = filter_phrase(q)
    if rank == "hardest":
        rows.sort(key=lambda r: hardness_key(run, r))
        a.title = f"Hardest {phrase}"
    elif rank == "easiest":
        rows.sort(key=lambda r: hardness_key(run, r), reverse=True)
        a.title = f"Easiest {phrase}"
    elif rank == "weakest":
        rows = [r for r in rows if r.get("mutation_score") is not None]
        rows.sort(key=lambda r: (r["mutation_score"], r["id"]))
        a.title = f"Weakest test suites among {phrase}"
    elif rank == "strongest":
        rows = [r for r in rows if r.get("mutation_score") is not None]
        rows.sort(key=lambda r: (-r["mutation_score"], r["id"]))
        a.title = f"Strongest test suites among {phrase}"
    else:
        rows.sort(key=lambda r: (r["origin"] == "variant", r["id"]))
        a.title = phrase[:1].upper() + phrase[1:]
    total = len(rows)
    params = explorer_params(q)
    if not total:
        a.say(f"This run has no {phrase}. Nothing to show.")
        a.suggestions = ["Summarize this run", "Compare python vs javascript"]
        return
    all_n = len(dataset_rows(run))
    if q.filters():
        a.say(f"This run ships **{a.n('matching tasks', total)}** {phrase} (of {a.n('tasks exported', all_n)} tasks).")
    else:
        a.say(f"Across all **{a.n('tasks exported', all_n)}** shipped tasks:")
    top = rows[: q.limit]
    if rank in ("hardest", "easiest"):  # one task per family first, so the list is not five copies of one bug
        seen, first, rest = set(), [], []
        for r in rows:
            (rest if r["family_id"] in seen else first).append(r)
            seen.add(r["family_id"])
        top = (first + rest)[: q.limit]
    lines = []
    tbl = []
    for r in top:
        ba = best_attempt(run, r["id"])
        bits = [f"{r['kind'].replace('_', '-') if r['kind'] else '?'}"]
        if rank in ("hardest", "easiest"):
            if r.get("irt_b") is not None:
                bits.append(f"IRT difficulty {a.f('irt b', r['irt_b'], 2, True)}")
            if r.get("pass_rate") is not None:
                bits.append(f"solved by {a.p('model pass rate', r['pass_rate'])} of graded attempts")
            if ba:
                bits.append(f"closest attempt passed {a.n('tests passed', ba['passed_tests'])}/{a.n('tests total', ba['total_tests'])} tests")
        elif rank in ("weakest", "strongest"):
            bits.append(f"mutation score {a.f('mutation score', r['mutation_score'], 2)}")
        else:
            if r.get("mutation_score") is not None:
                bits.append(f"mutation {a.f('mutation score', r['mutation_score'], 2)}")
            bits.append(r.get("difficulty") or "uncalibrated")
        lines.append(f"- {a.cite(r['id'])} — {', '.join(bits)}")
        tbl.append([r["id"], r["title"], r.get("language"), r.get("kind"), r.get("difficulty"), r.get("irt_b"),
                    r.get("pass_rate"), r.get("mutation_score"),
                    f"{ba['passed_tests']}/{ba['total_tests']}" if ba else None])
    a.say("\n".join(lines))
    if rank in ("hardest", "easiest"):
        a.say("Ranking: IRT difficulty first, then the share of graded solver attempts that passed, then how close the "
              "best non-oracle attempt came (hidden tests passed).")
    a.table = {"columns": ["id", "title", "language", "kind", "difficulty", "irt_b", "pass_rate", "mutation_score",
                           "closest_attempt"], "rows": tbl}
    a.action(f"Open these {phrase} in the explorer", "/tasks", params)
    a.action("Build a dataset from this filter", "/builder", params)
    a.suggestions = ["Why was the leakage task rejected?", "Compare surface vs semantic variants"]


def _task(a: Answer) -> None:
    run, tid = a.run, a.q.task_ids[0]
    r = A.rows_by_id(run).get(tid)
    a.title = f"Task {tid}"
    if r is None:
        a.say(f"Task `{a.quote('task id', tid)}` is not in run `{a.quote('run id', run.id)}`.")
        return
    rep = run.reports.get(tid) or {}
    a.say(f"{a.cite(tid)} is a {r['language']} {str(r['kind']).replace('_', '-')} task "
          f"({'variant, ' + str(r['tier']) + ' tier' if r['origin'] == 'variant' else 'base task'}) from the "
          f"{r.get('generator') or 'unknown'} generator. Status: **{r['status']}**.")
    facts = []
    if r.get("n_requirements"):
        facts.append(f"{a.n('acceptance criteria', r['n_requirements'])} acceptance criteria")
    if r.get("n_tests"):
        facts.append(f"{a.n('hidden test ids', r['n_tests'])} hidden test ids")
    if rep.get("mutants_total"):
        facts.append(f"tests killed {a.n('mutants killed', rep.get('mutants_killed') or 0)} of "
                     f"{a.n('mutants total', rep['mutants_total'])} mutants")
    if r.get("pass_rate") is not None:
        facts.append(f"graded solver pass rate {a.p('pass rate', r['pass_rate'])}")
    if r.get("irt_b") is not None:
        facts.append(f"IRT difficulty {a.f('irt b', r['irt_b'], 2, True)}")
    if facts:
        a.say("- " + "\n- ".join(facts))
    if r["status"] in ("rejected", "invalid"):
        _why(a, intro=False)
    if r.get("children"):
        a.say(f"It has {a.n('variants', r['children'])} variants in its family.")
        a.action("Open its family tree", f"/families/{r['family_id']}")
    a.action("Open task detail", f"/task/{tid}")
    a.suggestions = [f"Why was {tid} rejected?", "Explain the proof gate"]


def _why(a: Answer, intro: bool = True) -> None:
    run, tid = a.run, a.q.task_ids[0]
    r = A.rows_by_id(run).get(tid)
    if intro:
        a.title = f"Why {tid}?"
    if r is None:
        a.say(f"Task `{a.quote('task id', tid)}` is not in run `{a.quote('run id', run.id)}`.")
        return
    rej = run.rejected.get(tid) or []
    rep = run.reports.get(tid)
    reasons = [str(x) for x in as_list(rej[-1].get("reasons"))] if rej else [str(x) for x in as_list((rep or {}).get("reasons"))]
    if r["status"] in ("rejected", "invalid") or rej:
        stage = (rej[-1].get("stage") if rej else None) or "validate"
        if intro:
            a.say(f"{a.cite(tid, 'rejected')} was **rejected** at the `{a.quote('stage', stage)}` stage, so it never "
                  "reached the export.")
        a.say("Reason" + ("s" if len(reasons) > 1 else "") + ":\n" +
              "\n".join(f"- {a.quote('reason', x)}" for x in reasons[:4]))
        if any("leak" in x.lower() for x in reasons):
            a.say("Leakage means the prompt or workspace would hand the answer (or the hidden tests) to the solver, "
                  "so the task cannot measure skill. The proof gate drops such tasks automatically.")
        a.action("Open the rejected task", f"/task/{tid}")
        a.action("See all rejections in the explorer", "/tasks", {"status": "rejected"})
    else:
        rep = rep or {}
        a.say(f"{a.cite(tid)} was **not rejected**: it passed the proof gate (status {r['status']}).")
        checks = []
        if rep.get("reference_passes") is not None:
            checks.append(f"reference solution passes: {'yes' if rep.get('reference_passes') else 'no'}")
        if rep.get("original_fails") is not None:
            checks.append(f"starting code fails the hidden tests: {'yes' if rep.get('original_fails') else 'no'}")
        if rep.get("flaky") is not None:
            checks.append(f"flaky: {'yes' if rep.get('flaky') else 'no'}")
        if rep.get("mutants_total"):
            checks.append(f"mutation score {a.f('mutation score', A.mutation_score_of(rep) if hasattr(A, 'mutation_score_of') else rep.get('mutation_score'), 2)} "
                          f"({a.n('mutants killed', rep.get('mutants_killed') or 0)}/{a.n('mutants total', rep['mutants_total'])} mutants killed)")
        if checks:
            a.say("- " + "\n- ".join(checks))
        a.action("Open task detail", f"/task/{tid}")


def _rejections(a: Answer) -> None:
    run = a.run
    rej = A._rejections(run)
    a.title = "Rejected by the proof gate"
    if not rej:
        a.say(f"Nothing was rejected in run `{a.quote('run id', run.id)}`: every candidate passed the proof gate.")
        a.suggestions = ["Explain the proof gate"]
        return
    by_reason = Counter(r["reason"] for r in rej)
    by_origin = Counter("variant" if r.get("origin") == "variant" else "base" for r in rej)
    a.say(f"The proof gate rejected **{a.n('rejected tasks', len(rej))}** candidates in this run "
          f"({', '.join(f'{a.n(o + ' rejected', c)} {o}' for o, c in sorted(by_origin.items()))}). "
          f"By reason: {', '.join(f'{a.quote('reason key', k)} {a.n(k + ' count', c)}' for k, c in by_reason.most_common())}. "
          "None of them reached the export.")
    lines = []
    for r in sorted(rej, key=lambda x: x["task_id"])[: a.q.limit]:
        lines.append(f"- {a.cite(r['task_id'], 'rejected')} — {a.quote('reason', r['full_reason'][:220])}")
    a.say("\n".join(lines))
    if a.q.task_ids:
        pass
    a.action("See rejections in the explorer", "/tasks", {"status": "rejected"})
    a.action("How the proof gate works", "/evidence")
    a.suggestions = [f"Why was {rej[0]['task_id']} rejected?", "Explain the proof gate"]


def _find_run_with_solver(store: Optional[RunStore], word: str, exclude: str) -> Optional[Run]:
    if store is None:
        return None
    for rid in store.list_ids():
        if rid == exclude:
            continue
        try:
            other = store.get(rid)
        except Exception:  # noqa: BLE001
            continue
        if resolve_solver(other, word):
            return other
    return None


def _solver_tasks(a: Answer, store: Optional[RunStore], want_pass: bool) -> None:
    run, q = a.run, a.q
    solver = resolve_solver(run, q.solver_word)
    if solver is None:
        other = _find_run_with_solver(store, q.solver_word or "", run.id)
        if other is None:
            a.title = "Solver not found"
            a.say(f"No run here has attempts by a solver matching “{a.quote('solver word', q.solver_word)}”. "
                  f"Solvers in this run: {', '.join(a.quote('solver', s) for s in solver_names(run)) or 'none'}.")
            return
        a.notes.append(f"switched to run {other.id}")
        a.say(f"Run `{a.quote('run id', run.id)}` has no attempts by that solver, so this answer uses run "
              f"`{a.quote('run id', other.id)}`, which does.")
        a.run = other
        run = other
        solver = resolve_solver(run, q.solver_word)
    assert solver is not None
    outcomes = solver_outcomes(run, solver)
    rows = A.rows_by_id(run)
    flt = q.filters()
    ids = [tid for tid in outcomes if tid in rows and apply_filters([rows[tid]], flt)]
    hit = sorted([tid for tid in ids if (outcomes[tid][0] > 0) == want_pass],
                 key=lambda t: (rows[t]["origin"] == "variant", t))
    verb = "solved" if want_pass else "failed"
    a.title = f"Tasks {solver} {verb}"
    a.say(f"**{a.quote('solver', solver)}** attempted {a.n('attempted tasks', len(ids))} "
          f"{filter_phrase(q)} and {verb} **{a.n(verb + ' tasks', len(hit))}** of them "
          f"(pass rate {a.p('solver pass rate', sum(1 for t in ids if outcomes[t][0] > 0) / len(ids) if ids else None)}).")
    by_kind = defaultdict(lambda: [0, 0])
    for tid in ids:
        k = rows[tid].get("kind") or "?"
        by_kind[k][0] += 1 if outcomes[tid][0] > 0 else 0
        by_kind[k][1] += 1
    if len(by_kind) > 1:
        a.say("By kind: " + "; ".join(f"{k.replace('_', '-')} {a.n(k + ' solved', v[0])}/{a.n(k + ' attempted', v[1])} solved"
                                       for k, v in sorted(by_kind.items())) + ".")
    lines = []
    for tid in hit[: max(q.limit, 8)]:
        r = rows[tid]
        ba = best_attempt(run, tid)
        extra = f", closest attempt passed {a.n('tests passed', ba['passed_tests'])}/{a.n('tests total', ba['total_tests'])} tests" \
            if (ba and not want_pass and ba["solver"] == solver) else ""
        lines.append(f"- {a.cite(tid, verb)} — {str(r['kind']).replace('_', '-')}, {r['language']}"
                     + (f", {r['tier']} variant" if r.get("tier") else "") + extra)
    if lines:
        a.say("\n".join(lines))
    a.action("Open calibration", "/calibration")
    a.action("Open these tasks", "/tasks", explorer_params(q))
    a.suggestions = ["Compare surface vs semantic variants", "Is there a memorisation gap?"]


def _solvers(a: Answer) -> None:
    run = a.run
    stats = A.solver_stats(run)
    a.title = "Solver ladder"
    if not stats:
        a.say(f"Run `{a.quote('run id', run.id)}` has no calibration attempts.")
        return
    a.say("Every task is attempted by a ladder of solvers. `null` (changes nothing) must fail and `reference` "
          "(the known fix) must pass; they are controls that prove the harness works.")
    lines = []
    for s in stats:
        lines.append(f"- **{a.quote('solver', s['solver'])}**{' (control)' if s['control'] else ''}: "
                     f"{a.n(s['solver'] + ' passed', s['passed'])} / {a.n(s['solver'] + ' attempts', s['attempts'])} passed "
                     f"({a.p(s['solver'] + ' pass rate', s['pass_rate'])})")
    a.say("\n".join(lines))
    fit = A.irt(run)
    ab = {k: v for k, v in as_dict(fit.get("solver_ability")).items() if v is not None}
    if ab:
        a.say("IRT ability (higher = stronger): " + ", ".join(f"{a.quote('solver', k)} {a.f(k + ' ability', v, 2, True)}"
                                                              for k, v in sorted(ab.items())) + ".")
    a.action("Open calibration", "/calibration")
    real = [s["solver"] for s in stats if not s["control"] and s["solver"] != "heuristic"]
    a.suggestions = [f"Which tasks did {real[0].split(':')[-2] if real and ':' in real[0] else 'qwen'} fail?",
                     "Show the hardest tasks"]


def _compare(a: Answer) -> None:
    run, q = a.run, a.q
    dim = q.compare_dim or "tier"
    all_rows_ = A.all_rows(run)
    rows = apply_filters(dataset_rows(run), q.filters())
    if dim == "origin":
        def key(r: Dict[str, Any]) -> str:
            return "variant" if r["origin"] == "variant" else "base"
    else:
        def key(r: Dict[str, Any]) -> str:
            return str(r.get(dim))
    values = q.compare_values or sorted({key(r) for r in rows if r.get(dim) or dim == "origin"})
    a.title = f"Compare by {dim}: " + " vs ".join(values)
    graded = [s for s in solver_names(run) if not _is_control(s)]
    matrix = A._attempt_matrix(run)
    lines, tbl = [], []
    for v in values:
        grp = [r for r in rows if key(r) == v]
        cands = [r for r in all_rows_ if (key(r) == v) and r["status"] in ("exported", "rejected", "invalid", "valid")]
        ms = [r["mutation_score"] for r in grp if r.get("mutation_score") is not None]
        dist = [r["distance"] for r in grp if r.get("distance") is not None]
        bits = [f"{a.n(v + ' tasks', len(grp))} shipped"]
        yield_ = (len([c for c in cands if c["valid"]]) / len(cands)) if cands else None
        if cands and len(cands) != len(grp):
            bits.append(f"{a.p(v + ' validity yield', yield_)} of {a.n(v + ' candidates', len(cands))} candidates valid")
        if dist:
            bits.append(f"mean distance from parent {a.f(v + ' mean distance', sum(dist) / len(dist), 3)}")
        if ms:
            bits.append(f"mean mutation score {a.f(v + ' mean mutation', sum(ms) / len(ms), 3)}")
        rates = {}
        for s in graded:
            x = n = 0
            for r in grp:
                xn = matrix.get((s, r["id"]))
                if xn:
                    x += xn[0]
                    n += xn[1]
            if n:
                rates[s] = (x, n)
                bits.append(f"{a.quote('solver', s)} solved {a.n(f'{s} {v} solved', x)}/{a.n(f'{s} {v} attempts', n)}")
        lines.append(f"- **{v}**: " + ", ".join(bits))
        tbl.append([v, len(grp), round(yield_, 4) if yield_ is not None else None,
                    round(sum(dist) / len(dist), 4) if dist else None, round(sum(ms) / len(ms), 4) if ms else None,
                    {s: f"{x}/{n}" for s, (x, n) in rates.items()}])
    a.say(f"Side by side over the {filter_phrase(q)} this run ships:")
    a.say("\n".join(lines))
    if dim == "tier":
        a.say("Surface variants rename or reword (same logic); structural variants move or split code; semantic "
              "variants change behaviour (a different bug or requirement), so they should sit furthest from the parent.")
        rb = [x for x in A.robustness(run)["computed"] if not x["control"]]
        for x in rb[:2]:
            a.say(f"Memorisation probe for {a.quote('solver', x['solver'])}: parent pass rate "
                  f"{a.p(x['solver'] + ' parent pass rate', x['parent_pass_rate'])} vs variant "
                  f"{a.p(x['solver'] + ' variant pass rate', x['variant_pass_rate'])} over "
                  f"{a.n(x['solver'] + ' pairs', x['pairs'])} parent/variant pairs.")
        a.action("Open variant families", "/families")
    a.table = {"columns": [dim, "shipped", "validity_yield", "mean_distance", "mean_mutation", "solver_results"],
               "rows": tbl}
    for v in values[:2]:
        a.action(f"Open {v} tasks", "/tasks", {dim: v} if dim != "origin" else {"origin": "variant" if v == "variant" else ""})
    a.suggestions = ["Which tasks did qwen fail?", "Explain the variant tiers"]


def _family(a: Answer) -> None:
    run, tid = a.run, a.q.task_ids[0]
    fam = run.family_of(tid) if tid in run.tasks else None
    tree = A.family_tree(run, fam) if fam else None
    a.title = f"Family of {tid}"
    if not tree:
        a.say(f"No family found for `{a.quote('task id', tid)}`.")
        return
    nodes = as_list(tree.get("nodes"))
    rows = A.rows_by_id(run)
    a.say(f"{a.cite(fam)} heads a family of {a.n('family size', len(nodes))} tasks:")
    lines = []
    for nd in nodes[:12]:
        nid = as_dict(nd).get("id")
        if nid and nid != fam:
            r = rows.get(nid) or {}
            lines.append(f"- {a.cite(nid)} — {r.get('tier') or 'base'} ({r.get('variator') or '-'}), {r.get('status')}")
    if lines:
        a.say("\n".join(lines))
    a.action("Open the family tree", f"/families/{fam}")


CONCEPT_TEXT = {
    "proof_gate": ("The proof gate",
                   "A candidate task ships only if it proves itself: the reference solution must pass the hidden tests "
                   "on repeated runs, the untouched starting code must fail them, results must not be flaky, the tests "
                   "must kill injected mutants, and neither the prompt nor the workspace may leak the answer. Each "
                   "passing task gets a content-hash certificate that anyone can re-check."),
    "mutation": ("Mutation score",
                 "To check that hidden tests are strong, ForgeBench injects small bugs (mutants) into the reference "
                 "solution and counts how many the tests catch. A high score means a sloppy fix cannot slip through."),
    "variants": ("Variant tiers",
                 "Each valid task grows a family. Surface variants rename or reword, structural variants move or split "
                 "code, semantic variants change behaviour. Every variant is re-validated by the same proof gate, and "
                 "its distance from the parent is measured."),
    "calibration": ("Calibration",
                    "Every task is attempted by a ladder of solvers. Controls prove the harness works (null must fail, "
                    "reference must pass). Real solvers give pass@k, and an IRT (Rasch) fit puts tasks and solvers on "
                    "one difficulty scale."),
    "contamination": ("Contamination screen",
                      "Each task is compared against public benchmarks (HumanEval and MBPP) with MinHash signatures, so "
                      "a model cannot score by recalling a memorised solution."),
    "determinism": ("Determinism",
                    "A run is a pure function of its seed and inputs: re-running with the same seed writes a "
                    "byte-identical tasks.jsonl, and the manifest records a SHA-256 for every output file."),
    "certificate": ("Validity certificates",
                    "Each valid task carries a certificate: hashes of its workspace, reference and tests plus the "
                    "observed test outcomes. `forgebench verify` re-checks the hashes and re-runs the tests."),
    "families": ("Task families",
                 "A family is a base task plus its variants. Families let you measure memorisation: a model that "
                 "solves the parent but not its renamed twin is recalling, not reasoning."),
    "acceptance": ("Acceptance criteria",
                   "Feature tasks carry Given/When/Then acceptance criteria, and each criterion is mapped to at least "
                   "one hidden test, so every requirement is actually checked."),
    "amplification": ("Test amplification",
                      "When a task's tests are too weak (low mutation score), the amplifier adds mutation-guided tests "
                      "and re-scores the suite before the task can ship."),
}


def _explain(a: Answer) -> None:
    run, c = a.run, a.q.concept or "proof_gate"
    title, prose = CONCEPT_TEXT.get(c, CONCEPT_TEXT["proof_gate"])
    a.title = title
    a.say(prose)
    s = run.summary
    ov = A.overview(run, {})
    k = ov["kpis"]
    if c == "proof_gate":
        val = k["validity"]
        rej = A._rejections(run)
        if val.get("checked"):
            a.say(f"In run `{a.quote('run id', run.id)}`: {a.n('valid', val['valid'])} of {a.n('checked', val['checked'])} "
                  f"candidates passed ({a.p('validity yield', val['yield'])}); {a.n('rejected', len(rej))} were rejected.")
        if rej:
            a.say(f"Example rejection: {a.cite(rej[0]['task_id'], 'rejected')} — {a.quote('reason', rej[0]['full_reason'][:200])}")
        tr = k["traceability"]
        if tr.get("certificates"):
            a.say(f"{a.n('certificates', tr['certificates'])} tasks carry a validity certificate.")
        a.action("Open evidence", "/evidence")
        fl = ov.get("flagship")
        if fl:
            a.action("See the proof on the flagship task", f"/task/{fl['id']}")
    elif c == "mutation":
        mut = as_dict(s.get("mutation"))
        if mut.get("mutants_total"):
            a.say(f"In this run: {a.n('mutants killed', mut.get('mutants_killed'))} of {a.n('mutants', mut['mutants_total'])} "
                  f"mutants killed; mean score {a.f('mean mutation', mut.get('mean'))}, lowest {a.f('min mutation', mut.get('min'), 2)}.")
        a.action("Weakest test suites", "/tasks")
        a.suggestions = ["Show the weakest tests"]
    elif c == "variants":
        rows = dataset_rows(run)
        tiers = Counter(r["tier"] for r in rows if r.get("tier"))
        if tiers:
            a.say("Shipped variants by tier: " + ", ".join(f"{t} {a.n(t + ' variants', tiers[t])}" for t in TIERS if t in tiers) + ".")
        a.action("Open families", "/families")
        a.suggestions = ["Compare surface vs semantic variants"]
    elif c == "calibration":
        for st in A.solver_stats(run):
            a.say(f"- {a.quote('solver', st['solver'])}: {a.n(st['solver'] + ' passed', st['passed'])}/{a.n(st['solver'] + ' attempts', st['attempts'])} passed")
        a.action("Open calibration", "/calibration")
    elif c == "contamination":
        _contamination(a, intro=False)
    elif c == "determinism":
        _determinism(a, intro=False)
    elif c == "certificate":
        tr = k["traceability"]
        a.say(f"{a.n('certificates', tr.get('certificates') or 0)} tasks in this run carry a certificate.")
        a.action("Open evidence", "/evidence")
    elif c == "families":
        fam = A.families(run)
        a.say(f"This run has {a.n('families', fam.get('total') or 0)} families; {a.n('families with variants', fam.get('with_variants') or 0)} have variants.")
        a.action("Open families", "/families")
    elif c == "acceptance":
        tr = k["traceability"]
        if tr.get("ac_total"):
            a.say(f"{a.n('ACs mapped', tr['ac_mapped'])} of {a.n('ACs', tr['ac_total'])} acceptance criteria on "
                  f"{a.n('tasks with ACs', tr['tasks_with_requirements'])} tasks map to at least one hidden test "
                  f"({a.p('AC coverage', tr['ac_coverage'])}).")
        a.action("Open evidence", "/evidence")
    elif c == "amplification":
        m = k["mutation"]
        a.say(f"Tasks amplified in this run: {a.n('tasks amplified', m.get('tasks_amplified') or 0)}.")
    if not a.suggestions:
        a.suggestions = ["Why was the leakage task rejected?", "Is the dataset reproducible?"]


def _contamination(a: Answer, intro: bool = True) -> None:
    run = a.run
    c = A.contamination(run)
    if intro:
        a.title = "Contamination screen"
        a.say(CONCEPT_TEXT["contamination"][1])
    if c["checked"]:
        a.say(f"In this run {a.n('screened', c['checked'])} tasks were screened; {a.n('flagged', c['flagged'])} were flagged at "
              f"threshold {a.f('threshold', c['threshold'], 2)}. Highest similarity: {a.f('max similarity', c['max'], 3)}.")
        top = c["items"][0] if c["items"] else None
        if top:
            a.say(f"Closest match: {a.cite(top['id'], 'highest similarity')}.")
    mem = as_dict(run.section("memorization"))
    if mem:
        a.notes.append("memorisation probe available")
    a.action("Open calibration", "/calibration")


def _determinism(a: Answer, intro: bool = True) -> None:
    run = a.run
    integ = A.integrity(run)
    if intro:
        a.title = "Is it reproducible?"
        a.say(CONCEPT_TEXT["determinism"][1])
    if integ.get("tasks_sha256"):
        a.say(f"Run `{a.quote('run id', run.id)}`: seed {a.quote('seed', integ.get('seed'))}; tasks.jsonl SHA-256 "
              f"`{a.quote('tasks sha256', integ['tasks_sha256'])}`"
              + (" matches the hash recorded at export time." if integ.get("tasks_match") else "."))
    if integ.get("checked"):
        a.say(f"{a.n('files ok', integ['ok'])} of {a.n('files checked', integ['checked'])} output files match their recorded SHA-256.")
    a.action("Open evidence", "/evidence")


# ------------------------------------------------------------------ track requirements (Track 01: Coding Task Factory)
TRACK_STATEMENT = ("Build a reusable system that creates realistic software development tasks, complete with "
                   "requirements, working reference solutions, and automated tests, and show that its challenges are "
                   "different, reliable, and repeatable.")
TRACK_ORDER = ("codebase", "requirements", "reference_tests", "different", "reliable", "repeatable", "evaluate")
TRACK_LABELS = {
    "codebase": "From an existing codebase",
    "requirements": "Requirements",
    "reference_tests": "Reference solutions + tests",
    "different": "Different",
    "reliable": "Reliable",
    "repeatable": "Repeatable",
    "evaluate": "Evaluates AI coding",
}
TRACK_WORDS = {
    "codebase": ("existing codebase", "codebase", "real repo", "real-world repo", "repository", "repositories",
                 "real code", "git history"),
    "requirements": ("requirements", "requirement", "acceptance criteria", "acceptance criterion"),
    "reference_tests": ("reference solution", "reference solutions", "reference implementation",
                        "reference implementations", "reference and tests", "reference + tests", "automated tests",
                        "working reference", "tests"),
    "different": ("different", "diverse", "diversity", "varied", "variety"),
    "reliable": ("reliable", "reliability", "trustworthy", "trust"),
    "repeatable": ("repeatable", "reproducible", "reproducibility", "repeatability", "deterministic"),
    "evaluate": ("evaluate ai", "evaluate models", "evaluate llm", "evaluates ai", "ai's coding", "evaluating ai",
                 "evaluate the ai", "model evaluation"),
}


def track_requirement(run: Run, fx: Facts, key: str, store: Optional[RunStore] = None) -> Dict[str, Any]:
    """Grounded proof of one track requirement: what it asks, the live evidence, the 'beyond' extra, where to look."""
    rows = dataset_rows(run)
    s = run.summary
    ov_flag = A._flagship(run)
    flag_id = ov_flag["id"] if ov_flag else None
    out: Dict[str, Any] = {"key": key, "label": TRACK_LABELS[key], "path": "/", "targets": [], "cite": []}
    if key == "codebase":
        gens = Counter(r.get("generator") for r in rows)
        repo_gens = ("repo_feature", "repo_bug", "git_miner")
        n_repo = sum(gens.get(g, 0) for g in repo_gens)
        repos = sorted({str(r.get("repo")) for r in rows if r.get("generator") in repo_gens and r.get("repo")})
        if n_repo:
            proof = (f"{fx.n('tasks from codebases', n_repo)} of {fx.n('tasks exported', len(rows))} shipped tasks were cut "
                     f"from existing code bases ({', '.join(fx.quote('repo', r) for r in repos)}) by the repo_feature, "
                     "repo_bug and git_miner generators, which read the code and its tests rather than writing toy snippets.")
        else:
            proof = (f"This run uses the seed-function generators only; switch to the full run to see tasks cut from "
                     f"existing code bases.")
        fr = A.rows_by_id(run).get(flag_id) if flag_id else None
        if fr and fr.get("n_files"):
            proof += f" The flagship's workspace is a real app of {fx.n('flagship files', fr['n_files'])} files."
        mined = gens.get("git_miner", 0)
        beyond = (f"Git-history mining turned real commits into {fx.n('mined tasks', mined)} tasks, and `--repo PATH` "
                  "points the factory at any Python project." if mined else
                  "`--repo PATH` points the factory at any Python project, and git-history mining turns real commits into tasks.")
        out.update(proof=proof, beyond=beyond, path=f"/task/{flag_id}" if flag_id else "/tasks",
                   targets=['[data-tour="workspace"]', 'text:Task prompt', '[data-tour="task-header"]'], cite=[flag_id] if flag_id else [])
    elif key == "requirements":
        tr = A.traceability(run)
        if tr.get("ac_total"):
            proof = (f"Feature tasks ship Given/When/Then acceptance criteria: {fx.n('ACs mapped', tr['ac_mapped'])} of "
                     f"{fx.n('ACs', tr['ac_total'])} criteria on {fx.n('tasks with ACs', tr['tasks_with_requirements'])} tasks "
                     f"map to at least one hidden test ({fx.p('AC coverage', tr['ac_coverage'])}).")
        else:
            proof = "Every task ships a written problem statement; this run has no Given/When/Then criteria to audit."
        leaks = [r for r in A._rejections(run) if r["reason"].startswith("leak")]
        beyond = (f"An AC-to-test audit proves each criterion is checked, and a leakage check rejected "
                  f"{fx.n('leakage rejections', len(leaks))} candidates whose prompt or workspace gave the answer away."
                  if leaks else "An AC-to-test audit proves each criterion is checked, and a leakage check guards every prompt.")
        out.update(proof=proof, beyond=beyond, path=f"/task/{flag_id}" if flag_id else "/evidence",
                   targets=['[data-tour="requirements"]', 'text:Requirements ↔ hidden tests', 'text:Requirements'],
                   cite=[flag_id] if flag_id else [])
    elif key == "reference_tests":
        tr = A.traceability(run)
        multi = sum(1 for r in rows if len(as_list((run.tasks.get(r["id"]) or {}).get("reference_solution"))) > 1)
        proof = (f"Every shipped task has a working reference solution ({fx.n('multi-file references', multi)} span several "
                 f"files) and hidden tests: {fx.n('F2P tests', tr['fail_to_pass_tests'])} FAIL_TO_PASS tests that the fix must "
                 f"flip, plus {fx.n('P2P tests', tr['pass_to_pass_tests'])} PASS_TO_PASS tests that must keep passing.")
        mut = as_dict(s.get("mutation"))
        if mut.get("mutants_total"):
            beyond = (f"Mutation testing: the tests killed {fx.n('mutants killed', mut.get('mutants_killed'))} of "
                      f"{fx.n('mutants', mut['mutants_total'])} injected bugs (mean score {fx.f('mean mutation', mut.get('mean'))}), "
                      f"and {fx.n('certificates', tr.get('certificates') or 0)} tasks carry a re-checkable validity certificate.")
        else:
            beyond = f"{fx.n('certificates', tr.get('certificates') or 0)} tasks carry a re-checkable validity certificate."
        out.update(proof=proof, beyond=beyond, path=f"/task/{flag_id}" if flag_id else "/evidence",
                   targets=['[data-tour="proof"]', 'text:Proof gate'],
                   cite=[flag_id] if flag_id else [])
    elif key == "different":
        tiers = Counter(r["tier"] for r in rows if r.get("tier"))
        fam = as_dict(s.get("families"))
        dist = as_dict(fam.get("mean_distance_by_tier"))
        proof = ("Each task grows a family of variants in three tiers: " +
                 ", ".join(f"{t} {fx.n(t + ' variants', tiers[t])}" for t in TIERS if t in tiers) + ".")
        if dist:
            proof += (" Mean distance from the parent: " +
                      ", ".join(f"{t} {fx.f(t + ' distance', dist[t])}" for t in TIERS if t in dist) + ".")
        div = as_dict(run.section("diversity"))
        nd = as_dict(div.get("near_duplicates"))
        if div.get("lexical_diversity") is not None:
            proof += f" Lexical diversity {fx.f('lexical diversity', div['lexical_diversity'])}"
            if nd.get("near_dup_rate") is not None:
                proof += f", cross-family near-duplicate rate {fx.p('near-duplicate rate', nd['near_dup_rate'])}"
            proof += "."
        c = A.contamination(run)
        beyond = (f"A contamination screen compared {fx.n('screened', c['checked'])} tasks with HumanEval and MBPP: highest "
                  f"similarity {fx.f('max similarity', c['max'])}, {fx.n('flagged', c['flagged'])} flagged."
                  if c["checked"] else "A contamination screen compares every task with HumanEval and MBPP.")
        fam_id = run.family_of(flag_id) if flag_id else None
        out.update(proof=proof, beyond=beyond, path=f"/families/{fam_id}" if fam_id else "/families",
                   targets=['[data-tour="family-tree"]', '[data-tour="families"]'], cite=[])
    elif key == "reliable":
        ov = A.overview(run, {})
        val = ov["kpis"]["validity"]
        stats = {x["solver"]: x for x in A.solver_stats(run)}
        nul, ref = stats.get("null"), stats.get("reference")
        proof = ""
        if val.get("checked"):
            proof = (f"Every candidate faces the proof gate: {fx.n('valid', val['valid'])} of {fx.n('checked', val['checked'])} "
                     f"passed ({fx.p('validity yield', val['yield'])}). ")
        if nul and ref:
            proof += (f"Controls hold: the do-nothing solver passes {fx.n('null passed', nul['passed'])}/"
                      f"{fx.n('null attempts', nul['attempts'])}, the reference passes {fx.n('reference passed', ref['passed'])}/"
                      f"{fx.n('reference attempts', ref['attempts'])}.")
        beyond = ("Any reviewer can replay the proof live: the certificate re-check re-runs the reference and the "
                  "starting state, and the review queue keeps an expert in the loop.")
        out.update(proof=proof.strip(), beyond=beyond, path="/evidence",
                   targets=['[data-tour="reliable"]', 'text:Reliable'])
    elif key == "repeatable":
        integ = A.integrity(run)
        if integ.get("tasks_sha256"):
            proof = (f"Same seed, same bytes: seed {fx.quote('seed', integ.get('seed'))} rebuilds tasks.jsonl with SHA-256 "
                     f"`{fx.quote('sha prefix', str(integ['tasks_sha256'])[:12])}…`"
                     + (", identical to the hash recorded at export." if integ.get("tasks_match") else "."))
        else:
            proof = "Each run records its seed and a SHA-256 for every output file."
        beyond = (f"The run manifest lists a hash for every file ({fx.n('files ok', integ.get('ok') or 0)} of "
                  f"{fx.n('files checked', integ.get('checked') or 0)} match now), and `verify-repro` re-runs the pipeline "
                  "to prove it.")
        out.update(proof=proof, beyond=beyond, path="/evidence",
                   targets=['[data-tour="repeatable"]', 'text:Repeatable'])
    else:  # evaluate
        stats = [x for x in A.solver_stats(run) if not x["control"]]
        llm_run = run
        if not any(x["solver"] != "heuristic" for x in stats):
            llm_run = _find_run_with_solver(store, "model", run.id) or run
            if llm_run is not run:
                stats = [x for x in A.solver_stats(llm_run) if not x["control"]]
        if stats:
            proof = (f"Run `{fx.quote('run id', llm_run.id)}` calibrates tasks against real solvers: " if llm_run is not run
                     else "Tasks are calibrated against real solvers: ") + "; ".join(
                f"{fx.quote('solver', x['solver'])} solved {fx.n(x['solver'] + ' passed', x['passed'])}/"
                f"{fx.n(x['solver'] + ' attempts', x['attempts'])}" for x in stats) + "."
        else:
            proof = "This run has no graded solver attempts."
        mem = as_dict(llm_run.section("memorization"))
        msolv = {k: as_dict(v) for k, v in as_dict(mem.get("solvers")).items() if not _is_control(k) and k != "heuristic"}
        if msolv:
            k0, v0 = sorted(msolv.items())[0]
            beyond = (f"An IRT fit ranks tasks and solvers on one scale, and a memorisation probe over "
                      f"{fx.n('probe pairs', v0.get('n_pairs') or 0)} original/renamed pairs measured a gap of "
                      f"{fx.f('memorisation gap', v0.get('gap'), 2)} for {fx.quote('solver', k0)}.")
        else:
            beyond = "An IRT fit ranks tasks and solvers on one difficulty scale, and a memorisation probe compares parents with renamed variants."
        out.update(proof=proof, beyond=beyond, path="/calibration" + (f"?run={llm_run.id}" if llm_run is not run else ""),
                   targets=['[data-tour="solver-ladder"]', 'text:Solver ladder'])
    return out


def track_brief(run: Run, fx: Facts, key: str, store: Optional[RunStore] = None) -> Tuple[str, str]:
    """Short narration (proof, beyond) for the guided tour: one breath each, every number from the run."""
    rows = dataset_rows(run)
    if key == "codebase":
        gens = Counter(r.get("generator") for r in rows)
        n_repo = sum(gens.get(g, 0) for g in ("repo_feature", "repo_bug", "git_miner"))
        if not n_repo:
            return ("This run uses seed functions; the full run cuts tasks from real code bases.",
                    "Point the factory at any Python project with --repo.")
        return (f"{fx.n('tasks from codebases', n_repo)} of {fx.n('tasks exported', len(rows))} tasks were cut from real "
                "code bases, like this shopping app, not toy snippets.",
                f"Git mining turned real commits into {fx.n('mined tasks', gens.get('git_miner', 0))} more.")
    if key == "requirements":
        tr = A.traceability(run)
        leaks = sum(1 for r in A._rejections(run) if r["reason"].startswith("leak"))
        p = (f"{fx.n('ACs mapped', tr['ac_mapped'])} of {fx.n('ACs', tr['ac_total'])} Given/When/Then criteria map to a hidden test."
             if tr.get("ac_total") else "Every task ships a written problem statement.")
        return p, f"A leakage check threw out {fx.n('leakage rejections', leaks)} tasks that gave the answer away."
    if key == "reference_tests":
        tr = A.traceability(run)
        mut = as_dict(run.summary.get("mutation"))
        b = (f"The tests killed {fx.n('mutants killed', mut.get('mutants_killed'))} of {fx.n('mutants', mut['mutants_total'])} "
             "injected bugs." if mut.get("mutants_total") else "Every task carries a re-checkable certificate.")
        return (f"A working reference and hidden tests: {fx.n('F2P tests', tr['fail_to_pass_tests'])} must flip to pass, "
                f"{fx.n('P2P tests', tr['pass_to_pass_tests'])} must stay green.", b)
    if key == "different":
        variants = sum(1 for r in rows if r.get("origin") == "variant")
        nd = as_dict(as_dict(run.section("diversity")).get("near_duplicates")).get("near_dup_rate")
        c = A.contamination(run)
        p = f"{fx.n('variants', variants)} variants in three tiers, from a rename to a changed requirement"
        p += f"; cross-family near-duplicates {fx.p('near-duplicate rate', nd)}." if nd is not None else "."
        return p, (f"{fx.n('flagged', c['flagged'])} of {fx.n('screened', c['checked'])} tasks resemble HumanEval or MBPP."
                   if c["checked"] else "A contamination screen checks every task against public benchmarks.")
    if key == "reliable":
        val = A.overview(run, {})["kpis"]["validity"]
        st = {x["solver"]: x for x in A.solver_stats(run)}
        p = f"{fx.n('valid', val.get('valid') or 0)} of {fx.n('checked', val.get('checked') or 0)} candidates passed the proof gate."
        if st.get("null") and st.get("reference"):
            p += (f" The do-nothing solver passes {fx.n('null passed', st['null']['passed'])}, the reference "
                  f"{fx.n('reference passed', st['reference']['passed'])} of {fx.n('reference attempts', st['reference']['attempts'])}.")
        return p, "Anyone can replay the proof live from a task's certificate."
    if key == "repeatable":
        integ = A.integrity(run)
        p = (f"Seed {fx.quote('seed', integ.get('seed'))} rebuilds a byte-identical dataset, hash "
             f"{fx.quote('sha prefix', str(integ.get('tasks_sha256') or '')[:8])}.")
        return p, f"{fx.n('files ok', integ.get('ok') or 0)} of {fx.n('files checked', integ.get('checked') or 0)} recorded file hashes match."
    # evaluate
    llm_run = run
    stats = [x for x in A.solver_stats(run) if not x["control"]]
    if not any(x["solver"] != "heuristic" for x in stats):
        llm_run = _find_run_with_solver(store, "model", run.id) or run
        stats = [x for x in A.solver_stats(llm_run) if not x["control"]]
    real = [x for x in stats if x["solver"] != "heuristic"] or stats
    if not real:
        return "This run has no graded solver attempts.", "An IRT fit puts tasks and solvers on one scale."
    g = real[0]
    mem = as_dict(as_dict(llm_run.section("memorization")).get("solvers")).get(g["solver"])
    b = (f"A memorisation probe over {fx.n('probe pairs', as_dict(mem).get('n_pairs') or 0)} renamed pairs found a gap of "
         f"{fx.f('memorisation gap', as_dict(mem).get('gap'), 2)}." if mem else "An IRT fit puts tasks and solvers on one scale.")
    return (f"A local {fx.quote('solver', g['solver'].split(':', 1)[-1])} solved {fx.n('graded passed', g['passed'])} of "
            f"{fx.n('graded attempts', g['attempts'])} tasks, on the same proven tests.", b)


def _track(a: Answer, keys: Sequence[str], store: Optional[RunStore] = None) -> None:
    single = len(keys) == 1
    a.title = TRACK_LABELS[keys[0]] if single else "How ForgeBench meets the track"
    if not single:
        a.say("Track 01 asks for: " + TRACK_STATEMENT + " Here is the live proof from run "
              f"`{a.quote('run id', a.run.id)}`, requirement by requirement:")
    for k in keys:
        req = track_requirement(a.run, a, k, store)
        for tid in req["cite"]:
            a.cite(tid, "flagship")
        if single:
            a.say(req["proof"])
            a.say(f"**Beyond the brief:** {req['beyond']}")
        else:
            a.say(f"- **{req['label']}** — {req['proof']} *Beyond:* {req['beyond']}")
        path, _, qs = req["path"].partition("?")
        a.action(f"Show me: {req['label']}", path, dict(x.split("=", 1) for x in qs.split("&") if "=" in x))
    if single:
        idx = TRACK_ORDER.index(keys[0])
        nxt = TRACK_ORDER[(idx + 1) % len(TRACK_ORDER)]
        a.suggestions = [f"Is it {TRACK_LABELS[nxt].lower()}?" if nxt in ("different", "reliable", "repeatable")
                         else f"How does it meet: {TRACK_LABELS[nxt].lower()}?", "How does ForgeBench meet the track requirements?"]
    else:
        a.suggestions = ["Is it reliable?", "Is it different?", "Is it repeatable?"]


def track_keys(q: Query) -> List[str]:
    hits = _find_any(q.norm, TRACK_WORDS)
    return hits


def answer(run: Run, q: Query, store: Optional[RunStore] = None) -> Dict[str, Any]:
    intent = q.intent
    a = Answer(run, q, intent)
    if intent == "help":
        _help(a)
    elif intent == "overview":
        _overview(a)
    elif intent == "list":
        _list(a)
    elif intent == "hardest":
        _list(a, "hardest")
    elif intent == "easiest":
        _list(a, "easiest")
    elif intent == "mutation_rank":
        _list(a, "strongest" if re.search(r"\b(strongest|highest)\b", q.norm) else "weakest")
    elif intent == "task":
        _task(a)
    elif intent == "why_rejected":
        _why(a)
    elif intent == "rejections":
        _rejections(a)
    elif intent == "solver_failures":
        _solver_tasks(a, store, want_pass=False)
    elif intent == "solver_solved":
        _solver_tasks(a, store, want_pass=True)
    elif intent == "solvers":
        _solvers(a)
    elif intent == "compare":
        _compare(a)
    elif intent == "family":
        _family(a)
    elif intent == "explain":
        _explain(a)
    elif intent == "track":
        _track(a, q.track or list(TRACK_ORDER), store)
    elif intent == "contamination":
        _contamination(a)
    elif intent == "determinism":
        _determinism(a)
    else:
        _search(a)
    if not a.suggestions:
        a.suggestions = SUGGESTIONS[:4]
    return a.to_dict()


def ask(run: Run, question: str, store: Optional[RunStore] = None) -> Dict[str, Any]:
    q = parse(question, run)
    # "why was the leakage task rejected?" without an id: pick the first leakage rejection (sorted, deterministic)
    if q.intent == "rejections" and re.search(r"\bwhy\b", q.norm) and re.search(r"\b(the|this|that) \w+ task\b", q.norm):
        rej = sorted(A._rejections(run), key=lambda r: r["task_id"])
        hint = [w for w in q.keywords if w not in ("rejected", "reject", "task")]
        pick = next((r for r in rej if any(h in r["full_reason"].lower() for h in hint)), rej[0] if rej else None)
        if pick:
            q.task_ids = [pick["task_id"]]
            q.intent = "why_rejected"
    return answer(run, q, store)


# ------------------------------------------------------------------ grounding check (also used by tests)
def allowed_numbers(ans: Dict[str, Any]) -> set:
    allowed = set()
    for f in ans.get("facts") or []:
        allowed.update(numbers_in(str(f.get("display"))))
    return allowed


def ungrounded_numbers(ans: Dict[str, Any], text: Optional[str] = None) -> List[str]:
    allowed = allowed_numbers(ans)
    return [n for n in numbers_in(ans["text"] if text is None else text) if n not in allowed]


# ------------------------------------------------------------------ optional local model (Ollama)
_ollama_cache: Dict[str, Any] = {"t": 0.0, "value": None}
_ollama_lock = threading.Lock()


def ollama_status(force: bool = False) -> Dict[str, Any]:
    with _ollama_lock:
        if not force and _ollama_cache["value"] is not None and time.time() - _ollama_cache["t"] < 30:
            return _ollama_cache["value"]
    out: Dict[str, Any] = {"available": False, "model": None, "models": []}
    if os.environ.get("FB_COPILOT_NO_LLM"):
        out["reason"] = "disabled by FB_COPILOT_NO_LLM"
    else:
        try:
            with urllib.request.urlopen(OLLAMA_URL + "/api/tags", timeout=0.6) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            models = [str(m.get("name")) for m in as_list(as_dict(data).get("models")) if isinstance(m, dict) and m.get("name")]
            want = os.environ.get("FB_COPILOT_MODEL")
            model = (want if want in models else None) or next((m for m in models if "qwen" in m), None) or (models[0] if models else None)
            out = {"available": bool(model), "model": model, "models": models[:20]}
        except (OSError, ValueError, urllib.error.URLError) as exc:
            out["reason"] = f"no local model server ({type(exc).__name__})"
    with _ollama_lock:
        _ollama_cache.update(t=time.time(), value=out)
    return out


def _ollama_generate(model: str, prompt: str, timeout: float = 45.0) -> str:
    body = json.dumps({"model": model, "prompt": prompt, "stream": False,
                       "options": {"temperature": 0, "num_predict": 260}}).encode("utf-8")
    req = urllib.request.Request(OLLAMA_URL + "/api/generate", data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return str(json.loads(resp.read().decode("utf-8")).get("response") or "")


def phrase(ans: Dict[str, Any], generate=None) -> Dict[str, Any]:
    """Ask the local model to re-word ``ans``; keep the result only if it adds no new numbers or task ids."""
    st = ollama_status()
    if not st.get("available"):
        return {"available": False, "model": None, "text": None, "reason": st.get("reason") or "no local model"}
    facts = "\n".join(f"- {f['label']}: {f['display']}" for f in ans["facts"][:60])
    prompt = ("You are JARVIS, the assistant of a coding-dataset factory. Rewrite the ANSWER below as two or three "
              "short, confident sentences for a spoken briefing. Use ONLY numbers that appear in the ANSWER or FACTS. "
              "Never add a number, a percentage or a task id that is not there. Keep [[task:...]] tokens unchanged. "
              "Plain text, no lists.\n\n"
              f"QUESTION: {ans['question']}\n\nANSWER:\n{ans['text']}\n\nFACTS:\n{facts}\n\nREWRITE:")
    try:
        out = (generate or _ollama_generate)(st["model"], prompt).strip()
    except Exception as exc:  # noqa: BLE001 - phrasing is optional, fall back silently
        return {"available": True, "model": st["model"], "text": None, "reason": f"model error ({type(exc).__name__})"}
    allowed = allowed_numbers(ans) | set(numbers_in(ans["text"]))
    cited = {c["id"] for c in ans["citations"]}
    bad_nums = [n for n in numbers_in(out) if n not in allowed]
    bad_ids = [m.group(1) for m in re.finditer(r"\[\[task:([^\]]+)\]\]", out) if m.group(1) not in cited]
    raw_ids = [m.group(1).lower() for m in _ID_RE.finditer(re.sub(r"\[\[task:[^\]]+\]\]", " ", out))]
    bad_ids += [i for i in raw_ids if i not in cited]
    if not out or bad_nums or bad_ids:
        return {"available": True, "model": st["model"], "text": None,
                "reason": "model reply rejected: it introduced facts that are not in the run data",
                "rejected_numbers": bad_nums[:10], "rejected_ids": bad_ids[:10]}
    return {"available": True, "model": st["model"], "text": out[:1200], "reason": None}


# ------------------------------------------------------------------ guided tour
def tour(run: Run, store: Optional[RunStore] = None) -> Dict[str, Any]:
    """Narrated demo tour that follows the track: requirement -> live proof on screen -> the 'beyond' extra."""
    fx = Facts()
    ov = A.overview(run, {})
    val = ov["kpis"]["validity"]
    rows = dataset_rows(run)
    rid = run.id
    steps: List[Dict[str, Any]] = []

    def step(sid: str, path: str, title: str, caption: str, targets: List[str], requirement: Optional[str] = None,
             beyond: Optional[str] = None) -> None:
        sep = "&" if "?" in path else "?"
        full = path if "run=" in path else f"{path}{sep}run={rid}"
        steps.append({"id": sid, "path": full, "title": title, "requirement": requirement,
                      "caption": caption, "beyond": beyond, "targets": targets + ["main h1", "main"]})

    intro = (f"Welcome to FORGE OS, a factory for real coding challenges. This run shipped {fx.n('tasks exported', len(rows))} "
             "proven tasks. Here is the track, requirement by requirement.")
    step("overview", "/", "Mission control", intro,
         ['[data-tour="overview-hero"]', '[data-tour="kpis"]'])
    for key in TRACK_ORDER:
        req = track_requirement(run, Facts(), key, store)
        proof, beyond = track_brief(run, fx, key, store)
        step(key, req["path"], TRACK_LABELS[key], proof, list(req["targets"]), requirement=TRACK_LABELS[key],
             beyond=beyond)
    step("builder", "/builder", "Build your dataset",
         "Beyond the brief: slice the dataset by language, difficulty or solver outcome, and export it with a hash "
         "manifest that ties every file to this run.", ['[data-tour="builder"]'],
         beyond="Dataset builder")
    step("jarvis", "/", "Ask me anything",
         "Press J and ask me about any task, number or rejection. Every answer cites the run data.",
         ['[data-tour="jarvis-orb"]'])
    return {"run_id": run.id, "track": TRACK_STATEMENT, "steps": steps, "facts": fx.facts}


# ------------------------------------------------------------------ routes
class AskIn(BaseModel):
    question: str = Field(default="", max_length=MAX_QUESTION)


def _get_run(request: Request, run_id: str) -> Run:
    store: RunStore = request.app.state.store
    try:
        return store.get(run_id)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"run not found: {run_id}")


@router.get("/api/copilot/status")
def copilot_status() -> Dict[str, Any]:
    return {"engine": "offline intent parser + run-data query engine", "llm": ollama_status(),
            "suggestions": SUGGESTIONS}


@router.post("/api/runs/{run_id}/copilot/ask")
def copilot_ask(run_id: str, body: AskIn, request: Request) -> Dict[str, Any]:
    run = _get_run(request, run_id)
    return ask(run, body.question, request.app.state.store)


@router.post("/api/runs/{run_id}/copilot/phrase")
def copilot_phrase(run_id: str, body: AskIn, request: Request) -> Dict[str, Any]:
    run = _get_run(request, run_id)
    ans = ask(run, body.question, request.app.state.store)
    return {"question": ans["question"], "intent": ans["intent"], **phrase(ans)}


@router.get("/api/runs/{run_id}/copilot/tour")
def copilot_tour(run_id: str, request: Request) -> Dict[str, Any]:
    return tour(_get_run(request, run_id), request.app.state.store)
