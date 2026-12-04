import pytest

from ratelimit import allow_request, backoff_delay, refill_tokens, retry_after


def test_allows_until_limit():
    history = []
    assert allow_request(history, 0.0, 2, 10) is True
    assert allow_request(history, 1.0, 2, 10) is True
    assert allow_request(history, 2.0, 2, 10) is False
    assert history == [0.0, 1.0]


def test_window_slides():
    history = [0.0, 1.0]
    assert allow_request(history, 10.5, 2, 10) is True
    assert history == [1.0, 10.5]


def test_entry_exactly_window_old_expires():
    history = [0.0, 5.0]
    assert allow_request(history, 10.0, 2, 10) is True
    assert history == [5.0, 10.0]


def test_entry_just_inside_window_still_counts():
    history = [0.5, 5.0]
    assert allow_request(history, 10.0, 2, 10) is False
    assert history == [0.5, 5.0]


def test_limit_one():
    history = []
    assert allow_request(history, 3.0, 1, 1) is True
    assert allow_request(history, 3.5, 1, 1) is False
    assert allow_request(history, 4.0, 1, 1) is True


def test_backoff_grows_exponentially():
    assert backoff_delay(0) == 0.5
    assert backoff_delay(1) == 1.0
    assert backoff_delay(3) == 4.0


def test_backoff_custom_parameters():
    assert backoff_delay(2, base=1.0, factor=3.0) == 9.0


def test_backoff_is_capped():
    assert backoff_delay(10) == 30.0
    assert backoff_delay(3, cap=4.0) == 4.0
    assert backoff_delay(4, cap=4.0) == 4.0


def test_backoff_rejects_negative_attempt():
    with pytest.raises(ValueError):
        backoff_delay(-1)


def test_refill_adds_tokens():
    assert refill_tokens(2, 10, 1.5, 2) == 5.0
    assert refill_tokens(0, 10, 2, 0) == 0


def test_refill_capped():
    assert refill_tokens(8, 10, 1, 5) == 10
    assert refill_tokens(9, 10, 1, 1) == 10


def test_refill_clamps_over_capacity():
    assert refill_tokens(15, 10, 1, 0) == 10


def test_refill_rejects_negative_elapsed():
    with pytest.raises(ValueError):
        refill_tokens(1, 10, 1, -0.1)


def test_retry_after_zero_when_allowed():
    assert retry_after([], 5.0, 1, 10) == 0.0
    assert retry_after([1.0], 5.0, 2, 10) == 0.0


def test_retry_after_waits_for_oldest_blocking_request():
    assert retry_after([1.0, 4.0], 5.0, 2, 10) == 6.0
    assert retry_after([1.0, 4.0, 4.5], 5.0, 2, 10) == 9.0


def test_retry_after_ignores_expired_entries():
    assert retry_after([-20.0, 1.0, 4.0], 5.0, 2, 10) == 6.0
    assert retry_after([-5.0, 4.0], 5.0, 2, 10) == 0.0


def test_retry_after_does_not_modify_history():
    history = [-20.0, 1.0, 4.0]
    retry_after(history, 5.0, 2, 10)
    assert history == [-20.0, 1.0, 4.0]
