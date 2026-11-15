from datetime import UTC, datetime

from trading_platform.data_sources.providers.coinbase.mapper import map_candle
from trading_platform.data_sources.providers.coinbase.models import CoinbaseCandle, Granularity


def test_map_candle_computes_bar_end_from_granularity() -> None:
    raw = CoinbaseCandle(
        start="1757508600",
        low="109500.12",
        high="109800.50",
        open="109600.00",
        close="109750.25",
        volume="12.345",
    )
    bar = map_candle(
        instrument_id="CRYPTO:COINBASE:BTC-USD",
        granularity=Granularity.ONE_MINUTE,
        raw=raw,
        received_at=datetime(2026, 9, 10, tzinfo=UTC),
    )
    assert (bar.bar_end - bar.bar_start).total_seconds() == 60
    assert bar.source == "coinbase"
    assert bar.close == 109750.25
