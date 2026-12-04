from validators import is_valid_email, luhn_valid, password_problems


def test_luhn_known_valid_numbers():
    assert luhn_valid("4539578763621486") is True
    assert luhn_valid("79927398713") is True
    assert luhn_valid("18") is True


def test_luhn_ignores_spaces_and_dashes():
    assert luhn_valid("4539 5787 6362 1486") is True
    assert luhn_valid("4539-5787-6362-1486") is True


def test_luhn_detects_wrong_check_digit():
    assert luhn_valid("4539578763621487") is False
    assert luhn_valid("79927398710") is False
    assert luhn_valid("19") is False


def test_luhn_doubling_over_nine():
    # 59: the 5 doubles to 10 -> 1, total 1 + 9 = 10
    assert luhn_valid("59") is True
    assert luhn_valid("91") is True


def test_luhn_rejects_bad_input():
    assert luhn_valid("") is False
    assert luhn_valid("0") is False
    assert luhn_valid("4539a78763621486") is False


def test_email_valid():
    assert is_valid_email("ada@example.com") is True
    assert is_valid_email("first.last+tag@mail.example.co") is True
    assert is_valid_email("x@a-b.io") is True


def test_email_at_sign_count():
    assert is_valid_email("ada.example.com") is False
    assert is_valid_email("a@b@example.com") is False


def test_email_local_part():
    assert is_valid_email("@example.com") is False
    assert is_valid_email("ada lovelace@example.com") is False
    assert is_valid_email("a" * 64 + "@example.com") is True
    assert is_valid_email("a" * 65 + "@example.com") is False


def test_email_domain_labels():
    assert is_valid_email("ada@localhost") is False
    assert is_valid_email("ada@example..com") is False
    assert is_valid_email("ada@-example.com") is False
    assert is_valid_email("ada@example-.com") is False
    assert is_valid_email("ada@exa_mple.com") is False
    assert is_valid_email("ada@" + "b" * 63 + ".com") is True
    assert is_valid_email("ada@" + "b" * 64 + ".com") is False


def test_email_tld():
    assert is_valid_email("ada@example.c") is False
    assert is_valid_email("ada@example.c0m") is False
    assert is_valid_email("ada@example.io") is True


def test_password_good():
    assert password_problems("Sunny4Days") == []


def test_password_too_short():
    assert password_problems("Ab1") == ["too short"]
    assert password_problems("Abcdef12") == []
    assert password_problems("Abcdef1") == ["too short"]


def test_password_custom_min_length():
    assert password_problems("Ab1", min_length=3) == []
    assert password_problems("Abcdef12", min_length=9) == ["too short"]


def test_password_character_classes():
    assert password_problems("lowercase1") == ["no uppercase letter"]
    assert password_problems("UPPERCASE1") == ["no lowercase letter"]
    assert password_problems("NoDigitsHere") == ["no digit"]


def test_password_whitespace():
    assert password_problems("Has Space1") == ["contains whitespace"]


def test_password_all_problems_in_order():
    assert password_problems(" ") == ["too short", "no uppercase letter", "no lowercase letter", "no digit",
                                      "contains whitespace"]
