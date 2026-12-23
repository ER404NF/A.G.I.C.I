"""Prices that may be shown but never kept.

Tiingo's free plan forbids storing its data, or anything worked out from it, in any durable place.
Its quotes, the candles built from them and the recent candles it serves live here, in this
process only, for the chart. They are never written to PostgreSQL, Parquet, a raw artifact, a job
or a log, and are gone when the app stops. Demo wallets, AI traders and the assistant are not
given this memory: they are refused.
"""

from __future__ import annotations

import uuid
from collections import OrderedDict
from dataclasses import dataclass

from trading_platform.marketdata.models import MarketBar, MarketQuote

MEMORY_ONLY_PROVIDERS = frozenset({"tiingo"})

CHART_ONLY = (
    "Tiingo prices are for looking at on the chart only: its terms do not allow them in demo "
    "wallets, AI traders or the assistant"
)
NO_DOWNLOAD = "candles load when the chart opens; Tiingo's terms do not allow storing them"

MAX_INSTRUMENTS = 100
MAX_BARS = 2880  # two days of minutes for one pair
MAX_HISTORIES = 12  # one pair in one candle size each
MAX_HISTORY_BARS = 10_000


class NotStorableError(RuntimeError):
    """Something tried to write down data that may only be held in memory."""


def assert_storable(provider_id: str) -> None:
    """The last line of defence, called by everything that writes market data."""

    if provider_id in MEMORY_ONLY_PROVIDERS:
        raise NotStorableError(f"{provider_id} data may not be stored")


@dataclass(frozen=True)
class History:
    """One answer to "the recent candles", oldest first."""

    bars: list[MarketBar]
    fetched_ns: int
    wait_seconds: float  # before asking for more


class SessionMemory:
    """Bounded: the pair unused for longest goes first, then its oldest minutes."""

    def __init__(self, *, max_instruments: int = MAX_INSTRUMENTS, max_bars: int = MAX_BARS) -> None:
        self._max_instruments = max_instruments
        self._max_bars = max_bars
        self._quotes: dict[uuid.UUID, MarketQuote] = {}
        self._bars: OrderedDict[uuid.UUID, OrderedDict[int, MarketBar]] = OrderedDict()
        self._histories: OrderedDict[tuple[uuid.UUID, int], History] = OrderedDict()
        self.session = 0  # counts the clears, so an answer asked for before one is not kept after

    def _touch(self, instrument_id: uuid.UUID) -> OrderedDict[int, MarketBar]:
        bars = self._bars.setdefault(instrument_id, OrderedDict())
        self._bars.move_to_end(instrument_id)
        while len(self._bars) > self._max_instruments:
            gone, _ = self._bars.popitem(last=False)
            self._quotes.pop(gone, None)
        return bars

    def put_quote(self, quote: MarketQuote) -> None:
        self._touch(quote.instrument_id)
        self._quotes[quote.instrument_id] = quote

    def put_bar(self, bar: MarketBar) -> None:
        bars = self._touch(bar.instrument_id)
        bars[bar.bar_start_ns] = bar
        while len(bars) > self._max_bars:
            bars.popitem(last=False)

    def quote(self, instrument_id: uuid.UUID) -> MarketQuote | None:
        return self._quotes.get(instrument_id)

    def last_bar(self, instrument_id: uuid.UUID) -> MarketBar | None:
        bars = self._bars.get(instrument_id)
        return next(reversed(bars.values())) if bars else None

    def bars(self, instrument_id: uuid.UUID, start_ns: int, end_ns: int) -> list[MarketBar]:
        found = self._bars.get(instrument_id, OrderedDict()).values()
        wanted = [b for b in found if start_ns <= b.bar_start_ns < end_ns]
        return sorted(wanted, key=lambda b: b.bar_start_ns)

    def history(self, instrument_id: uuid.UUID, timeframe_seconds: int) -> History | None:
        key = (instrument_id, timeframe_seconds)
        if key in self._histories:
            self._histories.move_to_end(key)
        return self._histories.get(key)

    def put_history(
        self, instrument_id: uuid.UUID, timeframe_seconds: int, history: History, *, session: int
    ) -> None:
        if session != self.session:
            return
        kept = History(history.bars[-MAX_HISTORY_BARS:], history.fetched_ns, history.wait_seconds)
        self._histories[(instrument_id, timeframe_seconds)] = kept
        self._histories.move_to_end((instrument_id, timeframe_seconds))
        while len(self._histories) > MAX_HISTORIES:
            self._histories.popitem(last=False)

    def clear(self) -> None:
        self.session += 1
        self._histories.clear()
        self._quotes.clear()
        self._bars.clear()


SESSION_MEMORY = SessionMemory()
