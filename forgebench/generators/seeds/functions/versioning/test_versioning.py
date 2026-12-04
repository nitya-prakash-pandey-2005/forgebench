import pytest

from versioning import bump, compare_versions, latest, parse_version


def test_parse_full():
    assert parse_version("1.4.2") == (1, 4, 2)
    assert parse_version("10.0.11") == (10, 0, 11)


def test_parse_prefix_and_whitespace():
    assert parse_version("v2.1.0") == (2, 1, 0)
    assert parse_version(" 3.2.1 ") == (3, 2, 1)


def test_parse_missing_parts_default_zero():
    assert parse_version("2") == (2, 0, 0)
    assert parse_version("2.5") == (2, 5, 0)


def test_parse_rejects_bad_input():
    for bad in ("1.2.3.4", "1..2", "1.x", "", "v", "-1.0.0", "1.2."):
        with pytest.raises(ValueError):
            parse_version(bad)


def test_compare_numeric_not_lexicographic():
    assert compare_versions("1.10.0", "1.9.0") == 1
    assert compare_versions("1.9.0", "1.10.0") == -1


def test_compare_equal_with_missing_parts():
    assert compare_versions("1.2", "1.2.0") == 0
    assert compare_versions("v1.2.0", "1.2.0") == 0


def test_compare_each_component():
    assert compare_versions("2.0.0", "1.9.9") == 1
    assert compare_versions("1.2.3", "1.2.4") == -1
    assert compare_versions("1.3.0", "1.2.9") == 1


def test_bump_patch():
    assert bump("1.2.3", "patch") == "1.2.4"


def test_bump_minor_resets_patch():
    assert bump("1.2.3", "minor") == "1.3.0"


def test_bump_major_resets_rest():
    assert bump("v1.2.3", "major") == "2.0.0"


def test_bump_short_version():
    assert bump("4", "patch") == "4.0.1"


def test_bump_rejects_unknown_part():
    with pytest.raises(ValueError):
        bump("1.0.0", "build")


def test_latest_picks_newest():
    assert latest(["1.2.0", "1.10.0", "1.9.9"]) == "1.10.0"


def test_latest_returns_string_as_given():
    assert latest(["0.9", "v1.0"]) == "v1.0"


def test_latest_ties_keep_first():
    assert latest(["1.0", "1.0.0", "v1.0.0"]) == "1.0"


def test_latest_single_and_empty():
    assert latest(["3.0.0"]) == "3.0.0"
    with pytest.raises(ValueError):
        latest([])
