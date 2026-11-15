"""The yfinance shim (M0.27) with a fake downloader: no Yahoo, no network.

pandas comes with the optional ``research-fallback`` extra, so these tests skip where it is absent.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest

pd = pytest.importorskip("pandas")

from trading_platform.data_sources.contracts import AdjustmentMode  # noqa: E402
from trading_platform.data_sources.providers.yfinance_research import SOURCE  # noqa: E402
from trading_platform.data_sources.providers.yfinance_research.live import (  # noqa: E402
    HEALTH_PROBE_TICKER,
    YfinanceResearchProvider,
    YfinanceUnavailable,
    default_downloader,
    rows_from_frame,
)

NOW = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)


def frame(rows: list[dict[str, Any]], dates: list[str]) -> Any:
    index = pd.DatetimeIndex(dates, tz="Europe/Istanbul")
    return pd.DataFrame(rows, index=index)


GOOD = [
    {
        "Open": 250.0,
        "High": 254.5,
        "Low": 249.0,
        "Close": 252.5,
        "Volume": 8696283,
        "Dividends": 0.0,
        "Stock Splits": 0.0,
    },
    {
        "Open": 252.5,
        "High": 253.0,
        "Low": 241.0,
        "Close": 242.2,
        "Volume": 37366719,
        "Dividends": 1.5,
        "Stock Splits": 0.0,
    },
]
DAYS = ["2026-10-28", "2026-10-30"]


def provider(frame_or_error: Any, calls: list[tuple[str, dict[str, Any]]] | None = None):
    def download(ticker: str, **kwargs: Any) -> Any:
        if calls is not None:
            calls.append((ticker, kwargs))
        if isinstance(frame_or_error, Exception):
            raise frame_or_error
        return frame_or_error

    return YfinanceResearchProvider(enabled=True, downloader=download, now=lambda: NOW)


# ---- off unless asked for ----------------------------------------------------------------------


def test_the_provider_cannot_be_built_unless_enabled_on_purpose() -> None:
    with pytest.raises(YfinanceUnavailable, match="off unless enabled=True"):
        YfinanceResearchProvider()
    with pytest.raises(YfinanceUnavailable, match="off unless enabled=True"):
        YfinanceResearchProvider(enabled=False)


def test_a_missing_package_says_how_to_install_it(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    real = importlib.import_module

    def without_yfinance(name: str, *args: Any) -> Any:
        if name == "yfinance":
            raise ImportError("No module named yfinance")
        return real(name, *args)

    monkeypatch.setattr(importlib, "import_module", without_yfinance)
    with pytest.raises(YfinanceUnavailable, match="research-fallback"):
        default_downloader()


# ---- bars --------------------------------------------------------------------------------------


def test_daily_rows_become_raw_unofficial_canonical_bars() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    result = provider(frame(GOOD, DAYS), calls).get_daily_bars(
        "TR:BIST:THYAO", "THYAO.IS", start=date(2026, 10, 1), end=date(2026, 11, 3)
    )
    assert result.dropped_rows == 0 and len(result.bars) == 2
    first = result.bars[0]
    assert first.bar_start == datetime(2026, 10, 28, tzinfo=UTC)
    assert (first.open, first.high, first.low, first.close, first.volume) == (
        250.0,
        254.5,
        249.0,
        252.5,
        8696283.0,
    )
    assert first.timeframe == "1Day" and first.adjustment is AdjustmentMode.RAW
    assert first.source == SOURCE == "yfinance_research" and first.received_at == NOW
    ticker, kwargs = calls[0]
    assert ticker == "THYAO.IS"
    assert kwargs == {
        "start": "2026-10-01",
        "end": "2026-11-03",
        "interval": "1d",
        "auto_adjust": False,
        "actions": True,
    }


def test_auto_adjust_is_labelled_provider_adjusted_unknown_never_a_stronger_claim() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    result = provider(frame(GOOD, DAYS), calls).get_daily_bars(
        "X", "THYAO.IS", start=date(2026, 10, 1), end=date(2026, 11, 3), auto_adjust=True
    )
    assert {b.adjustment for b in result.bars} == {AdjustmentMode.PROVIDER_ADJUSTED_UNKNOWN}
    assert calls[0][1]["auto_adjust"] is True  # what was asked of yfinance is what is labelled


def test_a_row_with_a_missing_price_is_dropped_and_counted_not_filled() -> None:
    rows = [dict(GOOD[0]), dict(GOOD[1], Close=float("nan")), dict(GOOD[0], Volume=None)]
    result = provider(frame(rows, ["2026-10-28", "2026-10-30", "2026-11-02"])).get_daily_bars(
        "X", "THYAO.IS", start=date(2026, 10, 1), end=date(2026, 11, 3)
    )
    assert len(result.bars) == 1 and result.dropped_rows == 2


def test_the_optional_columns_may_be_absent() -> None:
    rows = [{k: v for k, v in GOOD[0].items() if k not in ("Dividends", "Stock Splits")}]
    parsed, dropped = rows_from_frame(frame(rows, ["2026-10-28"]))
    assert dropped == 0 and parsed[0].dividends == 0.0 and parsed[0].stock_splits == 0.0


def test_dividends_and_splits_are_read_when_present() -> None:
    rows = [dict(GOOD[0], **{"Stock Splits": 2.0}), GOOD[1]]
    parsed, _ = rows_from_frame(frame(rows, DAYS))
    assert [r.dividends for r in parsed] == [0.0, 1.5]
    assert [r.stock_splits for r in parsed] == [2.0, 0.0]


def test_an_empty_frame_is_no_bars_not_an_error() -> None:
    empty = pd.DataFrame(columns=list(GOOD[0]), index=pd.DatetimeIndex([], tz="UTC"))
    result = provider(empty).get_daily_bars(
        "X", "THYAO.IS", start=date(2026, 10, 1), end=date(2026, 11, 3)
    )
    assert result.bars == [] and result.dropped_rows == 0


# ---- a break is a named failure, never a guess -------------------------------------------------


def test_a_missing_required_column_names_it() -> None:
    broken = frame([{k: v for k, v in GOOD[0].items() if k != "Close"}], ["2026-10-28"])
    with pytest.raises(YfinanceUnavailable, match="no longer returns the column.*Close"):
        rows_from_frame(broken)


def test_something_that_is_not_a_table_is_a_break() -> None:
    with pytest.raises(YfinanceUnavailable, match="not a table"):
        rows_from_frame("<html>blocked</html>")


def test_a_price_that_is_not_a_number_is_a_break() -> None:
    bad = frame([dict(GOOD[0], Close="n/a")], ["2026-10-28"])
    with pytest.raises(YfinanceUnavailable, match="not a number"):
        rows_from_frame(bad)


def test_an_index_that_is_not_a_date_is_a_break() -> None:
    bad = pd.DataFrame([GOOD[0]], index=["not-a-date"])
    with pytest.raises(YfinanceUnavailable, match="not a date"):
        rows_from_frame(bad)


def test_any_error_from_the_library_is_reported_by_type_only() -> None:
    boom = RuntimeError("HTTPSConnectionPool(host='query1.finance.yahoo.com'): https://secret-url")
    with pytest.raises(YfinanceUnavailable) as raised:
        provider(boom).get_daily_bars(
            "X", "THYAO.IS", start=date(2026, 10, 1), end=date(2026, 11, 3)
        )
    assert str(raised.value) == "yfinance failed: RuntimeError"
    assert "yahoo" not in str(raised.value) and "secret-url" not in str(raised.value)


@pytest.mark.parametrize("ticker", ["", "A B", "A&B", "A?B", "A=B", "A/B", "A\\B", "A\nB"])
def test_a_ticker_must_be_a_plain_symbol(ticker: str) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    with pytest.raises(ValueError, match="plain Yahoo symbol"):
        provider(frame(GOOD, DAYS), calls).get_daily_bars(
            "X", ticker, start=date(2026, 10, 1), end=date(2026, 11, 3)
        )
    assert calls == []


def test_the_range_must_run_forward() -> None:
    with pytest.raises(ValueError, match="end must be after start"):
        provider(frame(GOOD, DAYS)).get_daily_bars(
            "X", "THYAO.IS", start=date(2026, 11, 3), end=date(2026, 11, 3)
        )


# ---- health ------------------------------------------------------------------------------------


def test_health_is_up_when_a_short_history_has_rows() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    result = provider(frame(GOOD, DAYS), calls).health()
    assert result.status == "UP" and result.error is None
    assert calls[0][0] == HEALTH_PROBE_TICKER and calls[0][1]["period"] == "5d"


def test_health_is_down_with_a_reason_when_yahoo_returns_nothing() -> None:
    empty = pd.DataFrame(columns=list(GOOD[0]), index=pd.DatetimeIndex([], tz="UTC"))
    result = provider(empty).health()
    assert result.status == "DOWN" and result.error == "yfinance returned no rows"


def test_health_is_down_when_the_columns_change_and_never_carries_a_url() -> None:
    renamed = frame([{"open": 1.0}], ["2026-10-28"])
    assert provider(renamed).health().status == "DOWN"
    boom = RuntimeError("https://query1.finance.yahoo.com/v8/finance/chart/THYAO.IS?crumb=SECRET")
    result = provider(boom).health()
    assert result.status == "DOWN" and result.error == "yfinance failed: RuntimeError"
