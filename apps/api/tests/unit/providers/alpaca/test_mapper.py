from datetime import UTC, datetime

import pytest

from trading_platform.data_sources.contracts import AdjustmentMode
from trading_platform.data_sources.providers.alpaca.mapper import (
    map_bar,
    map_quote,
    timeframe_to_timedelta,
)
from trading_platform.data_sources.providers.alpaca.models import AlpacaRawBar, AlpacaRawQuote


def _raw_bar(**overrides: object) -> AlpacaRawBar:
    base = dict(t=datetime(2026, 9, 10, 13, 30, tzinfo=UTC), o=100, h=101, l=99, c=100.5, v=1000)
    base.update(overrides)
    return AlpacaRawBar(**base)


def _raw_quote(**overrides: object) -> AlpacaRawQuote:
    base = dict(t=datetime(2026, 9, 10, 13, 31, tzinfo=UTC), ap=100.5, bp=100.4, bs=2)
    base["as"] = overrides.pop("as", 3)
    base.update(overrides)
    return AlpacaRawQuote(**base)


@pytest.mark.parametrize(
    "timeframe,expected_seconds",
    [("1Min", 60), ("5Min", 300), ("1Hour", 3600), ("1Day", 86400)],
)
def test_timeframe_to_timedelta(timeframe: str, expected_seconds: int) -> None:
    assert timeframe_to_timedelta(timeframe).total_seconds() == expected_seconds


def test_timeframe_to_timedelta_rejects_unknown_unit() -> None:
    with pytest.raises(ValueError, match="unsupported"):
        timeframe_to_timedelta("1Fortnight")


def test_map_bar_produces_a_valid_canonical_bar_with_correct_bar_end() -> None:
    raw = _raw_bar(n=50, vw=100.2)
    bar = map_bar(
        instrument_id="US:NASDAQ:AAPL",
        timeframe="1Min",
        raw=raw,
        adjustment=AdjustmentMode.RAW,
        feed="iex",
        received_at=datetime(2026, 9, 10, 13, 31, tzinfo=UTC),
    )
    assert bar.bar_start == datetime(2026, 9, 10, 13, 30, tzinfo=UTC)
    assert bar.bar_end == datetime(2026, 9, 10, 13, 31, tzinfo=UTC)
    assert bar.source == "alpaca_iex"


def test_map_bar_rejects_non_iex_feed() -> None:
    with pytest.raises(ValueError, match="IEX"):
        map_bar(
            instrument_id="US:NASDAQ:AAPL",
            timeframe="1Min",
            raw=_raw_bar(),
            adjustment=AdjustmentMode.RAW,
            feed="sip",
            received_at=datetime(2026, 9, 10, 13, 31, tzinfo=UTC),
        )


def test_map_quote_preserves_provider_and_receipt_timestamps() -> None:
    raw = _raw_quote()
    received_at = datetime(2026, 9, 10, 13, 31, 1, tzinfo=UTC)
    quote = map_quote(instrument_id="US:NASDAQ:AAPL", raw=raw, received_at=received_at)
    assert quote.timestamp == raw.t
    assert quote.received_at == received_at
    assert quote.crossed_market is False


def test_map_quote_flags_crossed_market_when_bid_exceeds_ask() -> None:
    raw = _raw_quote(ap=100.0, bp=101.0)
    quote = map_quote(
        instrument_id="US:NASDAQ:AAPL",
        raw=raw,
        received_at=datetime(2026, 9, 10, 13, 31, 1, tzinfo=UTC),
    )
    assert quote.crossed_market is True
