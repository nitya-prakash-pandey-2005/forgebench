import pytest

from lendlib.catalogue import CopyStatus, Media, Title, normalise_isbn
from lendlib.errors import NotFoundError, ValidationError


def test_title_normalises_isbn_and_fields():
    title = Title("978-0-00-000099-9", " Some Book ", " An Author ", "dvd", 2020)
    assert (title.isbn, title.title, title.author, title.media) == (
        "9780000000999", "Some Book", "An Author", Media.DVD)


def test_invalid_titles_are_rejected():
    for bad in ("12345", "97800000000AB", ""):
        with pytest.raises(ValidationError):
            Title(bad, "T", "A")
    with pytest.raises(ValidationError):
        Title("9780000000998", " ", "A")
    with pytest.raises(ValidationError):
        Title("9780000000998", "T", "A", year=1200)


def test_isbn10_with_check_digit_x_is_accepted():
    assert normalise_isbn("0-306-40615-X") == "030640615X"


def test_duplicate_titles_and_barcodes_are_rejected(catalogue):
    with pytest.raises(ValidationError):
        catalogue.add_title(Title("9780000000011", "Copycat", "Someone"))
    with pytest.raises(ValidationError):
        catalogue.add_copy("c0001", "9780000000011")


def test_copies_need_a_known_title_and_a_valid_barcode(catalogue):
    with pytest.raises(NotFoundError):
        catalogue.add_copy("C0099", "9780000000998")
    with pytest.raises(ValidationError):
        catalogue.add_copy("99", "9780000000011")


def test_copies_of_and_available_copies(catalogue):
    assert [copy.barcode for copy in catalogue.copies_of("978-0-00-000002-8")] == ["C0003", "C0008"]
    catalogue.mark_lost("C0003")
    assert [copy.barcode for copy in catalogue.available_copies("9780000000028")] == ["C0008"]


def test_mark_lost_changes_the_copy_status(catalogue):
    assert catalogue.mark_lost("c0005").status is CopyStatus.LOST
    assert catalogue.copy("C0005").status is CopyStatus.LOST


def test_search_is_case_insensitive_over_title_and_author(catalogue):
    assert [title.title for title in catalogue.search("HOLLIS")] == ["Clockwork Harbour", "The Quiet Orchard"]
    assert [title.title for title in catalogue.search("data")] == ["Rivers of Data"]
    assert catalogue.search("  ") == []


def test_by_author_lists_oldest_first(catalogue):
    assert [title.year for title in catalogue.by_author("mira hollis")] == [2019, 2021]


def test_unknown_lookups_raise(catalogue):
    with pytest.raises(NotFoundError):
        catalogue.copy("C9999")
    with pytest.raises(NotFoundError):
        catalogue.title("9780000000998")
