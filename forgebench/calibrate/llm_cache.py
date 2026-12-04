"""On-disk cache for LLM completions: reruns are repeatable and instant.

Key = sha256 of the canonical JSON of ``{backend, model, messages, params, sample_idx,
prompt_version}`` (the base URL and API key are NOT part of the key, so a cache built
on one machine replays on another). One JSON file per key:
``<root>/<key[:2]>/<key>.json`` holding the request summary, the raw completion text
and backend metadata (token counts, durations).

Modes (constructor argument or env ``FORGEBENCH_LLM_CACHE_MODE``):
    ``readwrite`` (default)  read hits, store misses
    ``replay``               read only; a miss is an error, the backend is never called
    ``refresh``              always call the backend, overwrite the entry
    ``off``                  no cache
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

CACHE_MODES = ("readwrite", "replay", "refresh", "off")
DEFAULT_CACHE_DIR = os.path.join("out", "llm_cache")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def cache_key(payload: Dict[str, Any]) -> str:
    """sha256 hex digest of the canonical JSON of ``payload``."""
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


class LLMCache:
    """Content-addressed JSON cache. Thread-safe for concurrent writers (atomic rename)."""

    def __init__(self, root: Optional[str] = None, mode: Optional[str] = None) -> None:
        self.root = Path(root or os.environ.get("FORGEBENCH_LLM_CACHE_DIR") or DEFAULT_CACHE_DIR)
        mode = (mode or os.environ.get("FORGEBENCH_LLM_CACHE_MODE") or "readwrite").strip().lower()
        if mode not in CACHE_MODES:
            raise ValueError(f"cache mode must be one of {CACHE_MODES}, got {mode!r}")
        self.mode = mode
        self.hits = 0
        self.misses = 0
        self.writes = 0

    @property
    def readable(self) -> bool:
        return self.mode in ("readwrite", "replay")

    @property
    def writable(self) -> bool:
        return self.mode in ("readwrite", "refresh")

    def path(self, key: str) -> Path:
        return self.root / key[:2] / f"{key}.json"

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        if not self.readable:
            return None
        p = self.path(key)
        try:
            with open(p, "r", encoding="utf-8") as fh:
                record = json.load(fh)
        except (OSError, ValueError):
            self.misses += 1
            return None
        if not isinstance(record, dict) or record.get("key") != key or not isinstance(record.get("text"), str):
            self.misses += 1
            return None
        self.hits += 1
        return record

    def put(self, key: str, record: Dict[str, Any]) -> Optional[Path]:
        if not self.writable:
            return None
        p = self.path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        body = dict(record)
        body["key"] = key
        text = json.dumps(body, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
        fd, tmp = tempfile.mkstemp(prefix=f".{key[:8]}.", suffix=".tmp", dir=str(p.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
            os.replace(tmp, p)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        self.writes += 1
        return p

    def stats(self) -> Dict[str, Any]:
        return {"root": self.root.as_posix(), "mode": self.mode, "hits": self.hits,
                "misses": self.misses, "writes": self.writes}
