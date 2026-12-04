import pytest

from durations import billable_seconds, format_duration, parse_duration


def test_format_seconds_only():
    assert format_duration(0) == "0s"
    assert format_duration(45) == "45s"
    assert format_duration(59) == "59s"


def test_format_minutes():
    assert format_duration(60) == "1m 00s"
    assert format_duration(307) == "5m 07s"
    assert format_duration(3599) == "59m 59s"


def test_format_hours():
    assert format_duration(3600) == "1h 00m 00s"
    assert format_duration(7507) == "2h 05m 07s"
    assert format_duration(90061) == "25h 01m 01s"


def test_format_rejects_negative():
    with pytest.raises(ValueError):
        format_duration(-1)


def test_parse_single_units():
    assert parse_duration("45s") == 45
    assert parse_duration("2m") == 120
    assert parse_duration("3h") == 10800


def test_parse_combined():
    assert parse_duration("1h30m") == 5400
    assert parse_duration("1h2m3s") == 3723
    assert parse_duration("2h 5s") == 7205


def test_parse_whitespace_and_case():
    assert parse_duration(" 1H 30M ") == 5400


def test_parse_rejects_empty_and_garbage():
    for bad in ("", "   ", "abc", "10", "5x", "h", "1h30", "x1h", "1h-5m"):
        with pytest.raises(ValueError):
            parse_duration(bad)


def test_parse_rejects_repeated_or_out_of_order_units():
    for bad in ("1m1h", "5s5s", "1h2h", "3s2m"):
        with pytest.raises(ValueError):
            parse_duration(bad)


def test_billable_rounds_up():
    assert billable_seconds(1) == 900
    assert billable_seconds(900) == 900
    assert billable_seconds(901) == 1800


def test_billable_custom_increment():
    assert billable_seconds(61, increment=60) == 120
    assert billable_seconds(120, increment=60) == 120
    assert billable_seconds(7, increment=1) == 7


def test_billable_zero_stays_zero():
    assert billable_seconds(0) == 0
    assert billable_seconds(0, minimum=1800) == 0


def test_billable_minimum():
    assert billable_seconds(10, minimum=1800) == 1800
    assert billable_seconds(2000, minimum=1800) == 2700


def test_billable_rejects_bad_increment():
    with pytest.raises(ValueError):
        billable_seconds(10, increment=0)
