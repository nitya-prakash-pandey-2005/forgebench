"""Deterministic, human-friendly identifiers (``ORD-00001``, ``ORD-00002`` ...)."""
from __future__ import annotations


class SequentialIds:
    """Hands out ``<PREFIX>-<zero padded counter>`` ids in order."""

    def __init__(self, prefix: str, start: int = 1, width: int = 5) -> None:
        if not prefix or not prefix.isalnum():
            raise ValueError(f"id prefix must be alphanumeric, got {prefix!r}")
        if start < 1:
            raise ValueError("ids start at 1")
        self.prefix = prefix.upper()
        self.width = width
        self._next = start

    def peek(self) -> str:
        """The id :meth:`next` will return, without consuming it."""
        return f"{self.prefix}-{self._next:0{self.width}d}"

    def next(self) -> str:
        value = self.peek()
        self._next += 1
        return value
