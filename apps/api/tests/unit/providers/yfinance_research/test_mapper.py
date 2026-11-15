from datetime import UTC, date, datetime

from trading_platform.data_sources.contracts import AdjustmentMode
from trading_platform.data_sources.providers.yfinance_research.mapper import map_row
from trading_platform.data_sources.providers.yfinance_research.models import YfinanceRow

UTC = UTC


def _row(**overrides: object) -> YfinanceRow:
    base = dict(
        row_date=date(2026, 9, 10), open=100.0, high=101.0, low=99.0, close=100.5, volume=1000.0
    )
    base.update(overrides)
    return YfinanceRow(**base)


def test_map_row_labels_source_as_yfinance_research() -> None:
    bar = map_row(
        _row(),
        instrument_id="TR:BIST:THYAO",
        auto_adjust=False,
        received_at=datetime(2026, 9, 10, tzinfo=UTC),
    )
    assert bar.source == "yfinance_research"
    assert bar.adjustment is AdjustmentMode.RAW


def test_map_row_uses_provider_adjusted_unknown_when_auto_adjust_true() -> None:
    bar = map_row(
        _row(),
        instrument_id="TR:BIST:THYAO",
        auto_adjust=True,
        received_at=datetime(2026, 9, 10, tzinfo=UTC),
    )
    assert bar.adjustment is AdjustmentMode.PROVIDER_ADJUSTED_UNKNOWN


def test_map_row_produces_a_one_day_bar() -> None:
    bar = map_row(
        _row(),
        instrument_id="TR:BIST:THYAO",
        auto_adjust=False,
        received_at=datetime(2026, 9, 10, tzinfo=UTC),
    )
    assert (bar.bar_end - bar.bar_start).days == 1
