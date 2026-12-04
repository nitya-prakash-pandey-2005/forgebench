"""Expert review log: append-only ``<run_dir>/review.jsonl`` (SPEC section 6).

One JSON object per decision::

    {"schema": "forgebench.review/v1", "run_id": "...", "task_id": "...",
     "decision": "approve|reject|flag|clear", "note": "...", "reviewer": "...", "ts": "2026-11-26T10:00:00Z"}

The latest decision per task wins; ``clear`` removes it. The file is never rewritten,
so the full audit trail of who decided what, and when, is kept.
"""
from __future__ import annotations

import datetime as _dt
import json
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .store import read_jsonl

SCHEMA = "forgebench.review/v1"
DECISIONS = ("approve", "reject", "flag", "clear")
MAX_NOTE = 4000
MAX_REVIEWER = 64


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class ReviewLog:
    """Thread-safe reader/writer for one run's ``review.jsonl``."""

    _locks: Dict[str, threading.Lock] = {}
    _locks_guard = threading.Lock()

    def __init__(self, run_dir: Path) -> None:
        self.path = Path(run_dir) / "review.jsonl"
        key = str(self.path.resolve())
        with ReviewLog._locks_guard:
            self._lock = ReviewLog._locks.setdefault(key, threading.Lock())
        self._cache: Tuple[Optional[Tuple[int, int]], List[Dict[str, Any]]] = (None, [])

    def _sig(self) -> Optional[Tuple[int, int]]:
        try:
            st = self.path.stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def records(self) -> List[Dict[str, Any]]:
        sig = self._sig()
        if sig is None:
            return []
        if self._cache[0] == sig:
            return self._cache[1]
        recs = [r for r in read_jsonl(self.path) if r.get("task_id") and r.get("decision") in DECISIONS]
        self._cache = (sig, recs)
        return recs

    def latest(self) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        for r in self.records():
            tid = str(r["task_id"])
            if r["decision"] == "clear":
                out.pop(tid, None)
            else:
                out[tid] = r
        return out

    def history(self, task_id: Optional[str] = None, limit: int = 500) -> List[Dict[str, Any]]:
        recs = self.records()
        if task_id is not None:
            recs = [r for r in recs if r.get("task_id") == task_id]
        return list(reversed(recs[-limit:]))

    def counts(self, universe: Iterable[str]) -> Dict[str, int]:
        ids = list(universe)
        latest = self.latest()
        c = {"approve": 0, "reject": 0, "flag": 0}
        for tid in ids:
            d = latest.get(tid)
            if d:
                c[d["decision"]] = c.get(d["decision"], 0) + 1
        decided = sum(c.values())
        return {"approved": c["approve"], "rejected": c["reject"], "flagged": c["flag"],
                "decided": decided, "pending": max(0, len(ids) - decided), "total": len(ids),
                "log_entries": len(self.records())}

    def append(self, run_id: str, task_id: str, decision: str, note: str = "",
               reviewer: str = "reviewer") -> Dict[str, Any]:
        if decision not in DECISIONS:
            raise ValueError(f"decision must be one of {DECISIONS}")
        rec = {
            "schema": SCHEMA,
            "run_id": run_id,
            "task_id": task_id,
            "decision": decision,
            "note": (note or "").strip()[:MAX_NOTE],
            "reviewer": ((reviewer or "reviewer").strip() or "reviewer")[:MAX_REVIEWER],
            "ts": _now_iso(),
        }
        line = json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            try:  # never glue a record onto a half-written last line
                with open(self.path, "rb") as fh:
                    fh.seek(0, 2)
                    if fh.tell() > 0:
                        fh.seek(-1, 2)
                        if fh.read(1) != b"\n":
                            line = "\n" + line
            except OSError:
                pass
            with open(self.path, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(line)
                fh.flush()
        return rec
