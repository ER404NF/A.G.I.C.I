"""Map yfinance-shaped rows to the canonical OHLCVBar contract.

`auto_adjust` mirrors yfinance's own `download(..., auto_adjust=...)`
parameter (M0.27's example passes `auto_adjust=False`) and decides the
canonical `adjustment` label — this adapter must never claim a stronger
adjustment guarantee than yfinance itself documents.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from trading_platform.data_sources.contracts import AdjustmentMode, OHLCVBar
from trading_platform.data_sources.providers.yfinance_research import SOURCE
from trading_platform.data_sources.providers.yfinance_research.models import YfinanceRow


def map_row(
    row: YfinanceRow,
    *,
    instrument_id: str,
    auto_adjust: bool,
    received_at: datetime,
) -> OHLCVBar:
    bar_start = datetime(row.row_date.year, row.row_date.month, row.row_date.day, tzinfo=UTC)
    adjustment = AdjustmentMode.PROVIDER_ADJUSTED_UNKNOWN if auto_adjust else AdjustmentMode.RAW
    return OHLCVBar(
        instrument_id=instrument_id,
        timeframe="1Day",
        bar_start=bar_start,
        bar_end=bar_start + timedelta(days=1),
        open=row.open,
        high=row.high,
        low=row.low,
        close=row.close,
        volume=row.volume,
        adjustment=adjustment,
        source=SOURCE,
        received_at=received_at,
    )
