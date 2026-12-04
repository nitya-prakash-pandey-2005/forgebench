"""Solver ladder used to calibrate task difficulty and to evaluate AI coding ability.

Controls (excluded from pass rates, they test the harness itself):
- :class:`NullSolver`       returns nothing: must FAIL every valid task
- :class:`ReferenceSolver`  returns the reference solution: must PASS every valid task

Baselines and models:
- :class:`HeuristicSolver`     offline pattern-based repair (``heuristic.py``)
- :class:`OllamaSolver`        local model via Ollama (default ``qwen2.5:7b``)
- :class:`OpenAICompatSolver`  any OpenAI-compatible endpoint (env ``FORGEBENCH_LLM_BASE_URL``,
  ``FORGEBENCH_LLM_API_KEY``, ``FORGEBENCH_LLM_MODEL``)
- :class:`LiteLLMSolver`       optional ``litellm`` package

LLM solvers are deterministic by default (temperature 0, fixed seed, fixed
``num_ctx``) and cache every completion on disk (``llm_cache.py``), keyed by
sha256(backend | model | messages | params | sample index | prompt version): a rerun
replays the exact same answers instantly, and ``cache_mode="replay"`` evaluates from
a shipped cache with no model server at all.

``make_solver(spec)`` builds any of them from a string::

    null | reference | heuristic | ollama[:model] | openai[:model] | litellm:<model>
    # optional parameters: "ollama:qwen2.5:7b?temperature=0.8&seed=7&max_tokens=1024"
"""
from __future__ import annotations

import hashlib
import os
import urllib.parse
from typing import Any, Dict, List, Optional

from forgebench.models import FileBlob, Task

from .base import BACKEND_ERROR, CRASH, INVALID_PATCH, NO_PATCH, BaseSolver, SolveOutcome
from .heuristic import HeuristicSolver
from .llm_backends import BackendError, LiteLLMBackend, OllamaBackend, OpenAICompatBackend
from .llm_cache import DEFAULT_CACHE_DIR, LLMCache, cache_key, canonical_json
from .parsing import parse_response
from .prompting import PROMPT_VERSION, build_messages

__all__ = [
    "SolveOutcome", "BaseSolver", "NullSolver", "ReferenceSolver", "HeuristicSolver", "LLMSolver",
    "OllamaSolver", "OpenAICompatSolver", "LiteLLMSolver", "make_solver", "DEFAULT_SOLVERS", "default_solvers",
    "BACKEND_ERROR", "CRASH", "INVALID_PATCH", "NO_PATCH",
]

DEFAULT_SOLVERS = ("null", "reference", "heuristic")
DEFAULT_OLLAMA_MODEL = "qwen2.5:7b"
DEFAULT_SEED = 1234


class NullSolver(BaseSolver):
    """Control: changes nothing. Passing a valid task means the task is trivial or the harness is broken."""

    name = "null"
    control = True

    def __init__(self, **_ignored: Any) -> None:
        pass

    def attempt(self, task: Task, sample_idx: int = 0) -> SolveOutcome:
        return SolveOutcome([], meta={"control": "must fail"})


class ReferenceSolver(BaseSolver):
    """Control: returns the reference solution. Failing means the overlay or runner is broken."""

    name = "reference"
    control = True

    def __init__(self, **_ignored: Any) -> None:
        pass

    def attempt(self, task: Task, sample_idx: int = 0) -> SolveOutcome:
        return SolveOutcome([FileBlob(b.path, b.content) for b in task.reference_solution],
                            meta={"control": "must pass"})


class LLMSolver(BaseSolver):
    """Prompt -> chat backend -> cache -> robust parse. Subclasses choose the backend."""

    backend_kind = "llm"

    def __init__(self, model: str, backend: Any, temperature: float = 0.0, seed: int = DEFAULT_SEED,
                 max_tokens: int = 2048, num_ctx: int = 8192, max_prompt_tokens: Optional[int] = None,
                 top_p: Optional[float] = None, cache_dir: Optional[str] = DEFAULT_CACHE_DIR,
                 cache_mode: Optional[str] = None, name: Optional[str] = None) -> None:
        if not model:
            raise ValueError(f"{type(self).__name__} needs a model name")
        self.model = str(model)
        self.backend = backend
        self.temperature = float(temperature)
        self.seed = int(seed)
        self.max_tokens = int(max_tokens)
        self.num_ctx = int(num_ctx)
        self.max_prompt_tokens = int(max_prompt_tokens or max(1024, self.num_ctx - self.max_tokens - 256))
        self.top_p = top_p
        self.cache = LLMCache(cache_dir, cache_mode)
        self.stochastic = self.temperature > 0
        suffix = f"@t{self.temperature:g}" if self.temperature else ""
        self.name = name or f"{self.backend_kind}:{self.model}{suffix}"

    def params(self, sample_idx: int = 0) -> Dict[str, Any]:
        p: Dict[str, Any] = {"temperature": self.temperature,
                             "seed": self.seed + (int(sample_idx) if self.stochastic else 0),
                             "max_tokens": self.max_tokens, "num_ctx": self.num_ctx}
        if self.top_p is not None:
            p["top_p"] = float(self.top_p)
        return p

    def request(self, task: Task, sample_idx: int = 0) -> Dict[str, Any]:
        """The exact request (and its cache key) this solver would send for ``task``."""
        messages, ctx = build_messages(task, max_prompt_tokens=self.max_prompt_tokens)
        sample = int(sample_idx) if self.stochastic else 0
        payload = {"backend": self.backend_kind, "model": self.model, "messages": messages,
                   "params": self.params(sample), "sample_idx": sample, "prompt_version": PROMPT_VERSION}
        return {"key": cache_key(payload), "payload": payload, "context": ctx}

    def attempt(self, task: Task, sample_idx: int = 0) -> SolveOutcome:
        req = self.request(task, sample_idx)
        key, payload, ctx = req["key"], req["payload"], req["context"]
        meta: Dict[str, Any] = {
            "cache_key": key, "model": self.model, "backend": self.backend_kind, "sample_idx": payload["sample_idx"],
            "context": {k: ctx[k] for k in ("files_included", "files_omitted", "est_prompt_tokens", "over_budget")},
        }
        record = self.cache.get(key)
        meta["cached"] = record is not None
        if record is None:
            if self.cache.mode == "replay":
                return SolveOutcome([], error=f"replay mode: no cached completion for key {key[:16]}",
                                    error_kind=BACKEND_ERROR, meta=meta)
            try:
                completion = self.backend.chat(self.model, payload["messages"], payload["params"])
            except BackendError as exc:
                meta["backend_error_kind"] = exc.kind
                return SolveOutcome([], error=str(exc)[:500], error_kind=BACKEND_ERROR, meta=meta)
            record = {
                "backend": self.backend_kind, "model": self.model, "params": payload["params"],
                "sample_idx": payload["sample_idx"], "prompt_version": PROMPT_VERSION, "task_id": task.task_id,
                "messages_sha256": hashlib.sha256(canonical_json(payload["messages"]).encode("utf-8")).hexdigest(),
                "messages": payload["messages"], "text": completion.text, "meta": completion.meta,
            }
            try:
                self.cache.put(key, record)
            except OSError as exc:  # a read-only checkout must not break evaluation
                meta["cache_write_error"] = str(exc)[:200]
        meta["llm"] = {k: v for k, v in (record.get("meta") or {}).items()
                       if k in ("prompt_tokens", "completion_tokens", "done_reason", "wall_s", "total_duration_s",
                                "eval_s", "load_duration_s", "queue_s")}
        kind = getattr(task.kind, "value", task.kind)
        parsed = parse_response(record["text"], task.workspace, getattr(task.language, "value", task.language),
                                allow_tests=(kind == "test_writing"))
        meta["parse"] = parsed.summary()
        meta["response_chars"] = len(record["text"])
        if not parsed.files:
            ek = INVALID_PATCH if parsed.rejected else NO_PATCH
            why = parsed.rejected[0]["reason"] if parsed.rejected else (parsed.warnings[0] if parsed.warnings
                                                                       else "no code block found")
            return SolveOutcome([], error=f"{ek}: {why}"[:300], error_kind=ek, meta=meta)
        return SolveOutcome(parsed.files, meta=meta)

    def describe(self) -> Dict[str, Any]:
        d = super().describe()
        d.update(model=self.model, backend=self.backend_kind, params=self.params(0),
                 max_prompt_tokens=self.max_prompt_tokens, cache=self.cache.stats(), prompt_version=PROMPT_VERSION)
        return d


class OllamaSolver(LLMSolver):
    """Local model through Ollama (never pulls models; a missing model is reported as backend_error)."""

    backend_kind = "ollama"

    def __init__(self, model: str = DEFAULT_OLLAMA_MODEL, base_url: str = "http://127.0.0.1:11434",
                 temperature: float = 0.0, cache_dir: Optional[str] = DEFAULT_CACHE_DIR, seed: int = DEFAULT_SEED,
                 max_tokens: int = 2048, num_ctx: int = 8192, timeout_s: float = 900.0, keep_alive: str = "10m",
                 cache_mode: Optional[str] = None, max_prompt_tokens: Optional[int] = None,
                 top_p: Optional[float] = None, name: Optional[str] = None, **_ignored: Any) -> None:
        backend = OllamaBackend(base_url=base_url, timeout_s=timeout_s, keep_alive=keep_alive)
        super().__init__(model or DEFAULT_OLLAMA_MODEL, backend, temperature=temperature, seed=seed,
                         max_tokens=max_tokens, num_ctx=num_ctx, max_prompt_tokens=max_prompt_tokens, top_p=top_p,
                         cache_dir=cache_dir, cache_mode=cache_mode, name=name)

    def available(self) -> bool:
        return self.backend.available(self.model)


class OpenAICompatSolver(LLMSolver):
    """OpenAI-compatible chat endpoint; configured by arguments or FORGEBENCH_LLM_* env vars."""

    backend_kind = "openai"

    def __init__(self, model: Optional[str] = None, base_url: Optional[str] = None, api_key: Optional[str] = None,
                 temperature: float = 0.0, cache_dir: Optional[str] = DEFAULT_CACHE_DIR, seed: int = DEFAULT_SEED,
                 max_tokens: int = 2048, num_ctx: int = 16384, timeout_s: float = 300.0,
                 cache_mode: Optional[str] = None, max_prompt_tokens: Optional[int] = None,
                 top_p: Optional[float] = None, send_seed: bool = True, name: Optional[str] = None,
                 **_ignored: Any) -> None:
        model = model or os.environ.get("FORGEBENCH_LLM_MODEL", "")
        if not model:
            raise ValueError("OpenAICompatSolver needs a model: pass model= or set FORGEBENCH_LLM_MODEL")
        backend = OpenAICompatBackend(base_url=base_url, api_key=api_key, timeout_s=timeout_s, send_seed=send_seed)
        super().__init__(model, backend, temperature=temperature, seed=seed, max_tokens=max_tokens, num_ctx=num_ctx,
                         max_prompt_tokens=max_prompt_tokens, top_p=top_p, cache_dir=cache_dir,
                         cache_mode=cache_mode, name=name)


class LiteLLMSolver(LLMSolver):
    """Any provider supported by the optional ``litellm`` package (raises ImportError if missing)."""

    backend_kind = "litellm"

    def __init__(self, model: Optional[str] = None, temperature: float = 0.0,
                 cache_dir: Optional[str] = DEFAULT_CACHE_DIR, seed: int = DEFAULT_SEED, max_tokens: int = 2048,
                 num_ctx: int = 16384, timeout_s: float = 300.0, cache_mode: Optional[str] = None,
                 max_prompt_tokens: Optional[int] = None, name: Optional[str] = None, **_ignored: Any) -> None:
        if not model:
            raise ValueError("LiteLLMSolver needs a model, e.g. make_solver('litellm:gpt-4o-mini')")
        backend = LiteLLMBackend(timeout_s=timeout_s)
        super().__init__(model, backend, temperature=temperature, seed=seed, max_tokens=max_tokens, num_ctx=num_ctx,
                         max_prompt_tokens=max_prompt_tokens, cache_dir=cache_dir, cache_mode=cache_mode, name=name)


_ALIASES = {"none": "null", "noop": "null", "oracle": "reference", "gold": "reference", "ref": "reference",
            "heur": "heuristic", "local": "ollama", "openai-compat": "openai", "openai_compat": "openai"}
_FLOAT_PARAMS = {"temperature", "timeout_s", "top_p"}
_INT_PARAMS = {"seed", "max_tokens", "num_ctx", "max_prompt_tokens", "max_checked", "max_files"}
_BOOL_PARAMS = {"self_check", "send_seed", "use_bug_ops"}


def _coerce(key: str, value: str) -> Any:
    if key in _FLOAT_PARAMS:
        return float(value)
    if key in _INT_PARAMS:
        return int(value)
    if key in _BOOL_PARAMS:
        return value.strip().lower() in ("1", "true", "yes", "on")
    return value


def make_solver(spec: str, **overrides: Any) -> BaseSolver:
    """Build a solver from ``null|reference|heuristic|ollama[:model]|openai[:model]|litellm:<model>``.

    Optional ``?key=value&...`` parameters are passed to the constructor
    (``temperature``, ``seed``, ``max_tokens``, ``num_ctx``, ``timeout_s``, ``base_url``,
    ``cache_dir``, ``cache_mode``, ``name`` ...); ``overrides`` win over both.
    """
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError("empty solver spec")
    text = spec.strip()
    query: Dict[str, Any] = {}
    if "?" in text:
        text, qs = text.split("?", 1)
        query = {k: _coerce(k, v) for k, v in urllib.parse.parse_qsl(qs, keep_blank_values=False)}
    base, _, arg = text.partition(":")
    base = _ALIASES.get(base.strip().lower(), base.strip().lower())
    arg = arg.strip()
    kwargs = dict(query)
    kwargs.update(overrides)
    if base == "null":
        return NullSolver()
    if base == "reference":
        return ReferenceSolver()
    if base == "heuristic":
        return HeuristicSolver(**{k: v for k, v in kwargs.items()
                                  if k in ("runner", "self_check", "max_files", "max_candidates", "max_checked",
                                           "per_candidate_timeout_s", "use_bug_ops", "name")})
    if base == "ollama":
        return OllamaSolver(model=arg or os.environ.get("FORGEBENCH_OLLAMA_MODEL") or DEFAULT_OLLAMA_MODEL, **kwargs)
    if base == "openai":
        return OpenAICompatSolver(model=arg or None, **kwargs)
    if base == "litellm":
        if not arg:
            raise ValueError("litellm needs a model: 'litellm:<model>'")
        return LiteLLMSolver(model=arg, **kwargs)
    raise ValueError(f"unknown solver {spec!r}; expected null|reference|heuristic|ollama[:model]|"
                     f"openai[:model]|litellm:<model>")


def default_solvers() -> List[BaseSolver]:
    return [make_solver(s) for s in DEFAULT_SOLVERS]
