"""Map raw Alpaca responses to canonical contracts.

Source: spec/milestones/M00.md M0.6 (canonical contracts), M0.7.11
(required adapter behavior: preserve provider timestamp and local receipt
timestamp; explicitly store feed=iex; never merge IEX and SIP without
provider metadata).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from trading_platform.data_sources.contracts import AdjustmentMode, OHLCVBar, Quote
from trading_platform.data_sources.providers.alpaca.models import AlpacaRawBar, AlpacaRawQuote

_TIMEFRAME_RE = re.compile(r"^(?P<n>\d+)(?P<unit>Min|Hour|Day|Week)$")

_UNIT_TO_TIMEDELTA = {
    "Min": timedelta(minutes=1),
    "Hour": timedelta(hours=1),
    "Day": timedelta(days=1),
    "Week": timedelta(weeks=1),
}


def timeframe_to_timedelta(timeframe: str) -> timedelta:
    """Convert an Alpaca timeframe string (e.g. ``"1Min"``, ``"5Min"``) to a duration."""
    match = _TIMEFRAME_RE.match(timeframe)
    if not match:
        raise ValueError(f"unsupported Alpaca timeframe: {timeframe!r}")
    n = int(match.group("n"))
    unit = _UNIT_TO_TIMEDELTA[match.group("unit")]
    return n * unit


def map_bar(
    *,
    instrument_id: str,
    timeframe: str,
    raw: AlpacaRawBar,
    adjustment: AdjustmentMode,
    feed: str,
    received_at: datetime,
) -> OHLCVBar:
    if feed != "iex":
        raise ValueError(
            "Alpaca Basic only serves the IEX feed; got feed="
            f"{feed!r} (M0.7.1: never merge IEX and SIP without provider metadata)"
        )
    bar_start = raw.t
    bar_end = bar_start + timeframe_to_timedelta(timeframe)
    return OHLCVBar(
        instrument_id=instrument_id,
        timeframe=timeframe,
        bar_start=bar_start,
        bar_end=bar_end,
        open=raw.o,
        high=raw.h,
        low=raw.l,
        close=raw.c,
        volume=raw.v,
        trade_count=raw.n,
        vwap=raw.vw,
        adjustment=adjustment,
        source="alpaca_iex",
        received_at=received_at,
    )


def map_quote(
    *,
    instrument_id: str,
    raw: AlpacaRawQuote,
    received_at: datetime,
) -> Quote:
    return Quote(
        instrument_id=instrument_id,
        timestamp=raw.t,
        bid=raw.bp,
        bid_size=raw.bs,
        ask=raw.ap,
        ask_size=raw.ask_size,
        source="alpaca_iex",
        received_at=received_at,
        crossed_market=raw.bp > raw.ap,
    )
