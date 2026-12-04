"""Sequential, deterministic identifiers such as ``LN-0001``."""
from __future__ import annotations


class SequentialIds:
    def __init__(self, prefix: str, width: int = 4) -> None:
        if not prefix.isalnum():
            raise ValueError(f"id prefix must be alphanumeric, got {prefix!r}")
        self.prefix = prefix.upper()
        self.width = width
        self._next = 1

    def next(self) -> str:
        value = f"{self.prefix}-{self._next:0{self.width}d}"
        self._next += 1
        return value
