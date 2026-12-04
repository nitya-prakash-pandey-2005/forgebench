import pytest

from textkit import parse_pairs, slugify, top_words, truncate_words


def test_slugify_basic():
    assert slugify("Hello World") == "hello-world"


def test_slugify_collapses_runs():
    assert slugify("Hello,   World!!") == "hello-world"
    assert slugify("a -- b") == "a-b"


def test_slugify_strips_edges():
    assert slugify("  --Rock & Roll--  ") == "rock-roll"


def test_slugify_keeps_digits():
    assert slugify("Python 3.12 Release") == "python-3-12-release"


def test_slugify_non_ascii_becomes_separator():
    assert slugify("Café Menu") == "caf-menu"


def test_slugify_empty():
    assert slugify("") == ""
    assert slugify("!!!") == ""


def test_slugify_max_length():
    assert slugify("Hello World", max_length=5) == "hello"
    assert slugify("Hello World", max_length=6) == "hello"
    assert slugify("Hello World", max_length=7) == "hello-w"
    assert slugify("Hello World", max_length=11) == "hello-world"
    assert slugify("Hello World", max_length=50) == "hello-world"


def test_truncate_short_text_unchanged():
    assert truncate_words("one  two", 2) == "one  two"
    assert truncate_words("one two", 5) == "one two"


def test_truncate_drops_words():
    assert truncate_words("one two three four", 2) == "one two..."


def test_truncate_normalises_spaces_when_cut():
    assert truncate_words("  one   two three ", 2) == "one two..."


def test_truncate_custom_suffix():
    assert truncate_words("a b c", 1, suffix=" [more]") == "a [more]"
    assert truncate_words("a b c", 2, suffix="") == "a b"


def test_truncate_rejects_bad_limit():
    with pytest.raises(ValueError):
        truncate_words("a b", 0)


def test_parse_pairs_basic():
    assert parse_pairs("a=1;b=2") == {"a": "1", "b": "2"}


def test_parse_pairs_strips_whitespace():
    assert parse_pairs(" name = Ada Lovelace ; role= admin") == {"name": "Ada Lovelace", "role": "admin"}


def test_parse_pairs_ignores_empty_segments():
    assert parse_pairs("a=1;; ;b=2;") == {"a": "1", "b": "2"}
    assert parse_pairs("") == {}


def test_parse_pairs_splits_on_first_equals():
    assert parse_pairs("expr=x=y+1") == {"expr": "x=y+1"}


def test_parse_pairs_empty_value_allowed():
    assert parse_pairs("flag=") == {"flag": ""}


def test_parse_pairs_rejects_missing_equals():
    with pytest.raises(ValueError):
        parse_pairs("a=1;oops")


def test_parse_pairs_rejects_empty_key():
    with pytest.raises(ValueError):
        parse_pairs(" =5")


def test_parse_pairs_rejects_duplicate_key():
    with pytest.raises(ValueError):
        parse_pairs("a=1; a=2")


def test_top_words_ranks_by_count():
    assert top_words("b a b c b a", 2) == [("b", 3), ("a", 2)]


def test_top_words_ties_alphabetical():
    assert top_words("pear apple fig", 3) == [("apple", 1), ("fig", 1), ("pear", 1)]


def test_top_words_case_and_punctuation():
    assert top_words("Don't stop. DON'T! stop, go", 2) == [("don't", 2), ("stop", 2)]


def test_top_words_n_larger_than_vocabulary():
    assert top_words("x y", 10) == [("x", 1), ("y", 1)]


def test_top_words_empty_text_and_zero():
    assert top_words("", 3) == []
    assert top_words("a a", 0) == []
