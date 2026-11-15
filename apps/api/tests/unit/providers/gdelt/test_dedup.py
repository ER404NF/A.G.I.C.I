from datetime import UTC, datetime

from trading_platform.data_sources.providers.gdelt.dedup import (
    dedup_key,
    is_probable_duplicate,
    normalize_url,
)


def test_normalize_url_strips_tracking_params_and_fragment() -> None:
    a = normalize_url("https://Example.com/Article/?utm_source=x&id=5#section")
    b = normalize_url("https://example.com/Article?id=5")
    assert a == b


def test_normalize_url_strips_trailing_slash() -> None:
    assert normalize_url("https://example.com/a/") == normalize_url("https://example.com/a")


def test_dedup_key_is_stable_for_equivalent_urls() -> None:
    key_a = dedup_key("https://example.com/a/?utm_source=twitter")
    key_b = dedup_key("https://example.com/a")
    assert key_a == key_b


def test_dedup_key_differs_for_different_urls() -> None:
    assert dedup_key("https://example.com/a") != dedup_key("https://example.com/b")


def test_is_probable_duplicate_true_for_similar_headline_and_close_time() -> None:
    assert is_probable_duplicate(
        headline_a="Fed raises interest rates by 25bps",
        published_at_a=datetime(2026, 9, 10, 14, 0, tzinfo=UTC),
        headline_b="Fed raises interest rates by 25 bps",
        published_at_b=datetime(2026, 9, 10, 14, 10, tzinfo=UTC),
    )


def test_is_probable_duplicate_false_when_time_delta_too_large() -> None:
    assert not is_probable_duplicate(
        headline_a="Fed raises interest rates by 25bps",
        published_at_a=datetime(2026, 9, 10, 14, 0, tzinfo=UTC),
        headline_b="Fed raises interest rates by 25bps",
        published_at_b=datetime(2026, 9, 11, 14, 0, tzinfo=UTC),
        time_window_seconds=3600,
    )


def test_is_probable_duplicate_false_when_headlines_differ() -> None:
    assert not is_probable_duplicate(
        headline_a="Fed raises interest rates by 25bps",
        published_at_a=datetime(2026, 9, 10, 14, 0, tzinfo=UTC),
        headline_b="Apple reports quarterly earnings",
        published_at_b=datetime(2026, 9, 10, 14, 5, tzinfo=UTC),
    )
