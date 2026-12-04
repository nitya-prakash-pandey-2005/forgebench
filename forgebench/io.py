"""JSON / JSONL persistence helpers for ForgeBench objects.

Owned by R2 (core). Everything here is stdlib-only and works against the frozen
contracts in :mod:`forgebench.models` (``to_dict`` / ``from_dict``).

Main entry points
-----------------
- :func:`write_jsonl` / :func:`read_jsonl` / :func:`iter_jsonl` - generic JSONL IO.
- :func:`save_tasks` / :func:`load_tasks` - :class:`Task` round trip.
- :func:`save_reports` / :func:`load_reports` - :class:`ValidationReport` round trip.
- :func:`save_calibrations` / :func:`load_calibrations` - :class:`CalibrationResult` round trip.
- :func:`stable_task_id` / :func:`ensure_task_id` - deterministic ``<origin>-<sha1[:10]>`` ids.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import tempfile
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Union

from .models import (
    CalibrationResult,
    Difficulty,
    FileBlob,
    Origin,
    SolverAttempt,
    Task,
    ValidationReport,
)

PathLike = Union[str, "os.PathLike[str]"]

__all__ = [
    "to_jsonable",
    "write_json",
    "read_json",
    "write_jsonl",
    "append_jsonl",
    "read_jsonl",
    "iter_jsonl",
    "save_tasks",
    "load_tasks",
    "save_reports",
    "load_reports",
    "save_calibrations",
    "load_calibrations",
    "report_from_dict",
    "calibration_from_dict",
    "canonical_task_content",
    "stable_task_id",
    "ensure_task_id",
    "file_sha256",
]


# --------------------------------------------------------------------- generic


def to_jsonable(obj: Any) -> Any:
    """Convert models / dataclasses / enums / paths into plain JSON values."""
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, Enum):
        return obj.value
    to_dict = getattr(obj, "to_dict", None)
    if callable(to_dict):
        return to_jsonable(to_dict())
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: to_jsonable(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, dict):
        return {str(to_jsonable(k)): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, Path):
        return obj.as_posix()
    return str(obj)


def _atomic_write_text(path: PathLike, text: str) -> Path:
    """Write ``text`` to ``path`` atomically (temp file + rename)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{p.name}.", suffix=".tmp", dir=str(p.parent))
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
    return p


def write_json(path: PathLike, obj: Any, indent: int = 2) -> Path:
    """Atomically write ``obj`` as pretty JSON."""
    text = json.dumps(to_jsonable(obj), indent=indent, ensure_ascii=False, sort_keys=False)
    return _atomic_write_text(path, text + "\n")


def read_json(path: PathLike) -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _dumps_line(record: Any) -> str:
    return json.dumps(to_jsonable(record), ensure_ascii=False, separators=(",", ":"))


def write_jsonl(path: PathLike, records: Iterable[Any]) -> int:
    """Atomically write ``records`` (models, dataclasses or dicts) as JSONL.

    Returns the number of records written.
    """
    lines = [_dumps_line(r) for r in records]
    _atomic_write_text(path, "".join(line + "\n" for line in lines))
    return len(lines)


def append_jsonl(path: PathLike, records: Iterable[Any]) -> int:
    """Append ``records`` to a JSONL file (created if missing)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(p, "a", encoding="utf-8", newline="\n") as fh:
        for r in records:
            fh.write(_dumps_line(r) + "\n")
            n += 1
    return n


def iter_jsonl(path: PathLike) -> Iterator[Dict[str, Any]]:
    """Yield one dict per non-blank line. Raises ``ValueError`` with the line number on bad JSON."""
    with open(path, "r", encoding="utf-8-sig") as fh:
        for lineno, line in enumerate(fh, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{lineno}: invalid JSON ({exc.msg})") from exc


def read_jsonl(path: PathLike) -> List[Dict[str, Any]]:
    return list(iter_jsonl(path))


# ------------------------------------------------------------------ model IO


def report_from_dict(d: Dict[str, Any]) -> ValidationReport:
    """Build a :class:`ValidationReport` from a dict, ignoring unknown keys."""
    names = {f.name for f in dataclasses.fields(ValidationReport)}
    kwargs = {k: v for k, v in d.items() if k in names}
    kwargs["reasons"] = list(kwargs.get("reasons") or [])
    return ValidationReport(**kwargs)


def calibration_from_dict(d: Dict[str, Any]) -> CalibrationResult:
    """Build a :class:`CalibrationResult` from a dict, ignoring unknown keys."""
    attempt_names = {f.name for f in dataclasses.fields(SolverAttempt)}
    attempts = [
        SolverAttempt(**{k: v for k, v in a.items() if k in attempt_names})
        for a in (d.get("attempts") or [])
    ]
    names = {f.name for f in dataclasses.fields(CalibrationResult)}
    kwargs = {k: v for k, v in d.items() if k in names and k not in ("attempts", "difficulty")}
    return CalibrationResult(
        attempts=attempts,
        difficulty=Difficulty(d.get("difficulty") or Difficulty.UNSOLVED.value),
        **kwargs,
    )


def save_tasks(path: PathLike, tasks: Iterable[Task]) -> int:
    return write_jsonl(path, (t.to_dict() for t in tasks))


def load_tasks(path: PathLike) -> List[Task]:
    out: List[Task] = []
    for i, d in enumerate(iter_jsonl(path), start=1):
        try:
            out.append(Task.from_dict(d))
        except Exception as exc:  # noqa: BLE001 - surface the record index
            raise ValueError(f"{path}: record {i} is not a valid Task ({type(exc).__name__}: {exc})") from exc
    return out


def save_reports(path: PathLike, reports: Iterable[ValidationReport]) -> int:
    return write_jsonl(path, (r.to_dict() for r in reports))


def load_reports(path: PathLike) -> List[ValidationReport]:
    return [report_from_dict(d) for d in iter_jsonl(path)]


def save_calibrations(path: PathLike, results: Iterable[CalibrationResult]) -> int:
    return write_jsonl(path, (r.to_dict() for r in results))


def load_calibrations(path: PathLike) -> List[CalibrationResult]:
    return [calibration_from_dict(d) for d in iter_jsonl(path)]


# ------------------------------------------------------------------ task ids


def _blobs(blobs: Iterable[FileBlob]) -> List[List[str]]:
    return sorted([[b.path, b.content] for b in blobs], key=lambda x: x[0])


def canonical_task_content(task: Task) -> str:
    """Canonical JSON of the *content* of a task (what defines it).

    Excludes fields assigned later in the pipeline (``task_id``, ``difficulty``,
    ``tags``, ``metadata``, ``source``) so the id is stable across stages.
    """
    kind = getattr(task.kind, "value", task.kind)
    language = getattr(task.language, "value", task.language)
    origin = getattr(task.origin, "value", task.origin)
    payload = {
        "kind": kind,
        "language": language,
        "origin": origin,
        "parent_id": task.parent_id,
        "title": task.title,
        "prompt": task.prompt,
        "workspace": _blobs(task.workspace),
        "reference_solution": _blobs(task.reference_solution),
        "tests": {
            "framework": task.tests.framework,
            "files": _blobs(task.tests.files),
            "command": list(task.tests.command),
        },
    }
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def stable_task_id(task: Task, origin: Optional[Union[str, Origin]] = None) -> str:
    """Return ``"<origin>-<sha1[:10]>"`` computed from :func:`canonical_task_content`."""
    o = origin if origin is not None else task.origin
    o = getattr(o, "value", o)
    digest = hashlib.sha1(canonical_task_content(task).encode("utf-8")).hexdigest()
    return f"{o}-{digest[:10]}"


def ensure_task_id(task: Task) -> Task:
    """Fill ``task.task_id`` in place if it is empty; returns the task."""
    if not getattr(task, "task_id", None):
        task.task_id = stable_task_id(task)
    return task


def file_sha256(path: PathLike) -> Optional[str]:
    """sha256 of a file, or None if it does not exist."""
    p = Path(path)
    if not p.is_file():
        return None
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()
