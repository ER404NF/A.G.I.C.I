"""1-minute candles from quotes, for a market that publishes no trades (forex, ADR-0102).

The price is the MID of bid and ask. There is no volume to know, so volume is 0 and
``trade_count`` and ``vwap`` are absent: a quote update is not a trade. A minute with no quote has
no bar. A quote older than the current minute is ignored, so a finished candle never changes; one
dated ahead of our clock is ignored too, or every real quote after it would look old.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import Decimal

from trading_platform.marketdata.enums import (
    AdjustmentMode,
    AggregationOrigin,
    MarketDataQuality,
)
from trading_platform.marketdata.livebars import SessionClassifier, unknown_session
from trading_platform.marketdata.models import NS_PER_SECOND, MarketBar, MarketQuote
from trading_platform.marketdata.settlement import settlement_state


@dataclass
class QuoteBarBuilder:
    """One (instrument, provider, feed) quote stream."""

    timeframe_seconds: int = 60
    session_of: SessionClassifier = unknown_session
    _bar: MarketBar | None = field(default=None)

    def resume(self, bar: MarketBar | None) -> None:
        """Go on from the newest candle already built (a new session in the same process)."""

        self._bar = bar

    def add(self, quote: MarketQuote, *, now_ns: int) -> list[MarketBar]:
        """The bars that changed: the current one, preceded by the finished one when the
        minute has just turned over."""

        if not quote.bid_price or not quote.ask_price:
            return []
        price = (quote.bid_price + quote.ask_price) / Decimal(2)
        span = self.timeframe_seconds * NS_PER_SECOND
        start = quote.event_time_ns - quote.event_time_ns % span
        if start > now_ns + span:
            return []
        current = self._bar
        if current is not None and start < current.bar_start_ns:
            return []
        if current is not None and start == current.bar_start_ns:
            if current.low <= price <= current.high and price == current.close:
                return []
            self._bar = replace(
                current,
                high=max(current.high, price),
                low=min(current.low, price),
                close=price,
                revision=current.revision + 1,
                received_at_ns=now_ns,
                last_observed_at_ns=quote.received_at_ns,
            )
            return [self._bar]

        self._bar = MarketBar(
            instrument_id=quote.instrument_id,
            provider_id=quote.provider_id,
            feed_id=quote.feed_id,
            quality=MarketDataQuality.DERIVED_LOCAL,
            timeframe_seconds=self.timeframe_seconds,
            bar_start_ns=start,
            bar_end_ns=start + span,
            open=price,
            high=price,
            low=price,
            close=price,
            volume=Decimal(0),
            vwap=None,
            trade_count=None,
            adjustment_mode=AdjustmentMode.RAW,
            aggregation_origin=AggregationOrigin.LIVE_AGGREGATED,
            session_kind=self.session_of(start),
            revision=1,
            settlement_state=settlement_state(start + span, now_ns),
            received_at_ns=now_ns,
            last_observed_at_ns=quote.received_at_ns,
        )
        if current is None:
            return [self._bar]
        finished = replace(current, settlement_state=settlement_state(current.bar_end_ns, now_ns))
        return [finished, self._bar] if finished != current else [self._bar]
