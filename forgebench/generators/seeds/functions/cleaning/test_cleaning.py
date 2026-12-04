import pytest

from cleaning import dedupe, forward_fill, normalize_phone, parse_bool


def test_phone_national_number():
    assert normalize_phone("(415) 555-0123") == "+14155550123"


def test_phone_with_plus_kept():
    assert normalize_phone("+44 20 7946 0958") == "+442079460958"


def test_phone_eleven_digits_with_country_code():
    assert normalize_phone("1-415-555-0123") == "+14155550123"


def test_phone_custom_country_code():
    assert normalize_phone("20 7946 0958 ", country_code="44") == "+442079460958"
    assert normalize_phone("44 207 946 095", country_code="44") == "+44207946095"


def test_phone_eleven_digits_wrong_prefix_rejected():
    with pytest.raises(ValueError):
        normalize_phone("24155550123")


def test_phone_length_limits():
    assert normalize_phone("+1234 5678") == "+12345678"
    assert normalize_phone("+123456789012345") == "+123456789012345"
    with pytest.raises(ValueError):
        normalize_phone("+1234567")
    with pytest.raises(ValueError):
        normalize_phone("+1234567890123456")


def test_phone_garbage_rejected():
    with pytest.raises(ValueError):
        normalize_phone("call me")
    with pytest.raises(ValueError):
        normalize_phone("555-0123")
    with pytest.raises(ValueError):
        normalize_phone("123456789012")


def test_dedupe_keeps_first_and_order():
    assert dedupe([3, 1, 3, 2, 1]) == [3, 1, 2]


def test_dedupe_with_key():
    rows = [("a@x.io", 1), ("B@x.io", 2), ("A@X.IO", 3)]
    assert dedupe(rows, key=lambda r: r[0].lower()) == [("a@x.io", 1), ("B@x.io", 2)]


def test_dedupe_empty_and_unique():
    assert dedupe([]) == []
    assert dedupe(["x", "y"]) == ["x", "y"]


def test_dedupe_falsy_values():
    assert dedupe([0, "", 0, None, "", None]) == [0, "", None]


def test_forward_fill_basic():
    assert forward_fill([1, None, None, 4, None]) == [1, 1, 1, 4, 4]


def test_forward_fill_leading_none_uses_initial():
    assert forward_fill([None, 2, None]) == [None, 2, 2]
    assert forward_fill([None, None, 5], initial=0) == [0, 0, 5]


def test_forward_fill_keeps_falsy_values():
    assert forward_fill([0, None, "", None]) == [0, 0, "", ""]


def test_forward_fill_empty():
    assert forward_fill([]) == []


def test_parse_bool_true_words():
    for word in ("1", "true", "yes", "y", "on"):
        assert parse_bool(word) is True


def test_parse_bool_false_words():
    for word in ("0", "false", "no", "n", "off"):
        assert parse_bool(word) is False


def test_parse_bool_case_and_whitespace():
    assert parse_bool("  YES ") is True
    assert parse_bool("False\n") is False


def test_parse_bool_rejects_other_text():
    for word in ("maybe", "", "2", "yess"):
        with pytest.raises(ValueError):
            parse_bool(word)
