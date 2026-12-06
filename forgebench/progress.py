"""Structured progress output for a pipeline run (``forgebench run --progress-jsonl PATH``).

:class:`JsonlProgress` is an ``on_event`` listener for :class:`forgebench.pipeline.Pipeline`:
it appends every event (``run_start``, ``stage_start``, ``progress``, ``task``,
``stage_end``, ``run_end``) as one JSON line and flushes, so another process (the
dashboard's live forge) can tail the file while the run is still going.

:func:`tee` combines several listeners into one; ``None`` entries are ignored.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Mapping, Optional

Listener = Callable[[Dict[str, Any]], None]

__all__ = ["JsonlProgress", "tee"]


class JsonlProgress:
    """Append pipeline events to a JSON Lines file (thread-safe, line-buffered)."""

    def __init__(self, path: "str | Path") -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.path, "a", encoding="utf-8")
        self._lock = threading.Lock()
        self._seq = 0

    def __call__(self, event: Mapping[str, Any]) -> None:
        with self._lock:
            if self._fh.closed:
                return
            self._seq += 1
            rec = {"seq": self._seq, "ts": round(time.time(), 3), **dict(event)}
            self._fh.write(json.dumps(rec, ensure_ascii=False, default=str, separators=(",", ":")) + "\n")
            self._fh.flush()

    def close(self) -> None:
        with self._lock:
            if not self._fh.closed:
                self._fh.close()


def tee(*listeners: Optional[Listener]) -> Optional[Listener]:
    """One listener that forwards each event to every non-``None`` listener (errors are isolated)."""
    active = [fn for fn in listeners if fn is not None]
    if not active:
        return None
    if len(active) == 1:
        return active[0]

    def fan_out(event: Dict[str, Any]) -> None:
        for fn in active:
            try:
                fn(event)
            except Exception:  # noqa: BLE001 - one broken listener must not starve the others
                pass

    return fan_out
