import pytest

from money_format import convert_cents, format_cents, parse_amount


def test_format_small_amount():
    assert format_cents(5) == "$0.05"
    assert format_cents(99) == "$0.99"


def test_format_whole_units():
    assert format_cents(100) == "$1.00"
    assert format_cents(123) == "$1.23"


def test_format_thousands_separator():
    assert format_cents(123456) == "$1,234.56"
    assert format_cents(100000) == "$1,000.00"


def test_format_no_separator_below_thousand():
    assert format_cents(99999) == "$999.99"


def test_format_millions():
    assert format_cents(123456789) == "$1,234,567.89"


def test_format_negative():
    assert format_cents(-123456) == "-$1,234.56"
    assert format_cents(-5) == "-$0.05"


def test_format_zero():
    assert format_cents(0) == "$0.00"


def test_format_custom_symbol():
    assert format_cents(250, symbol="EUR ") == "EUR 2.50"


def test_parse_plain():
    assert parse_amount("12.34") == 1234


def test_parse_symbol_and_commas():
    assert parse_amount("$1,234.5") == 123450
    assert parse_amount("  $7 ") == 700


def test_parse_negative():
    assert parse_amount("-0.99") == -99
    assert parse_amount("-$2") == -200
    assert parse_amount("-12.5") == -1250


def test_parse_one_decimal_and_leading_dot():
    assert parse_amount("3.5") == 350
    assert parse_amount(".25") == 25


def test_parse_rejects_three_decimals():
    with pytest.raises(ValueError):
        parse_amount("1.234")


def test_parse_rejects_garbage():
    with pytest.raises(ValueError):
        parse_amount("12a")
    with pytest.raises(ValueError):
        parse_amount("1.2.3")
    with pytest.raises(ValueError):
        parse_amount("")
    with pytest.raises(ValueError):
        parse_amount("$")


def test_parse_rejects_lone_dot():
    with pytest.raises(ValueError):
        parse_amount(".")


def test_convert_simple():
    assert convert_cents(250, 0.5) == 125
    assert convert_cents(1000, 1.1) == 1100


def test_convert_rounds_half_to_even():
    assert convert_cents(5, 0.5) == 2
    assert convert_cents(7, 0.5) == 4


def test_convert_rounds_to_nearest():
    assert convert_cents(1000, 0.3333) == 333
    assert convert_cents(1000, 0.6667) == 667


def test_convert_rejects_bad_rate():
    with pytest.raises(ValueError):
        convert_cents(100, 0)
    with pytest.raises(ValueError):
        convert_cents(100, -1.5)
