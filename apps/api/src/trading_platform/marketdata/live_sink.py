"""The consumer side of the live manager (M4.66, M4.68): one sink that fans events out to

* the browser bus (non-blocking, presentation only),
* the local 1m bar builder (trades -> bars), for sources that give trades but no bars,
* the canonical writer buffer (bars headed for Parquet through ``ingest_bars``),
* the latest-state updater (coalesced: only the newest quote/trade per instrument is written),
* the gap monitor (disconnect and sequence gaps become rows in ``market_data_gaps``).

A provider whose data may not be kept (``session_memory``) goes to the browser bus and to memory
only: nothing of it, not even a gap, ever reaches a write buffer.

Nothing here awaits: ``on_events`` runs inside the provider read loop and must never block it.
The asynchronous work (database writes) happens in the ``flush_*`` methods, which a periodic
task calls. Bounded buffers follow M4.68: presentation state coalesces, but CANONICAL bar loss is
never silent: when the writer buffer overflows, the oldest bars are dropped, counted, and a gap is
raised for the affected instrument so the loss is repairable.
"""

from __future__ import annotations

import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.bus import MarketDataBus
from trading_platform.marketdata.enums import GapReason
from trading_platform.marketdata.freshness import ConnectionState
from trading_platform.marketdata.gaps import DetectedGap
from trading_platform.marketdata.live_manager import GapNotice
from trading_platform.marketdata.livebars import (
    SessionClassifier,
    TickBarBuilder,
    unknown_session,
)
from trading_platform.marketdata.models import (
    NS_PER_SECOND,
    MarketBar,
    MarketQuote,
    MarketTrade,
)
from trading_platform.marketdata.providers.contracts import ProviderEvent
from trading_platform.marketdata.quote_bars import QuoteBarBuilder
from trading_platform.marketdata.session_memory import (
    MEMORY_ONLY_PROVIDERS,
    SESSION_MEMORY,
    SessionMemory,
)

BASE_TIMEFRAME_SECONDS = 60


@dataclass
class PendingWrites:
    """Coalesced state taken from the sink for one write cycle."""

    quotes: OrderedDict = field(default_factory=OrderedDict)  # type: ignore[type-arg]
    trades: OrderedDict = field(default_factory=OrderedDict)  # type: ignore[type-arg]
    bars: OrderedDict = field(default_factory=OrderedDict)  # type: ignore[type-arg]
    gaps: list[tuple[uuid.UUID, DetectedGap]] = field(default_factory=list)


@dataclass
class SinkStats:
    events: int = 0
    bars_built: int = 0
    bars_dropped: int = 0
    gaps_raised: int = 0
    latest_coalesced: int = 0


@dataclass(frozen=True)
class StreamSource:
    """Which provider/feed the manager's stream represents (for gap attribution)."""

    provider_id: str
    feed_id: str


@dataclass
class LiveMarketSink:
    bus: MarketDataBus
    clock_ns: Callable[[], int]
    source: StreamSource
    symbol_to_instrument: Callable[[str], uuid.UUID | None]
    streamed_instruments: Callable[[], list[uuid.UUID]]
    build_bars_from_trades: bool = True  # False when the provider sends its own bars
    session_of: SessionClassifier = unknown_session
    build_bars_from_quotes: bool = False  # True when the market publishes no trades (forex)
    writer_max: int = 20_000
    state: ConnectionState = ConnectionState.DISCONNECTED
    stats: SinkStats = field(default_factory=SinkStats)
    _builders: dict[uuid.UUID, TickBarBuilder] = field(default_factory=dict)
    _quote_builders: dict[uuid.UUID, QuoteBarBuilder] = field(default_factory=dict)
    _bars: list[MarketBar] = field(default_factory=list)
    _quotes: OrderedDict[tuple[uuid.UUID, str, str], MarketQuote] = field(
        default_factory=OrderedDict
    )
    _trades: OrderedDict[tuple[uuid.UUID, str, str], MarketTrade] = field(
        default_factory=OrderedDict
    )
    _latest_bars: OrderedDict[tuple[uuid.UUID, str, str, int], MarketBar] = field(
        default_factory=OrderedDict
    )
    _gaps: list[tuple[uuid.UUID, DetectedGap]] = field(default_factory=list)
    # decided from the provider, not passed in, so no caller can forget it
    _memory: SessionMemory | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        if self.source.provider_id in MEMORY_ONLY_PROVIDERS:
            self._memory = SESSION_MEMORY

    # -- LiveSink protocol (all synchronous and non-blocking) ---------------------------------
    def on_events(self, events: list[ProviderEvent]) -> None:
        for event in events:
            self.stats.events += 1
            self.bus.publish([event])
            if event.quote is not None:
                if self._memory is not None:
                    self._memory.put_quote(event.quote)
                else:
                    self._remember(
                        self._quotes,
                        (event.quote.instrument_id, event.quote.provider_id, event.quote.feed_id),
                        event.quote,
                    )
                if self.build_bars_from_quotes:
                    self._build_from_quote(event.quote)
            if event.trade is not None and self._memory is None:
                trade = event.trade
                self._remember(
                    self._trades, (trade.instrument_id, trade.provider_id, trade.feed_id), trade
                )
                if self.build_bars_from_trades:
                    self._build(trade)
            if event.bar is not None:
                self._store_bar(event.bar)

    def on_state(self, state: ConnectionState) -> None:
        self.state = state

    def on_gap(self, gap: GapNotice) -> None:
        if self._memory is not None:
            return  # nothing is stored, so there is nothing to repair
        if gap.symbol is not None:
            instrument = self.symbol_to_instrument(gap.symbol)
            targets = [instrument] if instrument else []
        else:
            targets = self.streamed_instruments()
        span = BASE_TIMEFRAME_SECONDS * NS_PER_SECOND
        start = gap.start_ns - gap.start_ns % span
        # an open gap (sequence hole awaiting repair) is recorded as the minute it happened in
        end_ns = gap.end_ns if gap.end_ns is not None else start + span
        end = max(start + span, end_ns + (-end_ns) % span)
        for instrument_id in targets:
            self._add_gap(instrument_id, DetectedGap(start, end, (end - start) // span, gap.reason))

    # -- internals ---------------------------------------------------------------------------
    def _add_gap(self, instrument_id: uuid.UUID, gap: DetectedGap) -> None:
        """Queue a gap, merging it into an adjacent pending one of the same reason so a burst of
        drops or flapping reconnects is ONE gap row, not one per event."""

        for index in range(len(self._gaps) - 1, -1, -1):
            queued_id, queued = self._gaps[index]
            if queued_id == instrument_id and queued.reason is gap.reason:
                if gap.start_ns <= queued.end_ns and queued.start_ns <= gap.end_ns:
                    start, end = min(queued.start_ns, gap.start_ns), max(queued.end_ns, gap.end_ns)
                    span = BASE_TIMEFRAME_SECONDS * NS_PER_SECOND
                    self._gaps[index] = (
                        instrument_id,
                        DetectedGap(start, end, (end - start) // span, gap.reason),
                    )
                    return
                break
        self._gaps.append((instrument_id, gap))
        self.stats.gaps_raised += 1

    def _remember(self, store: OrderedDict, key: tuple, value: object) -> None:  # type: ignore[type-arg]
        if key in store:
            del store[key]
            self.stats.latest_coalesced += 1  # only the newest state is ever written
        store[key] = value

    def _build_from_quote(self, quote: MarketQuote) -> None:
        builder = self._quote_builders.get(quote.instrument_id)
        if builder is None:
            builder = QuoteBarBuilder(
                timeframe_seconds=BASE_TIMEFRAME_SECONDS, session_of=self.session_of
            )
            if self._memory is not None:  # a reconnect goes on with the minute it left
                builder.resume(self._memory.last_bar(quote.instrument_id))
            self._quote_builders[quote.instrument_id] = builder
        for bar in builder.add(quote, now_ns=self.clock_ns()):
            self.stats.bars_built += 1
            self.bus.publish([ProviderEvent(bar=bar)])
            self._store_bar(bar)

    def _build(self, trade: MarketTrade) -> None:
        builder = self._builders.get(trade.instrument_id)
        if builder is None:
            builder = TickBarBuilder(
                trade.instrument_id,
                timeframe_seconds=BASE_TIMEFRAME_SECONDS,
                session_of=self.session_of,
            )
            self._builders[trade.instrument_id] = builder
        for bar in builder.add(trade, now_ns=self.clock_ns()):
            self.stats.bars_built += 1
            self.bus.publish([ProviderEvent(bar=bar)])
            self._store_bar(bar)

    def _store_bar(self, bar: MarketBar) -> None:
        if self._memory is not None:
            self._memory.put_bar(bar)
            return
        self._remember(
            self._latest_bars,
            (bar.instrument_id, bar.provider_id, bar.feed_id, bar.timeframe_seconds),
            bar,
        )
        self._bars.append(bar)
        self._trim_writer_buffer()

    def _trim_writer_buffer(self) -> None:
        overflow = len(self._bars) - self.writer_max
        if overflow > 0:
            # canonical loss is EXPLICIT: count it and raise a gap for every affected instrument
            dropped, self._bars = self._bars[:overflow], self._bars[overflow:]
            self.stats.bars_dropped += len(dropped)
            for instrument_id in {b.instrument_id for b in dropped}:
                window = [b for b in dropped if b.instrument_id == instrument_id]
                start = min(b.bar_start_ns for b in window)
                end = max(b.bar_end_ns for b in window)
                span = (end - start) // (BASE_TIMEFRAME_SECONDS * NS_PER_SECOND)
                self._add_gap(
                    instrument_id, DetectedGap(start, end, max(1, span), GapReason.UNKNOWN)
                )

    # -- periodic asynchronous flushes -------------------------------------------------------
    def drain_bars(self) -> list[MarketBar]:
        """Bars waiting for the canonical writer (``ingest_bars``); empties the buffer."""

        bars, self._bars = self._bars, []
        return bars

    def requeue_bars(self, bars: list[MarketBar]) -> None:
        """Put bars back IN FRONT of anything buffered since (a failed write is retried, not
        lost); the buffer stays bounded, and any overflow is counted and raised as a gap."""

        self._bars = [*bars, *self._bars]
        self._trim_writer_buffer()

    def take_pending(self, *, latest: bool = True, gaps: bool = True) -> PendingWrites:
        taken = PendingWrites()
        if latest:
            taken.quotes, self._quotes = self._quotes, OrderedDict()
            taken.trades, self._trades = self._trades, OrderedDict()
            taken.bars, self._latest_bars = self._latest_bars, OrderedDict()
        if gaps:
            taken.gaps, self._gaps = self._gaps, []
        return taken

    def restore(self, taken: PendingWrites) -> None:
        """Undo ``take_pending`` after a failed write; anything NEWER wins over the restored."""

        for mine, restored in (
            (self._quotes, taken.quotes),
            (self._trades, taken.trades),
            (self._latest_bars, taken.bars),
        ):
            merged = OrderedDict(restored)
            merged.update(mine)
            mine.clear()
            mine.update(merged)
        self._gaps = [*taken.gaps, *self._gaps]

    async def write_latest(self, session: AsyncSession, taken: PendingWrites) -> int:
        """Write only the NEWEST quote/trade/bar per key (the rest were coalesced away)."""

        written = 0
        for quote in taken.quotes.values():
            written += await repo.upsert_latest_quote(session, quote)
        for trade in taken.trades.values():
            written += await repo.upsert_latest_trade(session, trade)
        for bar in taken.bars.values():
            written += await repo.upsert_latest_bar(session, bar)
        return written

    async def write_gaps(
        self, session: AsyncSession, taken: PendingWrites, *, now: datetime
    ) -> int:
        """Persist raised gaps (repeatable: a window already known is left as it is)."""

        created = 0
        grouped: dict[uuid.UUID, list[DetectedGap]] = {}
        for instrument_id, gap in taken.gaps:
            grouped.setdefault(instrument_id, []).append(gap)
        for instrument_id, gaps in grouped.items():
            created += await repo.record_gaps(
                session,
                gaps,
                instrument_id=instrument_id,
                provider_id=self.source.provider_id,
                feed_id=self.source.feed_id,
                data_kind="bars",
                timeframe_seconds=BASE_TIMEFRAME_SECONDS,
                detected_at=now,
            )
        return created

    async def flush_latest(self, session: AsyncSession) -> int:
        taken = self.take_pending(latest=True, gaps=False)
        try:
            return await self.write_latest(session, taken)
        except BaseException:
            self.restore(taken)
            raise

    async def flush_gaps(self, session: AsyncSession, *, now: datetime) -> int:
        taken = self.take_pending(latest=False, gaps=True)
        try:
            return await self.write_gaps(session, taken, now=now)
        except BaseException:
            self.restore(taken)
            raise
