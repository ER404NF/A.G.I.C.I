"""Raw Coinbase Advanced Trade public API models.

Confirmed live 2026-09-13 against
https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/public/get-public-product-candles:
candle field names and the `granularity` enum values.
"""

from __future__ import annotations

from enum import StrEnum

from trading_platform.data_sources.raw_model import RawProviderModel


class Granularity(StrEnum):
    ONE_MINUTE = "ONE_MINUTE"
    FIVE_MINUTE = "FIVE_MINUTE"
    FIFTEEN_MINUTE = "FIFTEEN_MINUTE"
    THIRTY_MINUTE = "THIRTY_MINUTE"
    ONE_HOUR = "ONE_HOUR"
    TWO_HOUR = "TWO_HOUR"
    FOUR_HOUR = "FOUR_HOUR"
    SIX_HOUR = "SIX_HOUR"
    ONE_DAY = "ONE_DAY"


#: Duration in seconds for each granularity, used to compute a bar's end time.
GRANULARITY_SECONDS = {
    Granularity.ONE_MINUTE: 60,
    Granularity.FIVE_MINUTE: 5 * 60,
    Granularity.FIFTEEN_MINUTE: 15 * 60,
    Granularity.THIRTY_MINUTE: 30 * 60,
    Granularity.ONE_HOUR: 60 * 60,
    Granularity.TWO_HOUR: 2 * 60 * 60,
    Granularity.FOUR_HOUR: 4 * 60 * 60,
    Granularity.SIX_HOUR: 6 * 60 * 60,
    Granularity.ONE_DAY: 24 * 60 * 60,
}


class CoinbaseCandle(RawProviderModel):
    start: str
    low: str
    high: str
    open: str
    close: str
    volume: str


class CoinbaseCandlesResponse(RawProviderModel):
    candles: list[CoinbaseCandle] = []
