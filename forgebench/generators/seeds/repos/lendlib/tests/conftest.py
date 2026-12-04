"""Fixtures: a small catalogue, four members, a fine ledger and a loan service."""
from __future__ import annotations

import pytest

from lendlib.catalogue import Catalogue, Media, Title
from lendlib.clock import ManualClock, utc
from lendlib.fines import DailyFine, FineLedger
from lendlib.holds import HoldQueue
from lendlib.loans import LoanService
from lendlib.members import Member, MemberRegistry, MembershipType

TITLES = [
    ("9780000000011", "The Quiet Orchard", "Mira Hollis", Media.BOOK, 2019, ["C0001", "C0002"]),
    ("9780000000028", "Rivers of Data", "Tomas Brandt", Media.BOOK, 2022, ["C0003", "C0008"]),
    ("9780000000035", "Clockwork Harbour", "Mira Hollis", Media.DVD, 2021, ["C0004"]),
    ("9780000000042", "Voices of the Valley", "Ines Carvalho", Media.AUDIOBOOK, 2018, ["C0005"]),
    ("9780000000059", "Weekly Science Digest", "Editorial Team", Media.MAGAZINE, 2026, ["C0006"]),
    ("9780000000066", "Patterns of the Sea", "Ana Ruiz", Media.BOOK, 2015,
     ["C0010", "C0011", "C0012", "C0013", "C0014", "C0015", "C0016"]),
]


@pytest.fixture
def clock() -> ManualClock:
    return ManualClock(utc(2026, 1, 5, 10, 0))


@pytest.fixture
def catalogue() -> Catalogue:
    library = Catalogue()
    for isbn, name, author, media, year, barcodes in TITLES:
        library.add_title(Title(isbn, name, author, media, year))
        for barcode in barcodes:
            library.add_copy(barcode, isbn)
    return library


@pytest.fixture
def members() -> MemberRegistry:
    registry = MemberRegistry()
    registry.add(Member("M001", "Ana Lima", MembershipType.STANDARD))
    registry.add(Member("M002", "Ben Osei", MembershipType.STUDENT))
    registry.add(Member("M003", "Cleo Park", MembershipType.SENIOR))
    registry.add(Member("M004", "Dev Rao", MembershipType.STAFF))
    return registry


@pytest.fixture
def ledger() -> FineLedger:
    return FineLedger()


@pytest.fixture
def holds(clock) -> HoldQueue:
    return HoldQueue(clock)


@pytest.fixture
def service(catalogue, members, clock, ledger) -> LoanService:
    return LoanService(catalogue, members, clock, DailyFine(), ledger)
