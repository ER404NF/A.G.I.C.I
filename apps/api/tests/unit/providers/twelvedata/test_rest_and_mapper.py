"""The Twelve Data REST client and mapper (M0.17), against the vendor's documented structures.

Fixtures follow the docs read 2026-11-03 (time_series, api_usage, the error shape) with invented
values. No request is made to Twelve Data.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from trading_platform.data_sources.contracts import AdjustmentMode
from trading_platform.data_sources.http import ProviderHttp
from trading_platform.data_sources.metrics import DataMetrics
from trading_platform.data_sources.providers.twelvedata.client import (
    TwelveDataBars,
    TwelveDataMarketDataProvider,
)
from trading_platform.data_sources.providers.twelvedata.credit_budget import TwelveDataCreditBudget
from trading_platform.data_sources.providers.twelvedata.mapper import (
    UnsupportedInterval,
    map_bars,
    parse_utc,
)
from trading_platform.data_sources.providers.twelvedata.models import (
    parse_api_usage,
    parse_time_series,
)
from trading_platform.data_sources.providers.twelvedata.rest import (
    INTERVALS,
    MAX_OUTPUTSIZE,
    TwelveDataApiError,
    TwelveDataQuotaDegraded,
    TwelveDataRestClient,
)
from trading_platform.data_sources.raw_model import ProviderSchemaDrift

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "twelvedata"
KEY = "TD-KEY-DO-NOT-LEAK-0123456789"
NOW = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def make(handler, budget: TwelveDataCreditBudget | None = None):  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []
    slept: list[float] = []
    metrics = DataMetrics()

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    http = ProviderHttp(
        provider="twelve_data",
        transport=httpx.MockTransport(recording),
        metrics=metrics,
        sleep=slept.append,
        jitter=lambda: 0.0,
    )
    rest = TwelveDataRestClient(
        KEY, budget=budget or TwelveDataCreditBudget(clock=Clock()), http=http
    )
    return rest, seen, metrics, slept


def ok(name: str) -> httpx.Response:
    return httpx.Response(200, json=fixture(name))


# ---- the request -------------------------------------------------------------------------------


def test_the_key_travels_in_the_authorization_header_never_the_url() -> None:
    rest, seen, _, _ = make(lambda r: ok("time_series_aapl_1min.json"))
    rest.get_time_series("AAPL", "1min")
    (request,) = seen
    assert request.headers["Authorization"] == f"apikey {KEY}"
    assert KEY not in str(request.url) and "apikey" not in request.url.params


def test_a_time_series_request_asks_for_raw_utc_ascending_bars() -> None:
    rest, seen, _, _ = make(lambda r: ok("time_series_aapl_1min.json"))
    rest.get_time_series("AAPL", "1min", outputsize=100, start_date="2026-11-02")
    params = seen[0].url.params
    assert seen[0].url.path == "/time_series"
    assert (params["symbol"], params["interval"], params["outputsize"]) == ("AAPL", "1min", "100")
    assert (params["adjust"], params["timezone"], params["order"]) == ("none", "UTC", "asc")
    assert params["start_date"] == "2026-11-02" and "end_date" not in params


def test_the_end_date_is_sent_when_given() -> None:
    rest, seen, _, _ = make(lambda r: ok("time_series_aapl_1min.json"))
    rest.get_time_series("AAPL", "1min", end_date="2026-11-03T10:00:00")
    assert seen[0].url.params["end_date"] == "2026-11-03T10:00:00"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"symbol": ""},
        {"symbol": "AAPL&apikey=x"},
        {"symbol": "A B"},
        {"interval": "2min"},
        {"interval": ""},
        {"outputsize": 0},
        {"outputsize": MAX_OUTPUTSIZE + 1},
    ],
)
def test_a_malformed_request_is_refused_before_it_costs_a_credit(kwargs: dict[str, Any]) -> None:
    budget = TwelveDataCreditBudget(clock=Clock())
    rest, seen, _, _ = make(lambda r: ok("time_series_aapl_1min.json"), budget)
    args: dict[str, Any] = {"symbol": "AAPL", "interval": "1min"}
    args.update(kwargs)
    with pytest.raises(ValueError):
        rest.get_time_series(args.pop("symbol"), args.pop("interval"), **args)
    assert seen == [] and budget.remaining_daily_credits == 800


def test_a_blank_key_is_refused_at_construction() -> None:
    for blank in ("", "  "):
        with pytest.raises(ValueError, match="api_key"):
            TwelveDataRestClient(blank)


def test_the_documented_intervals_are_the_accepted_ones() -> None:
    assert INTERVALS == {
        "1min",
        "5min",
        "15min",
        "30min",
        "45min",
        "1h",
        "2h",
        "4h",
        "8h",
        "1day",
        "1week",
        "1month",
    }


# ---- credits (M0.17) ---------------------------------------------------------------------------


def test_each_request_spends_one_credit_before_it_is_sent() -> None:
    budget = TwelveDataCreditBudget(clock=Clock())
    rest, seen, _, _ = make(lambda r: ok("time_series_aapl_1min.json"), budget)
    rest.get_time_series("AAPL", "1min")
    assert budget.remaining_daily_credits == 799 and len(seen) == 1


def test_a_noncritical_request_is_not_sent_once_the_daily_reserve_is_reached() -> None:
    budget = TwelveDataCreditBudget(
        credits_per_minute=100, credits_per_day=10, reserve_daily_credits=5, clock=Clock()
    )
    rest, seen, _, _ = make(lambda r: ok("time_series_aapl_1min.json"), budget)
    for _ in range(6):  # 10 -> 4 left, below the reserve of 5
        rest.get_time_series("AAPL", "1min", critical=True)
    assert budget.status == "DEGRADED_QUOTA"
    with pytest.raises(TwelveDataQuotaDegraded) as raised:
        rest.get_time_series("AAPL", "1min")
    assert raised.value.status == "DEGRADED_QUOTA" and raised.value.remaining_daily == 4
    assert len(seen) == 6  # the refused one was never sent
    rest.get_time_series("AAPL", "1min", critical=True)  # a critical one still goes
    assert len(seen) == 7


def test_the_per_minute_limit_refuses_instead_of_sleeping_or_sending() -> None:
    budget = TwelveDataCreditBudget(credits_per_minute=2, clock=Clock())
    rest, seen, _, slept = make(lambda r: ok("time_series_aapl_1min.json"), budget)
    rest.get_time_series("AAPL", "1min")
    rest.get_time_series("AAPL", "1min")
    with pytest.raises(TwelveDataQuotaDegraded):
        rest.get_time_series("AAPL", "1min")
    assert len(seen) == 2 and slept == []


def test_a_failed_request_is_not_retried_because_a_retry_would_spend_again() -> None:
    budget = TwelveDataCreditBudget(clock=Clock())
    rest, seen, _, slept = make(lambda r: httpx.Response(503), budget)
    with pytest.raises(TwelveDataApiError):
        rest.get_time_series("AAPL", "1min")
    assert len(seen) == 1 and slept == [] and budget.remaining_daily_credits == 799


# ---- errors ------------------------------------------------------------------------------------


def test_the_documented_error_body_raises_with_the_vendors_message() -> None:
    rest, _, _, _ = make(lambda r: httpx.Response(200, json=fixture("error_bad_interval.json")))
    with pytest.raises(TwelveDataApiError) as raised:
        rest.get_time_series("AAPL", "1min")
    assert raised.value.code == 400 and "0.99min" in raised.value.message
    assert KEY not in str(raised.value)


def test_a_429_carries_retry_after_and_is_reported_not_retried() -> None:
    rest, seen, _, slept = make(
        lambda r: httpx.Response(
            429, headers={"retry-after": "42"}, json=fixture("error_rate_limited.json")
        )
    )
    with pytest.raises(TwelveDataApiError) as raised:
        rest.get_time_series("AAPL", "1min")
    assert raised.value.code == 429 and raised.value.retry_after_seconds == 42.0
    assert len(seen) == 1 and slept == []


def test_an_http_error_without_a_body_names_the_status_only() -> None:
    rest, _, _, _ = make(lambda r: httpx.Response(404, text="<html>nope</html>"))
    with pytest.raises(TwelveDataApiError) as raised:
        rest.get_time_series("AAPL", "1min")
    assert str(raised.value) == "twelve_data error 404: HTTP 404"
    assert KEY not in repr(raised.value)


@pytest.mark.parametrize("body", ["not json", "[1]"])
def test_a_body_that_is_not_a_json_object_is_a_parse_error(body: str) -> None:
    rest, _, _, _ = make(lambda r: httpx.Response(200, text=body))
    with pytest.raises(TwelveDataApiError) as raised:
        rest.get_time_series("AAPL", "1min")
    assert raised.value.code == "PARSE"


def test_a_series_with_an_unknown_field_is_schema_drift_naming_it() -> None:
    body = fixture("time_series_aapl_1min.json")
    body["values"][0]["surprise"] = "SECRET-VALUE"
    rest, _, _, _ = make(lambda r: httpx.Response(200, json=body))
    with pytest.raises(ProviderSchemaDrift) as raised:
        rest.get_time_series("AAPL", "1min")
    assert "surprise" in str(raised.value) and "SECRET-VALUE" not in str(raised.value)


def test_a_price_sent_as_a_number_is_drift_not_converted() -> None:
    body = fixture("time_series_aapl_1min.json")
    body["values"][0]["open"] = 271.1
    with pytest.raises(ProviderSchemaDrift):
        parse_time_series(body)


def test_a_series_without_meta_or_values_is_drift() -> None:
    for key in ("meta", "values"):
        body = fixture("time_series_aapl_1min.json")
        del body[key]
        with pytest.raises(ProviderSchemaDrift):
            parse_time_series(body)


# ---- usage and health --------------------------------------------------------------------------


def test_api_usage_is_parsed_and_costs_a_credit() -> None:
    budget = TwelveDataCreditBudget(clock=Clock())
    rest, seen, _, _ = make(lambda r: ok("api_usage.json"), budget)
    usage = rest.get_api_usage()
    assert (usage.current_usage, usage.plan_limit, usage.daily_usage) == (2, 8, 120)
    assert usage.plan_daily_limit == 800 and usage.plan_category == "basic"
    assert seen[0].url.path == "/api_usage" and budget.remaining_daily_credits == 799


def test_usage_without_the_daily_fields_is_fine_for_a_plan_with_no_daily_limit() -> None:
    body = fixture("api_usage.json")
    del body["daily_usage"], body["plan_daily_limit"]
    assert parse_api_usage(body).plan_daily_limit is None


def test_usage_with_an_unknown_field_is_drift() -> None:
    body = fixture("api_usage.json")
    body["extra"] = 1
    with pytest.raises(ProviderSchemaDrift):
        parse_api_usage(body)


def test_health_is_one_usage_call_and_up_when_it_answers() -> None:
    rest, seen, _, _ = make(lambda r: ok("api_usage.json"))
    assert rest.health().status == "UP" and len(seen) == 1


def test_health_is_down_with_the_budget_status_when_the_spend_is_refused() -> None:
    budget = TwelveDataCreditBudget(
        credits_per_minute=100, credits_per_day=10, reserve_daily_credits=5, clock=Clock()
    )
    rest, seen, _, _ = make(
        lambda r: ok(
            "api_usage.json" if r.url.path == "/api_usage" else "time_series_aapl_1min.json"
        ),
        budget,
    )
    for _ in range(6):
        rest.get_time_series("AAPL", "1min", critical=True)
    before = len(seen)
    result = rest.health()  # on demand, non-critical: refused while degraded
    assert result.status == "DOWN" and "DEGRADED_QUOTA" in (result.error or "")
    assert len(seen) == before


def test_health_never_carries_the_key() -> None:
    rest, _, _, _ = make(
        lambda r: httpx.Response(401, json={"code": 401, "status": "error", "message": "bad key"})
    )
    result = rest.health()
    assert result.status == "DOWN" and KEY not in (result.error or "")


def test_the_key_never_reaches_the_metrics() -> None:
    rest, _, metrics, _ = make(lambda r: ok("time_series_aapl_1min.json"))
    rest.get_time_series("AAPL", "1min")
    text = metrics.render_prometheus() + repr(metrics.snapshot())
    assert KEY not in text and "twelvedata.com" not in text
    assert metrics.get("data_provider_requests_total", provider="twelve_data", status="200") == 1


# ---- mapping -----------------------------------------------------------------------------------


def test_intraday_bars_become_raw_utc_canonical_bars() -> None:
    series = parse_time_series(fixture("time_series_aapl_1min.json"))
    bars, volume_available = map_bars(series, instrument_id="US:NASDAQ:AAPL", received_at=NOW)
    assert volume_available is True and len(bars) == 2
    first = bars[0]
    assert first.bar_start == datetime(2026, 11, 2, 14, 30, tzinfo=UTC)
    assert first.bar_end == datetime(2026, 11, 2, 14, 31, tzinfo=UTC)
    assert (first.open, first.high, first.low, first.close, first.volume) == (
        271.10,
        271.50,
        270.90,
        271.30,
        152312.0,
    )
    assert first.timeframe == "1Min" and first.adjustment is AdjustmentMode.RAW
    assert first.source == "twelve_data" and first.received_at == NOW
    assert first.instrument_id == "US:NASDAQ:AAPL"


def test_forex_without_volume_is_mapped_and_said_to_have_none() -> None:
    series = parse_time_series(fixture("time_series_eurusd_1min.json"))
    bars, volume_available = map_bars(series, instrument_id="FX:EURUSD", received_at=NOW)
    assert volume_available is False
    assert [b.volume for b in bars] == [0.0, 0.0] and bars[1].close == 1.1214


@pytest.mark.parametrize("interval", ["1day", "1week", "1month"])
def test_a_daily_or_longer_interval_is_refused_because_it_has_no_instant(interval: str) -> None:
    body = fixture("time_series_aapl_1day.json")
    body["meta"]["interval"] = interval
    series = parse_time_series(body)
    with pytest.raises(UnsupportedInterval, match="exchange-local dates"):
        map_bars(series, instrument_id="X", received_at=NOW)


@pytest.mark.parametrize(
    ("interval", "timeframe", "minutes"),
    [
        ("1min", "1Min", 1),
        ("5min", "5Min", 5),
        ("15min", "15Min", 15),
        ("30min", "30Min", 30),
        ("45min", "45Min", 45),
        ("1h", "1Hour", 60),
        ("2h", "2Hour", 120),
        ("4h", "4Hour", 240),
        ("8h", "8Hour", 480),
    ],
)
def test_each_intraday_interval_has_its_width(interval: str, timeframe: str, minutes: int) -> None:
    body = fixture("time_series_aapl_1min.json")
    body["meta"]["interval"] = interval
    bars, _ = map_bars(parse_time_series(body), instrument_id="X", received_at=NOW)
    assert bars[0].timeframe == timeframe
    assert (bars[0].bar_end - bars[0].bar_start).total_seconds() == minutes * 60


def test_a_bar_that_breaks_the_ohlc_rules_is_refused_by_the_canonical_contract() -> None:
    body = fixture("time_series_aapl_1min.json")
    body["values"][0]["high"] = "1.00"  # below the low
    with pytest.raises(ValueError):
        map_bars(parse_time_series(body), instrument_id="X", received_at=NOW)


def test_the_time_is_read_as_utc_and_a_bad_form_raises() -> None:
    assert parse_utc("2026-11-02 14:30:00") == datetime(2026, 11, 2, 14, 30, tzinfo=UTC)
    for bad in ("2026-11-02", "2026-11-02T14:30:00", "02/11/2026 14:30"):
        with pytest.raises(ValueError):
            parse_utc(bad)


# ---- the facade --------------------------------------------------------------------------------


def test_the_provider_returns_bars_with_the_volume_flag_and_reports_its_status() -> None:
    rest, _, _, _ = make(lambda r: ok("time_series_eurusd_1min.json"))
    provider = TwelveDataMarketDataProvider(KEY, rest_client=rest)
    with provider:
        result = provider.get_bars("FX:EURUSD", "EUR/USD", "1min", outputsize=2)
        assert provider.status == "UP"
    assert isinstance(result, TwelveDataBars) and len(result.bars) == 2
    assert result.volume_available is False
    assert all(b.received_at.tzinfo is not None for b in result.bars)


def test_the_provider_exposes_usage() -> None:
    rest, _, _, _ = make(lambda r: ok("api_usage.json"))
    provider = TwelveDataMarketDataProvider(KEY, rest_client=rest)
    assert provider.usage().plan_limit == 8 and provider.health().status == "UP"


def test_a_400_without_an_error_body_is_still_an_error() -> None:
    rest, _, _, _ = make(lambda r: httpx.Response(400, json={"values": []}))
    with pytest.raises(TwelveDataApiError) as raised:
        rest.get_time_series("AAPL", "1min")
    assert raised.value.code == 400 and raised.value.message == "HTTP 400"
