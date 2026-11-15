"""M0.47: the ten metrics, their labels, and the text a scraper reads."""

from __future__ import annotations

import pytest

from trading_platform.data_sources.metrics import (
    ERROR_TYPES,
    METRICS,
    SPECS,
    DataMetrics,
    MetricKind,
    UnknownMetric,
    error_type_for_status,
)

SPEC_NAMES = [
    "data_provider_requests_total",
    "data_provider_latency_ms",
    "data_provider_rate_limit_remaining",
    "data_provider_errors_total",
    "data_provider_last_success_timestamp",
    "data_provider_freshness_seconds",
    "data_provider_fallback_total",
    "data_ingest_records_total",
    "data_validation_failures_total",
    "data_duplicate_records_total",
]


def test_the_ten_metrics_of_the_spec_are_exactly_the_ones_offered() -> None:
    assert [m.name for m in METRICS] == SPEC_NAMES
    assert set(SPECS) == set(SPEC_NAMES)


def test_each_metric_has_the_labels_the_spec_lists() -> None:
    assert SPECS["data_provider_requests_total"].labels == ("provider", "status")
    assert SPECS["data_provider_latency_ms"].labels == ("provider",)
    assert SPECS["data_provider_rate_limit_remaining"].labels == ("provider",)
    assert SPECS["data_provider_errors_total"].labels == ("provider", "error_type")
    assert SPECS["data_provider_last_success_timestamp"].labels == ("provider",)
    assert SPECS["data_provider_freshness_seconds"].labels == ("provider", "data_type")
    assert SPECS["data_provider_fallback_total"].labels == ("from", "to")
    assert SPECS["data_ingest_records_total"].labels == ("provider", "data_type")
    assert SPECS["data_validation_failures_total"].labels == ("provider", "rule")
    assert SPECS["data_duplicate_records_total"].labels == ("provider", "data_type")


def test_counters_count_and_gauges_hold_the_last_value() -> None:
    m = DataMetrics()
    m.inc("data_provider_requests_total", provider="fred", status="200")
    m.inc("data_provider_requests_total", 2, provider="fred", status="200")
    m.set("data_provider_latency_ms", 12.5, provider="fred")
    m.set("data_provider_latency_ms", 7.0, provider="fred")
    assert m.get("data_provider_requests_total", provider="fred", status="200") == 3
    assert m.get("data_provider_latency_ms", provider="fred") == 7.0
    assert m.get("data_provider_requests_total", provider="fred", status="500") is None


def test_a_series_is_kept_per_label_set() -> None:
    m = DataMetrics()
    m.inc("data_provider_requests_total", provider="fred", status="200")
    m.inc("data_provider_requests_total", provider="ecb", status="200")
    assert m.get("data_provider_requests_total", provider="ecb", status="200") == 1
    assert m.get("data_provider_requests_total", provider="fred", status="200") == 1


@pytest.mark.parametrize(
    ("call", "kwargs"),
    [
        ("inc", {"name": "not_a_metric", "provider": "x"}),
        ("inc", {"name": "data_provider_requests_total", "provider": "x"}),  # missing label
        (
            "inc",
            {
                "name": "data_provider_requests_total",
                "provider": "x",
                "status": "200",
                "url": "https://x",  # a label that is not on the list
            },
        ),
        ("inc", {"name": "data_provider_latency_ms", "provider": "x"}),  # a gauge, not a counter
        (
            "set",
            {"name": "data_provider_requests_total", "value": 1, "provider": "x", "status": "1"},
        ),
    ],
)
def test_nothing_outside_the_list_can_be_recorded(call: str, kwargs: dict[str, object]) -> None:
    m = DataMetrics()
    with pytest.raises(UnknownMetric):
        if call == "inc":
            m.inc(**kwargs)  # type: ignore[arg-type]
        else:
            m.set(**kwargs)  # type: ignore[arg-type]


def test_a_counter_cannot_go_down() -> None:
    with pytest.raises(ValueError, match="only goes up"):
        DataMetrics().inc("data_provider_requests_total", -1, provider="x", status="200")


def test_the_events_the_provider_layer_records() -> None:
    now = [1000.0]
    m = DataMetrics(wall_clock=lambda: now[0])
    m.request("fred", 200, 15.0)
    m.success("fred")
    m.error("fred", "timeout")
    m.rate_limit_remaining("fred", 7)
    m.freshness("fred", "macro", 3600)
    m.fallback("twelvedata", "alpaca")
    m.ingested("fred", "macro", 5)
    m.validation_failure("fred", "negative_price", 2)
    m.duplicate("fred", "macro", 3)
    assert m.get("data_provider_requests_total", provider="fred", status="200") == 1
    assert m.get("data_provider_latency_ms", provider="fred") == 15.0
    assert m.get("data_provider_last_success_timestamp", provider="fred") == 1000.0
    assert m.get("data_provider_errors_total", provider="fred", error_type="timeout") == 1
    assert m.get("data_provider_rate_limit_remaining", provider="fred") == 7
    assert m.get("data_provider_freshness_seconds", provider="fred", data_type="macro") == 3600
    assert m.get("data_provider_fallback_total", **{"from": "twelvedata", "to": "alpaca"}) == 1
    assert m.get("data_ingest_records_total", provider="fred", data_type="macro") == 5
    assert m.get("data_validation_failures_total", provider="fred", rule="negative_price") == 2
    assert m.get("data_duplicate_records_total", provider="fred", data_type="macro") == 3


def test_an_error_type_outside_the_closed_list_is_refused() -> None:
    with pytest.raises(UnknownMetric):
        DataMetrics().error("fred", "https://example.com/?api_key=secret")
    assert "timeout" in ERROR_TYPES


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (429, "rate_limited"),
        (401, "auth"),
        (403, "auth"),
        (404, "client_error"),
        (499, "client_error"),
        (400, "client_error"),
        (500, "server_error"),
        (503, "server_error"),
    ],
)
def test_a_status_is_filed_under_one_error_type(status: int, expected: str) -> None:
    assert error_type_for_status(status) == expected


def test_the_text_form_lists_every_metric_with_help_and_type() -> None:
    text = DataMetrics().render_prometheus()
    for spec in METRICS:
        assert f"# HELP {spec.name} " in text
        assert f"# TYPE {spec.name} {spec.kind.value}" in text
    assert text.endswith("\n")


def test_the_text_form_renders_series_with_escaped_labels() -> None:
    m = DataMetrics()
    m.inc("data_provider_requests_total", 3, provider="fred", status="200")
    m.set("data_provider_latency_ms", 12.5, provider='we"ird\nname')
    text = m.render_prometheus()
    lines = text.splitlines()
    assert 'data_provider_requests_total{provider="fred",status="200"} 3' in lines
    assert 'data_provider_latency_ms{provider="we\\"ird\\nname"} 12.5' in lines


def test_the_snapshot_lists_series_by_metric() -> None:
    m = DataMetrics()
    m.inc("data_provider_requests_total", provider="ecb", status="200")
    snapshot = m.snapshot()
    assert snapshot["data_provider_requests_total"] == [
        {"labels": {"provider": "ecb", "status": "200"}, "value": 1.0}
    ]


def test_reset_forgets_everything() -> None:
    m = DataMetrics()
    m.inc("data_provider_requests_total", provider="ecb", status="200")
    m.reset()
    assert m.snapshot() == {}


def test_the_kinds_are_the_two_prometheus_ones() -> None:
    assert {m.kind for m in METRICS} == {MetricKind.COUNTER, MetricKind.GAUGE}
