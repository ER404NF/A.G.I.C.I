"""M0.47 for the news collector: what a poll leaves in the provider metrics."""

from __future__ import annotations

import pytest

from trading_platform.data_sources.metrics import DataMetrics
from trading_platform.news.collector import FeedSpec, PollOutcome, PollResult, record_poll_metrics

SPEC = FeedSpec("fed_press", "https://feeds.example.org/secret-path.xml?token=SECRET-TOKEN")


def record(result: PollResult, latency_ms: float = 40.0) -> DataMetrics:
    metrics = DataMetrics(wall_clock=lambda: 7000.0)
    record_poll_metrics(metrics, SPEC, result, latency_ms)
    return metrics


def test_a_good_poll_counts_the_request_the_success_the_new_items_and_the_duplicates() -> None:
    m = record(
        PollResult(
            PollOutcome.OK,
            http_status=200,
            items_seen=10,
            items_new=3,
            items_revised=1,
            items_skipped=2,
        )
    )
    assert m.get("data_provider_requests_total", provider="fed_press", status="200") == 1
    assert m.get("data_provider_latency_ms", provider="fed_press") == 40.0
    assert m.get("data_provider_last_success_timestamp", provider="fed_press") == 7000.0
    assert m.get("data_ingest_records_total", provider="fed_press", data_type="news_item") == 4
    # 10 seen - 4 accepted - 2 refused = 4 already known
    assert m.get("data_duplicate_records_total", provider="fed_press", data_type="news_item") == 4
    assert m.get("data_validation_failures_total", provider="fed_press", rule="invalid_item") == 2


def test_a_poll_with_nothing_new_records_no_ingest_and_only_duplicates() -> None:
    m = record(PollResult(PollOutcome.OK, http_status=200, items_seen=5))
    assert m.get("data_ingest_records_total", provider="fed_press", data_type="news_item") is None
    assert m.get("data_duplicate_records_total", provider="fed_press", data_type="news_item") == 5
    assert (
        m.get("data_validation_failures_total", provider="fed_press", rule="invalid_item") is None
    )


def test_a_304_is_a_successful_request_with_no_records() -> None:
    m = record(PollResult(PollOutcome.NOT_MODIFIED, http_status=304))
    assert m.get("data_provider_requests_total", provider="fed_press", status="304") == 1
    assert m.get("data_provider_last_success_timestamp", provider="fed_press") == 7000.0
    assert m.get("data_ingest_records_total", provider="fed_press", data_type="news_item") is None


@pytest.mark.parametrize(
    ("status", "error_type"),
    [(429, "rate_limited"), (403, "auth"), (404, "client_error"), (503, "server_error")],
)
def test_a_failed_fetch_is_an_error_of_the_matching_type(status: int, error_type: str) -> None:
    m = record(PollResult(PollOutcome.FETCH_FAILED, http_status=status, error="x"))
    assert m.get("data_provider_requests_total", provider="fed_press", status=str(status)) == 1
    assert m.get("data_provider_errors_total", provider="fed_press", error_type=error_type) == 1
    assert m.get("data_provider_last_success_timestamp", provider="fed_press") is None


def test_a_fetch_that_never_got_an_answer_is_a_network_error() -> None:
    m = record(PollResult(PollOutcome.FETCH_FAILED, error="timed out"))
    assert (
        m.get("data_provider_requests_total", provider="fed_press", status="transport_error") == 1
    )
    assert m.get("data_provider_errors_total", provider="fed_press", error_type="network") == 1


def test_a_feed_that_cannot_be_read_is_an_invalid_response() -> None:
    m = record(PollResult(PollOutcome.PARSE_FAILED, http_status=200, error="bad xml"))
    assert (
        m.get("data_provider_errors_total", provider="fed_press", error_type="invalid_response")
        == 1
    )
    assert m.get("data_provider_last_success_timestamp", provider="fed_press") is None


def test_a_paused_feed_made_no_request_so_records_nothing() -> None:
    assert record(PollResult(PollOutcome.CIRCUIT_OPEN)).snapshot() == {}


def test_the_feed_url_and_its_token_never_reach_the_metrics() -> None:
    m = record(PollResult(PollOutcome.OK, http_status=200, items_seen=1, items_new=1))
    text = m.render_prometheus()
    assert "SECRET-TOKEN" not in text and "secret-path" not in text and "example.org" not in text


def test_the_age_of_the_newest_item_is_the_freshness_of_the_feed() -> None:
    m = record(
        PollResult(PollOutcome.OK, http_status=200, items_seen=1, since_new_item_seconds=90.5)
    )
    assert (
        m.get("data_provider_freshness_seconds", provider="fed_press", data_type="news_item")
        == 90.5
    )


def test_a_feed_that_has_never_produced_an_item_has_no_freshness() -> None:
    m = record(PollResult(PollOutcome.OK, http_status=200, items_seen=0))
    assert (
        m.get("data_provider_freshness_seconds", provider="fed_press", data_type="news_item")
        is None
    )


def test_a_poll_of_only_new_items_records_no_duplicates_series_at_all() -> None:
    m = record(PollResult(PollOutcome.OK, http_status=200, items_seen=3, items_new=3))
    assert (
        m.get("data_duplicate_records_total", provider="fed_press", data_type="news_item") is None
    )
    assert m.get("data_ingest_records_total", provider="fed_press", data_type="news_item") == 3
