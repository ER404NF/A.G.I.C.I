from datetime import UTC

from trading_platform.data_sources.retry import (
    is_retryable_method,
    is_retryable_status,
    next_retry_delay,
    parse_retry_after,
)


def test_next_retry_delay_follows_m039_schedule_with_zero_jitter() -> None:
    no_jitter = lambda: 0.0  # noqa: E731
    assert next_retry_delay(0, jitter=no_jitter) == 0.0
    assert next_retry_delay(1, jitter=no_jitter) == 1.0
    assert next_retry_delay(2, jitter=no_jitter) == 2.0
    assert next_retry_delay(3, jitter=no_jitter) == 4.0
    assert next_retry_delay(4, jitter=no_jitter) == 8.0
    assert next_retry_delay(10, jitter=no_jitter) == 8.0  # holds beyond the schedule


def test_only_safe_read_methods_are_retryable() -> None:
    assert is_retryable_method("GET") is True
    assert is_retryable_method("get") is True
    assert is_retryable_method("HEAD") is True
    assert is_retryable_method("POST") is False
    assert is_retryable_method("PUT") is False
    assert is_retryable_method("DELETE") is False


def test_transient_statuses_are_retryable() -> None:
    assert is_retryable_status(429) is True
    assert is_retryable_status(503) is True
    assert is_retryable_status(500) is True


def test_auth_errors_are_never_retryable_even_though_they_are_client_errors() -> None:
    assert is_retryable_status(401) is False
    assert is_retryable_status(403) is False


def test_other_client_errors_are_not_retryable() -> None:
    assert is_retryable_status(400) is False
    assert is_retryable_status(404) is False
    assert is_retryable_status(422) is False


def test_parse_retry_after_handles_delta_seconds() -> None:
    assert parse_retry_after({"Retry-After": "30"}) == 30.0


def test_parse_retry_after_handles_http_date() -> None:
    from datetime import datetime, timedelta

    future = datetime.now(UTC) + timedelta(seconds=45)
    http_date = future.strftime("%a, %d %b %Y %H:%M:%S GMT")
    delay = parse_retry_after({"Retry-After": http_date})
    assert delay is not None
    assert 40 <= delay <= 50


def test_parse_retry_after_returns_none_when_absent_or_unparseable() -> None:
    assert parse_retry_after({}) is None
    assert parse_retry_after({"Retry-After": "not a valid value"}) is None
