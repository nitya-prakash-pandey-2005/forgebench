"""Chat-completion backends for the LLM solvers (stdlib ``urllib`` only).

- :class:`OllamaBackend`        local Ollama server, ``POST /api/chat`` (stream off)
- :class:`OpenAICompatBackend`  any OpenAI-compatible ``POST {base}/chat/completions``
- :class:`LiteLLMBackend`       optional ``litellm`` package (import-guarded)

Every backend returns a :class:`Completion` or raises :class:`BackendError` with a
``kind`` in ``unreachable | timeout | http | bad_response | missing_dependency``.
Calls to one endpoint go through a process-wide semaphore (default 1 slot for
Ollama, 4 for remote APIs; env ``FORGEBENCH_LLM_CONCURRENCY``) so a pipeline that
calibrates tasks on 8 threads does not flood a CPU-only model server; the request
timeout only starts once the slot is acquired.
"""
from __future__ import annotations

import json
import os
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_OPENAI_URL = "https://api.openai.com/v1"
USER_AGENT = "forgebench-calibrate/1.0"


class BackendError(RuntimeError):
    """An LLM endpoint could not produce a completion (infrastructure, not model, failure)."""

    def __init__(self, kind: str, message: str, retryable: bool = False) -> None:
        super().__init__(f"{kind}: {message}")
        self.kind = kind
        self.retryable = retryable


@dataclass
class Completion:
    text: str
    meta: Dict[str, Any] = field(default_factory=dict)


# ------------------------------------------------------------------ concurrency

_SLOTS: Dict[str, threading.BoundedSemaphore] = {}
_SLOTS_GUARD = threading.Lock()


def endpoint_slot(endpoint: str, default: int) -> threading.BoundedSemaphore:
    """Process-wide semaphore per endpoint URL."""
    with _SLOTS_GUARD:
        sem = _SLOTS.get(endpoint)
        if sem is None:
            try:
                n = int(os.environ.get("FORGEBENCH_LLM_CONCURRENCY", "") or default)
            except ValueError:
                n = default
            sem = threading.BoundedSemaphore(max(1, n))
            _SLOTS[endpoint] = sem
        return sem


# ------------------------------------------------------------------ HTTP helpers

def _is_local(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1") or host.startswith("127.")


def _opener(url: str) -> urllib.request.OpenerDirector:
    # Local model servers must never be routed through a corporate HTTP proxy.
    if _is_local(url):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener()


def http_json(method: str, url: str, body: Optional[Dict[str, Any]] = None,
              headers: Optional[Dict[str, str]] = None, timeout_s: float = 60.0) -> Dict[str, Any]:
    """Send a JSON request and decode a JSON response, mapping failures to BackendError."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with _opener(url).open(req, timeout=timeout_s) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read()[:1500].decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            detail = ""
        raise BackendError("http", f"HTTP {exc.code} from {url}: {detail.strip()[:500]}",
                           retryable=exc.code in (408, 409, 429, 500, 502, 503, 504)) from exc
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, (socket.timeout, TimeoutError)):
            raise BackendError("timeout", f"no response from {url} within {timeout_s:.0f}s") from exc
        raise BackendError("unreachable", f"{url}: {reason}") from exc
    except (socket.timeout, TimeoutError) as exc:
        raise BackendError("timeout", f"no response from {url} within {timeout_s:.0f}s") from exc
    except (ConnectionError, OSError) as exc:
        raise BackendError("unreachable", f"{url}: {exc}") from exc
    try:
        out = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise BackendError("bad_response", f"non-JSON response from {url}: {raw[:200]!r}") from exc
    if not isinstance(out, dict):
        raise BackendError("bad_response", f"unexpected JSON from {url}: {type(out).__name__}")
    return out


def _with_retries(fn, retries: int, backoff_s: float):
    attempt = 0
    while True:
        try:
            return fn()
        except BackendError as exc:
            if not exc.retryable or attempt >= retries:
                raise
            time.sleep(backoff_s * (2 ** attempt))
            attempt += 1


# ------------------------------------------------------------------ Ollama

class OllamaBackend:
    """Local Ollama server. Never pulls models; a missing model is an HTTP error."""

    kind = "ollama"

    def __init__(self, base_url: Optional[str] = None, timeout_s: float = 900.0, keep_alive: str = "10m",
                 retries: int = 1, backoff_s: float = 2.0) -> None:
        self.base_url = (base_url or os.environ.get("FORGEBENCH_OLLAMA_URL") or DEFAULT_OLLAMA_URL).rstrip("/")
        self.timeout_s = float(timeout_s)
        self.keep_alive = keep_alive
        self.retries = int(retries)
        self.backoff_s = float(backoff_s)

    def chat(self, model: str, messages: List[Dict[str, str]], params: Dict[str, Any]) -> Completion:
        options: Dict[str, Any] = {
            "temperature": float(params.get("temperature", 0.0)),
            "seed": int(params.get("seed", 0)),
            "num_ctx": int(params.get("num_ctx", 8192)),
            "num_predict": int(params.get("max_tokens", 2048)),
        }
        if params.get("top_p") is not None:
            options["top_p"] = float(params["top_p"])
        body = {"model": model, "messages": messages, "stream": False, "keep_alive": self.keep_alive,
                "options": options}
        url = self.base_url + "/api/chat"
        slot = endpoint_slot(self.base_url, default=1)
        waited = time.perf_counter()
        with slot:
            queue_s = time.perf_counter() - waited
            t0 = time.perf_counter()
            data = _with_retries(lambda: http_json("POST", url, body, timeout_s=self.timeout_s),
                                 self.retries, self.backoff_s)
            wall = time.perf_counter() - t0
        if data.get("error"):
            raise BackendError("http", f"ollama error: {data['error']}")
        msg = data.get("message") or {}
        text = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(text, str):
            raise BackendError("bad_response", "ollama response has no message.content")

        def secs(key: str) -> Optional[float]:
            v = data.get(key)
            return round(v / 1e9, 3) if isinstance(v, (int, float)) else None

        meta = {
            "backend": self.kind, "model": data.get("model", model),
            "prompt_tokens": data.get("prompt_eval_count"), "completion_tokens": data.get("eval_count"),
            "done_reason": data.get("done_reason"), "total_duration_s": secs("total_duration"),
            "load_duration_s": secs("load_duration"), "prompt_eval_s": secs("prompt_eval_duration"),
            "eval_s": secs("eval_duration"), "wall_s": round(wall, 3), "queue_s": round(queue_s, 3),
        }
        return Completion(text=text, meta=meta)

    def list_models(self, timeout_s: float = 5.0) -> List[str]:
        data = http_json("GET", self.base_url + "/api/tags", timeout_s=timeout_s)
        return sorted(str(m.get("name")) for m in data.get("models") or [] if isinstance(m, dict))

    def available(self, model: Optional[str] = None, timeout_s: float = 3.0) -> bool:
        """True if the server answers (and, when ``model`` is given, has it locally)."""
        try:
            names = self.list_models(timeout_s=timeout_s)
        except BackendError:
            return False
        if model is None:
            return True
        return model in names or (":" not in model and f"{model}:latest" in names)


# ------------------------------------------------------------------ OpenAI-compatible

class OpenAICompatBackend:
    """OpenAI-compatible chat completions (OpenAI, vLLM, LM Studio, Ollama's /v1, ...)."""

    kind = "openai"

    def __init__(self, base_url: Optional[str] = None, api_key: Optional[str] = None, timeout_s: float = 300.0,
                 retries: int = 2, backoff_s: float = 2.0, send_seed: bool = True) -> None:
        self.base_url = (base_url or os.environ.get("FORGEBENCH_LLM_BASE_URL") or DEFAULT_OPENAI_URL).rstrip("/")
        self.api_key = api_key if api_key is not None else os.environ.get("FORGEBENCH_LLM_API_KEY", "")
        self.timeout_s = float(timeout_s)
        self.retries = int(retries)
        self.backoff_s = float(backoff_s)
        self.send_seed = bool(send_seed)

    def chat(self, model: str, messages: List[Dict[str, str]], params: Dict[str, Any]) -> Completion:
        body: Dict[str, Any] = {
            "model": model, "messages": messages,
            "temperature": float(params.get("temperature", 0.0)),
            "max_tokens": int(params.get("max_tokens", 2048)),
        }
        if self.send_seed:
            body["seed"] = int(params.get("seed", 0))
        if params.get("top_p") is not None:
            body["top_p"] = float(params["top_p"])
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        url = self.base_url + "/chat/completions"
        slot = endpoint_slot(self.base_url, default=1 if _is_local(self.base_url) else 4)
        waited = time.perf_counter()
        with slot:
            queue_s = time.perf_counter() - waited
            t0 = time.perf_counter()
            data = _with_retries(lambda: http_json("POST", url, body, headers=headers, timeout_s=self.timeout_s),
                                 self.retries, self.backoff_s)
            wall = time.perf_counter() - t0
        try:
            choice = (data.get("choices") or [])[0]
            text = (choice.get("message") or {}).get("content")
        except (IndexError, AttributeError, TypeError):
            text, choice = None, {}
        if not isinstance(text, str):
            raise BackendError("bad_response", f"no choices[0].message.content in response: {str(data)[:200]}")
        usage = data.get("usage") or {}
        meta = {
            "backend": self.kind, "model": data.get("model", model),
            "prompt_tokens": usage.get("prompt_tokens"), "completion_tokens": usage.get("completion_tokens"),
            "done_reason": choice.get("finish_reason"), "system_fingerprint": data.get("system_fingerprint"),
            "wall_s": round(wall, 3), "queue_s": round(queue_s, 3),
        }
        return Completion(text=text, meta=meta)


# ------------------------------------------------------------------ LiteLLM (optional)

class LiteLLMBackend:
    """Optional backend via the ``litellm`` package (100+ providers)."""

    kind = "litellm"

    def __init__(self, timeout_s: float = 300.0) -> None:
        try:
            import litellm  # type: ignore[import-not-found]
        except ImportError as exc:  # pragma: no cover - depends on the environment
            raise ImportError("LiteLLMSolver needs the optional 'litellm' package "
                              "(pip install 'forgebench[llm]')") from exc
        self._litellm = litellm
        self.timeout_s = float(timeout_s)

    def chat(self, model: str, messages: List[Dict[str, str]], params: Dict[str, Any]) -> Completion:
        t0 = time.perf_counter()
        try:
            resp = self._litellm.completion(model=model, messages=messages,
                                            temperature=float(params.get("temperature", 0.0)),
                                            seed=int(params.get("seed", 0)),
                                            max_tokens=int(params.get("max_tokens", 2048)),
                                            timeout=self.timeout_s)
        except Exception as exc:  # noqa: BLE001 - litellm raises many provider-specific types
            name = type(exc).__name__.lower()
            kind = "timeout" if "timeout" in name else ("unreachable" if "connection" in name else "http")
            raise BackendError(kind, f"litellm: {type(exc).__name__}: {exc}") from exc
        try:
            text = resp.choices[0].message.content
        except (AttributeError, IndexError, TypeError) as exc:
            raise BackendError("bad_response", "litellm response has no choices[0].message.content") from exc
        usage = getattr(resp, "usage", None)
        meta = {"backend": self.kind, "model": model,
                "prompt_tokens": getattr(usage, "prompt_tokens", None),
                "completion_tokens": getattr(usage, "completion_tokens", None),
                "wall_s": round(time.perf_counter() - t0, 3)}
        return Completion(text=text or "", meta=meta)
