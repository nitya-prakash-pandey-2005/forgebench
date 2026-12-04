"""Shared solver types.

Every solver satisfies the frozen ``forgebench.models.Solver`` protocol
(``name`` + ``solve(task) -> List[FileBlob]``). ForgeBench solvers additionally
implement ``attempt(task, sample_idx=0) -> SolveOutcome`` so the calibrator can
record *why* an attempt produced nothing (backend down, unparsable answer, ...)
and per-attempt metadata (LLM cache key, tokens, chosen repair, ...).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from forgebench.models import FileBlob, Task

# error_kind values an attempt can carry before any test is run
NO_PATCH = "no_patch"            # solver chose not to change anything / found nothing
INVALID_PATCH = "invalid_patch"  # every proposed file was rejected by the path policy
BACKEND_ERROR = "backend_error"  # LLM endpoint unreachable / timed out / HTTP error (infrastructure)
CRASH = "crash"                  # the solver itself raised


@dataclass
class SolveOutcome:
    files: List[FileBlob] = field(default_factory=list)
    error: Optional[str] = None
    error_kind: Optional[str] = None
    meta: Dict[str, Any] = field(default_factory=dict)


class BaseSolver:
    """Convenience base: ``solve`` delegates to ``attempt``."""

    name = "base"
    control = False          # sanity controls (null / reference) are excluded from pass rates
    stochastic = False       # True => the calibrator draws ``samples`` attempts for pass@k

    def attempt(self, task: Task, sample_idx: int = 0) -> SolveOutcome:  # pragma: no cover - abstract
        raise NotImplementedError

    def solve(self, task: Task) -> List[FileBlob]:
        return list(self.attempt(task, 0).files)

    def describe(self) -> Dict[str, Any]:
        return {"name": self.name, "class": type(self).__name__, "control": self.control,
                "stochastic": self.stochastic}

    def __repr__(self) -> str:
        return f"{type(self).__name__}(name={self.name!r})"
