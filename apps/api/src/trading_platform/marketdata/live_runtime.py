"""The always-on live market-data runtime (CLOSEOUT 04-03; M4.66-M4.68, M4.142; ADR-0082).

The pieces already existed and were tested one by one: the single-owner lease, the connection
manager, the sink, the flush loop (``LiveMarketService``) and the browser bus. Nothing built them
from configuration, tied the bus's refcounted demand to the subscription budget, or hosted them
beside the API. This module does:

* **One owner.** The runtime takes the PostgreSQL lease ``market_data_live_manager`` (M4.67). If
  another process owns it, this one does not stream (the HTTP API is unaffected) and retries on a
  timer, so a second API process takes over when the first dies. If the lease is lost while
  streaming, every stream stops at once.
* **Demand drives the connections.** The bus tells the runtime when the FIRST browser subscribes
  to an (instrument, channel) and when the LAST one lets go. The runtime turns that into the
  wanted symbols of each provider's ``SubscriptionBudget``; the budget decides what fits (Alpaca
  Basic: 30 symbols, the application ceiling is lower), and the rest is reported as
  ``snapshot_only``, never hidden. A provider with no demand holds no connection; after the last
  subscriber leaves it is closed once ``idle_close_seconds`` have passed.
* **Reconnecting, never silently.** The manager reconnects with backoff; a session that ends
  anyway (attempts exhausted) is restarted after ``restart_delay_seconds``. A rejected login or a
  missing entitlement is NOT retried blindly: the stream is HALTED, and ``status()`` says so until
  the process restarts with a fixed configuration.
* **Health.** ``status()`` reports, per provider, the connection state, what is subscribed, what
  did not fit, message and quarantine counts, reconnects, the last error, flush failures and
  dropped bars. The API serves it at ``GET /api/v1/market-data/live-status``.
* **Graceful stop.** ``stop()`` ends every manager, writes the last buffered state (the service's
  final flush, retried) and releases the lease.

Nothing here talks to a provider directly: the transports and normalizers come in through
``StreamDefinition``, so tests drive the real runtime with scripted or local-socket providers.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.instruments.models import Instrument
from trading_platform.marketdata.bus import Channel, MarketDataBus
from trading_platform.marketdata.freshness import ConnectionState
from trading_platform.marketdata.lease import LiveManagerLease
from trading_platform.marketdata.live_manager import LiveManager, MarketTransport, Normalizer
from trading_platform.marketdata.live_service import LiveMarketService
from trading_platform.marketdata.live_sink import LiveMarketSink, StreamSource
from trading_platform.marketdata.livebars import SessionClassifier, unknown_session
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.session_memory import SESSION_MEMORY
from trading_platform.marketdata.subscriptions import StreamPriority, SubscriptionBudget

if TYPE_CHECKING:
    from trading_platform.marketdata.gap_scanner import GapRepairScanner

logger = logging.getLogger(__name__)

SymbolLookup = Callable[[str], uuid.UUID | None]

#: a rejected login or a missing entitlement: retrying changes nothing until the configuration does
HALTING_STATES = frozenset({ConnectionState.AUTH_FAILED, ConnectionState.DISABLED})

COUNTER_KEYS = (
    "messages",
    "events",
    "quarantined",
    "reconnects",
    "sequence_gaps",
    "duplicates_or_out_of_order",
    "flushes",
    "flush_failures",
    "bars_written",
    "bars_rejected",
    "bars_dropped",
    "gaps_raised",
)

_CHANNEL_PRIORITY = {
    Channel.BAR_1M: StreamPriority.ACTIVE_CHART,
    Channel.TRADE: StreamPriority.VISIBLE_WATCHLIST,
    Channel.QUOTE: StreamPriority.VISIBLE_WATCHLIST,
}


@dataclass(frozen=True)
class StreamDefinition:
    provider_id: str
    feed_id: str
    transport_factory: Callable[[], MarketTransport]
    normalizer_factory: Callable[[SymbolLookup, Callable[[], int]], Normalizer]
    provider_max: int
    app_max: int
    build_bars_from_trades: bool  # False when the provider sends its own bars (Alpaca)
    # The session of a bar built here. Without a calendar a bar is UNKNOWN, and the bars endpoint
    # leaves UNKNOWN out of every session view; a venue that never closes says so.
    session_of: SessionClassifier = unknown_session
    build_bars_from_quotes: bool = False  # a market with quotes and no trades (forex)
    # LiveManager keyword arguments (backoff, liveness window, sleep): tests shorten them; the
    # defaults of the manager are what production uses
    manager_options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RuntimeTimings:
    flush_interval_seconds: float = 1.0
    lease_check_seconds: float = 5.0
    lease_retry_seconds: float = 5.0
    idle_close_seconds: float = 30.0
    restart_delay_seconds: float = 30.0
    tick_seconds: float = 1.0
    stop_grace_seconds: float = 10.0
    gap_scan_seconds: float = 60.0


class _BorrowedLease:
    """One lease for the whole runtime (M4.67): each provider's service borrows this view of it.
    ``acquire`` only reports that the runtime holds it; ``release`` is the runtime's job."""

    def __init__(self, lease: LiveManagerLease) -> None:
        self._lease = lease

    async def acquire(self) -> bool:
        return self._lease.held

    async def is_still_held(self) -> bool:
        # no database round trip here: the runtime's own watcher is the one checker of the real
        # connection (and it discards a dead one, which makes ``held`` false for every service)
        return self._lease.held

    async def release(self) -> None:
        return None


@dataclass
class _Session:
    manager: LiveManager
    sink: LiveMarketSink
    service: LiveMarketService
    task: asyncio.Task[Any]


@dataclass
class ProviderStream:
    """One provider's connection state: what is wanted, what streams, what went wrong."""

    definition: StreamDefinition
    clock_ns: Callable[[], int]
    bus: MarketDataBus
    lease: _BorrowedLease
    session_factory: async_sessionmaker[AsyncSession]
    store: HistoricalBarStore
    timings: RuntimeTimings
    budget: SubscriptionBudget = field(init=False)
    symbol_of: dict[uuid.UUID, str] = field(default_factory=dict)
    instrument_of: dict[str, uuid.UUID] = field(default_factory=dict)
    demand: dict[uuid.UUID, set[Channel]] = field(default_factory=dict)
    halted: str | None = None
    last_error: str | None = None
    sessions_started: int = 0
    unmapped: set[uuid.UUID] = field(default_factory=set)
    _session: _Session | None = None
    _changed: asyncio.Event = field(default_factory=asyncio.Event)
    _idle_since: float | None = None
    _retry_at: float = 0.0
    _last_final: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        d = self.definition
        self.budget = SubscriptionBudget(provider_max=d.provider_max, app_max=d.app_max)

    # -- demand (called from the bus listener, on the event loop) ------------------------------
    def add_demand(self, instrument_id: uuid.UUID, channel: Channel) -> None:
        self.demand.setdefault(instrument_id, set()).add(channel)
        self._changed.set()

    def remove_demand(self, instrument_id: uuid.UUID, channel: Channel) -> None:
        channels = self.demand.get(instrument_id)
        if channels is not None:
            channels.discard(channel)
            if not channels:
                del self.demand[instrument_id]
        self._changed.set()

    def poke(self) -> None:
        """Wake the supervisor now (a stop, or a change it should look at)."""

        self._changed.set()

    # -- state ---------------------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self._session is not None and not self._session.task.done()

    def _wanted(self) -> dict[str, StreamPriority]:
        wanted: dict[str, StreamPriority] = {}
        for instrument_id, channels in self.demand.items():
            symbol = self.symbol_of.get(instrument_id)
            if symbol is None:
                continue
            wanted[symbol] = min(_CHANNEL_PRIORITY[c] for c in channels)
        return wanted

    async def _load_symbols(self) -> None:
        missing = [i for i in self.demand if i not in self.symbol_of and i not in self.unmapped]
        if not missing:
            return
        async with self.session_factory() as session:
            rows = (
                await session.execute(
                    select(Instrument.instrument_id, Instrument.display_symbol).where(
                        Instrument.instrument_id.in_(missing)
                    )
                )
            ).all()
        found = {instrument_id: symbol for instrument_id, symbol in rows}
        for instrument_id in missing:
            symbol = found.get(instrument_id)
            if symbol is None:
                self.unmapped.add(instrument_id)  # reported in status; never guessed
                continue
            self.symbol_of[instrument_id] = symbol
            self.instrument_of[symbol] = instrument_id

    def _streamed_instruments(self) -> list[uuid.UUID]:
        session = self._session
        symbols = session.manager.status.subscribed if session else frozenset()
        return [self.instrument_of[s] for s in symbols if s in self.instrument_of]

    # -- sessions ------------------------------------------------------------------------------
    def _start_session(self) -> None:
        d = self.definition
        sink = LiveMarketSink(
            bus=self.bus,
            clock_ns=self.clock_ns,
            source=StreamSource(d.provider_id, d.feed_id),
            symbol_to_instrument=self.instrument_of.get,
            streamed_instruments=self._streamed_instruments,
            build_bars_from_trades=d.build_bars_from_trades,
            session_of=d.session_of,
            build_bars_from_quotes=d.build_bars_from_quotes,
        )
        manager = LiveManager(
            transport_factory=d.transport_factory,
            normalizer=d.normalizer_factory(self.instrument_of.get, self.clock_ns),
            budget=self.budget,
            sink=sink,
            clock_ns=self.clock_ns,
            **d.manager_options,
        )
        service = LiveMarketService(
            lease=self.lease,
            manager=manager,
            sink=sink,
            session_factory=self.session_factory,
            store=self.store,
            flush_interval_seconds=self.timings.flush_interval_seconds,
            lease_check_seconds=self.timings.lease_check_seconds,
        )
        task = asyncio.create_task(service.run(), name=f"live-{d.provider_id}")
        self._session = _Session(manager, sink, service, task)
        self.sessions_started += 1
        self._idle_since = None

    async def _end_session(self) -> None:
        """Stop the session gracefully: the manager ends, the service writes what is buffered."""

        session = self._session
        if session is None:
            return
        # the session stays visible (with its real state) until it has really ended: a status that
        # says IDLE while the connection is still closing would be untrue
        session.service.stop()
        try:
            await asyncio.wait_for(asyncio.shield(session.task), self.timings.stop_grace_seconds)
        except (TimeoutError, asyncio.CancelledError):
            session.task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await session.task
        except Exception as exc:  # noqa: BLE001 - recorded, the stream is simply over
            self.last_error = f"{type(exc).__name__}"
            logger.warning("live stream %s ended with %s", self.definition.provider_id, exc)
        self._last_final = self._counters(session)
        self._session = None

    def _after_unexpected_end(self) -> None:
        """The session task finished on its own (the manager gave up, or a halting state)."""

        session = self._session
        if session is None:
            return
        state = session.manager.status.state
        self.last_error = session.manager.status.last_error or self.last_error
        if not session.task.cancelled() and (crash := session.task.exception()) is not None:
            self.last_error = f"{type(crash).__name__}"
        self._last_final = self._counters(session)
        self._session = None
        if state in HALTING_STATES:
            self.halted = state.value
        else:
            self._retry_at = time.monotonic() + self.timings.restart_delay_seconds
        logger.warning(
            "live stream %s ended in state %s (%s)",
            self.definition.provider_id,
            state.value,
            "halted" if self.halted else "restart scheduled",
        )

    async def supervise(self, stopping: asyncio.Event) -> None:
        while not stopping.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._changed.wait(), self.timings.tick_seconds)
            self._changed.clear()
            try:
                await self._reconcile()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - one bad cycle must not end the supervisor
                self.last_error = f"{type(exc).__name__}"
                logger.exception("live stream %s: reconcile failed", self.definition.provider_id)
        await self._end_session()

    async def _reconcile(self) -> None:
        if self._session is not None and self._session.task.done():
            self._after_unexpected_end()
        await self._load_symbols()
        wanted = self._wanted()
        self.budget.replace_all(wanted)
        session = self._session
        if wanted:
            self._idle_since = None
            if session is not None:
                await session.manager.apply_plan(self.budget.plan())
            elif self.halted is None and time.monotonic() >= self._retry_at:
                self._start_session()
        elif session is not None:
            now = time.monotonic()
            if self._idle_since is None:
                self._idle_since = now
            elif now - self._idle_since >= self.timings.idle_close_seconds:
                await self._end_session()

    # -- health --------------------------------------------------------------------------------
    @staticmethod
    def _counters(session: _Session) -> dict[str, Any]:
        status = session.manager.status
        flush = session.service.status
        return {
            "messages": status.messages,
            "events": status.events,
            "quarantined": status.quarantined,
            "reconnects": status.reconnects,
            "sequence_gaps": status.sequence_gaps,
            "duplicates_or_out_of_order": status.duplicates_or_out_of_order,
            "flushes": flush.flushes,
            "flush_failures": flush.flush_failures,
            "bars_written": flush.bars_written,
            "bars_rejected": flush.bars_rejected,
            "bars_dropped": session.sink.stats.bars_dropped,
            "gaps_raised": session.sink.stats.gaps_raised,
        }

    def status(self) -> dict[str, Any]:
        d = self.definition
        session = self._session
        plan = self.budget.plan()
        counters = {**dict.fromkeys(COUNTER_KEYS, 0)}
        counters.update(self._counters(session) if session is not None else self._last_final)
        last_message_ns = session.manager.status.last_message_ns if session else None
        if session is not None:
            state = session.manager.status.state.value
        elif self.halted is not None:
            state = self.halted
        elif not self._wanted():
            state = "IDLE"  # nothing wanted, or nothing wanted that maps to a provider symbol
        elif time.monotonic() < self._retry_at:
            state = "RESTART_PENDING"
        else:
            state = "STARTING"
        return {
            "provider_id": d.provider_id,
            "feed_id": d.feed_id,
            "state": state,
            "halted": self.halted,
            "wanted_instruments": len(self.demand),
            "subscribed": sorted(session.manager.status.subscribed) if session else [],
            "snapshot_only": list(plan.snapshot_only),  # wanted, did not fit the budget
            "unmapped_instruments": len(self.unmapped),
            "app_max": d.app_max,
            "provider_max": d.provider_max,
            "sessions_started": self.sessions_started,
            "last_message_age_seconds": (
                round((self.clock_ns() - last_message_ns) / 1_000_000_000, 3)
                if last_message_ns is not None
                else None
            ),
            "last_error": (session.manager.status.last_error if session else None)
            or self.last_error,
            **counters,
        }


class _DemandBridge:
    """The bus's listener: the first subscriber of an (instrument, channel) wants it, the last one
    lets go. It remembers which provider each key was routed to, because the bus forgets the source
    before it announces the last release."""

    def __init__(self, runtime: LiveMarketRuntime, bus: MarketDataBus) -> None:
        self._runtime = runtime
        self._bus = bus
        self._routes: dict[tuple[uuid.UUID, Channel], str] = {}

    def on_first(self, instrument_id: uuid.UUID, channel: Channel) -> None:
        resolution = self._bus.source_of(instrument_id, channel)
        provider_id = resolution.provider_id if resolution is not None else None
        stream = self._runtime.streams.get(provider_id) if provider_id else None
        if stream is None:
            self._runtime.unrouted += 1  # a source this runtime does not run: counted, not hidden
            return
        self._routes[(instrument_id, channel)] = stream.definition.provider_id
        stream.add_demand(instrument_id, channel)

    def on_last(self, instrument_id: uuid.UUID, channel: Channel) -> None:
        provider_id = self._routes.pop((instrument_id, channel), None)
        stream = self._runtime.streams.get(provider_id) if provider_id else None
        if stream is not None:
            stream.remove_demand(instrument_id, channel)


class LiveMarketRuntime:
    def __init__(
        self,
        *,
        definitions: list[StreamDefinition],
        unconfigured: dict[str, str] | None = None,
        bus: MarketDataBus,
        lease: LiveManagerLease,
        session_factory: async_sessionmaker[AsyncSession],
        store: HistoricalBarStore,
        clock_ns: Callable[[], int] = time.time_ns,
        timings: RuntimeTimings = RuntimeTimings(),  # noqa: B008 - frozen, shared on purpose
        gap_scanner: GapRepairScanner | None = None,
        on_start: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self._on_start = on_start
        self._gap_scanner = gap_scanner
        if gap_scanner is not None:
            gap_scanner.bind_demand(self.has_demand)
        self._lease = lease
        self._bus = bus
        self._timings = timings
        self.unconfigured = dict(unconfigured or {})  # provider -> why it has no stream here
        borrowed = _BorrowedLease(lease)
        self.streams: dict[str, ProviderStream] = {
            d.provider_id: ProviderStream(
                definition=d,
                clock_ns=clock_ns,
                bus=bus,
                lease=borrowed,
                session_factory=session_factory,
                store=store,
                timings=timings,
            )
            for d in definitions
        }
        self.owner = False
        self.lease_lost = False
        self.lease_losses = 0  # how many times the lease went away while streaming
        self.lease_error: str | None = None
        self.unrouted = 0
        self._stopping = asyncio.Event()
        self._bridge = _DemandBridge(self, bus)

    # -- life cycle ----------------------------------------------------------------------------
    def attach(self) -> None:
        """Start listening to the bus (existing subscriptions are announced at once)."""

        self._bus.set_listener(self._bridge)

    def stop(self) -> None:
        self._stopping.set()

    def has_demand(self, instrument_id: uuid.UUID) -> bool:
        """True when a browser is subscribed to this instrument on any provider's stream."""

        return any(instrument_id in stream.demand for stream in self.streams.values())

    async def run(self) -> None:
        while not self._stopping.is_set():
            try:
                got = await self._lease.acquire()
            except Exception as exc:  # noqa: BLE001 - the database may be down: retry, say so
                self.lease_error = type(exc).__name__
                logger.warning("live runtime: lease attempt failed (%s)", self.lease_error)
                got = False
            else:
                self.lease_error = None
            if not got:
                self.owner = False
                await self._sleep(self._timings.lease_retry_seconds)
                continue
            self.owner, self.lease_lost = True, False
            try:
                await self._run_on_start()
                await self._own_the_streams()
            finally:
                self.owner = False
                await self._lease.release()
        self.owner = False
        SESSION_MEMORY.clear()  # prices that may not be kept end with the app

    async def _run_on_start(self) -> None:
        """Once per process, as the owner. A failure is logged and tried at the next start."""

        step, self._on_start = self._on_start, None
        if step is None:
            return
        try:
            await step()
        except Exception:  # noqa: BLE001 - live prices do not depend on it
            logger.exception("live runtime: the start-up step failed")

    async def _own_the_streams(self) -> None:
        halt = asyncio.Event()
        tasks = [
            asyncio.create_task(stream.supervise(halt), name=f"supervise-{pid}")
            for pid, stream in self.streams.items()
        ]
        stop_waiter = asyncio.create_task(self._stopping.wait())
        lost_waiter = asyncio.create_task(self._watch_lease(halt))
        if self._gap_scanner is not None:
            # only the owner scans: the owner is the process that records live gaps
            tasks.append(asyncio.create_task(self._scan_gaps(halt), name="scan-gaps"))
        try:
            await asyncio.wait({stop_waiter, lost_waiter}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            halt.set()  # each supervisor ends its session gracefully (final flush) and returns
            for stream in self.streams.values():
                stream.poke()
            stop_waiter.cancel()  # only an event wait: safe to cancel
            # the lease watcher is NOT cancelled: a cancelled query poisons the lease's single
            # connection, and the release below needs it. It sees ``halt`` and ends by itself.
            await asyncio.gather(*tasks, stop_waiter, lost_waiter, return_exceptions=True)

    async def _scan_gaps(self, halt: asyncio.Event) -> None:
        """Queue repairs for the live gaps that are due, once at the start and then on a timer.
        A failed scan is reported in ``status()`` and tried again; it never ends the runtime."""

        scanner = self._gap_scanner
        if scanner is None:
            return
        while not halt.is_set():
            await scanner.scan_safely()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(halt.wait(), self._timings.gap_scan_seconds)

    async def _watch_lease(self, halt: asyncio.Event) -> None:
        while not halt.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(halt.wait(), self._timings.lease_check_seconds)
            if halt.is_set():
                return
            if not await self._lease.is_still_held():
                self.lease_lost = True  # another process may own the streams now
                self.lease_losses += 1
                return

    async def _sleep(self, seconds: float) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._stopping.wait(), seconds)

    # -- health --------------------------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        return {
            "owner": self.owner,
            "lease_lost": self.lease_lost,
            "lease_losses": self.lease_losses,
            "lease_error": self.lease_error,
            "browser_clients": self._bus.client_count,
            "unrouted_subscriptions": self.unrouted,
            "unconfigured": dict(self.unconfigured),
            "gap_repair": None if self._gap_scanner is None else self._gap_scanner.status(),
            "providers": [stream.status() for stream in self.streams.values()],
        }
