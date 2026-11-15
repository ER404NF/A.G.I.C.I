"""Map raw Coinbase candles to the canonical OHLCVBar contract."""

from __future__ import annotations

from datetime import UTC, datetime

from trading_platform.data_sources.contracts import AdjustmentMode, OHLCVBar
from trading_platform.data_sources.providers.coinbase.models import (
    GRANULARITY_SECONDS,
    CoinbaseCandle,
    Granularity,
)


def map_candle(
    *,
    instrument_id: str,
    granularity: Granularity,
    raw: CoinbaseCandle,
    received_at: datetime,
) -> OHLCVBar:
    bar_start = datetime.fromtimestamp(int(raw.start), tz=UTC)
    bar_end = datetime.fromtimestamp(int(raw.start) + GRANULARITY_SECONDS[granularity], tz=UTC)
    return OHLCVBar(
        instrument_id=instrument_id,
        timeframe=granularity.value,
        bar_start=bar_start,
        bar_end=bar_end,
        open=float(raw.open),
        high=float(raw.high),
        low=float(raw.low),
        close=float(raw.close),
        volume=float(raw.volume),
        adjustment=AdjustmentMode.RAW,
        source="coinbase",
        received_at=received_at,
    )
