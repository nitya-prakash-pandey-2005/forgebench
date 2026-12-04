"""Titles (what the library holds) and copies (the physical items that are lent)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Dict, List

from .errors import NotFoundError, ValidationError


class Media(str, Enum):
    BOOK = "book"
    DVD = "dvd"
    AUDIOBOOK = "audiobook"
    MAGAZINE = "magazine"


class CopyStatus(str, Enum):
    AVAILABLE = "available"
    ON_LOAN = "on_loan"
    LOST = "lost"


ISBN_PATTERN = re.compile(r"^(\d{9}[\dX]|\d{13})$")
BARCODE_PATTERN = re.compile(r"^[A-Z]{1,3}\d{3,8}$")


def normalise_isbn(isbn: str) -> str:
    """Strip hyphens and spaces; accept ISBN-10 or ISBN-13 shapes."""
    value = str(isbn).replace("-", "").replace(" ", "").upper()
    if not ISBN_PATTERN.match(value):
        raise ValidationError(f"invalid ISBN: {isbn!r}")
    return value


def normalise_barcode(barcode: str) -> str:
    value = str(barcode).strip().upper()
    if not BARCODE_PATTERN.match(value):
        raise ValidationError(f"invalid barcode: {barcode!r}")
    return value


@dataclass(frozen=True)
class Title:
    isbn: str
    title: str
    author: str
    media: Media = Media.BOOK
    year: int = 2000

    def __post_init__(self) -> None:
        object.__setattr__(self, "isbn", normalise_isbn(self.isbn))
        for name in ("title", "author"):
            value = str(getattr(self, name)).strip()
            if not value:
                raise ValidationError(f"{name} is required")
            object.__setattr__(self, name, value)
        object.__setattr__(self, "media", Media(self.media))
        if not 1450 <= self.year <= 2100:
            raise ValidationError(f"implausible publication year: {self.year}")


@dataclass
class Copy:
    barcode: str
    isbn: str
    status: CopyStatus = CopyStatus.AVAILABLE


class Catalogue:
    """Every title and every physical copy."""

    def __init__(self) -> None:
        self._titles: Dict[str, Title] = {}
        self._copies: Dict[str, Copy] = {}

    def add_title(self, title: Title) -> Title:
        if title.isbn in self._titles:
            raise ValidationError(f"duplicate ISBN: {title.isbn}")
        self._titles[title.isbn] = title
        return title

    def add_copy(self, barcode: str, isbn: str) -> Copy:
        code = normalise_barcode(barcode)
        if code in self._copies:
            raise ValidationError(f"duplicate barcode: {code}")
        title = self.title(isbn)
        copy = Copy(code, title.isbn)
        self._copies[code] = copy
        return copy

    def title(self, isbn: str) -> Title:
        key = normalise_isbn(isbn)
        try:
            return self._titles[key]
        except KeyError:
            raise NotFoundError(f"unknown ISBN: {key}") from None

    def copy(self, barcode: str) -> Copy:
        key = normalise_barcode(barcode)
        try:
            return self._copies[key]
        except KeyError:
            raise NotFoundError(f"unknown copy: {key}") from None

    def copies_of(self, isbn: str) -> List[Copy]:
        key = self.title(isbn).isbn
        return [self._copies[code] for code in sorted(self._copies) if self._copies[code].isbn == key]

    def available_copies(self, isbn: str) -> List[Copy]:
        return [copy for copy in self.copies_of(isbn) if copy.status is CopyStatus.AVAILABLE]

    def search(self, text: str) -> List[Title]:
        """Titles whose title or author contains ``text`` (case-insensitive)."""
        needle = text.strip().lower()
        if not needle:
            return []
        found = [title for title in self._titles.values()
                 if needle in title.title.lower() or needle in title.author.lower()]
        return sorted(found, key=lambda title: (title.title.lower(), title.isbn))

    def by_author(self, author: str) -> List[Title]:
        """Titles by exactly ``author`` (case-insensitive), oldest first."""
        wanted = author.strip().lower()
        found = [title for title in self._titles.values() if title.author.lower() == wanted]
        return sorted(found, key=lambda title: (title.year, title.title.lower()))

    def mark_lost(self, barcode: str) -> Copy:
        copy = self.copy(barcode)
        copy.status = CopyStatus.LOST
        return copy
