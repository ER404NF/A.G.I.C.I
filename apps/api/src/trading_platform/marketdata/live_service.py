"""The live market-data service: lease -> manager -> sink -> periodic flush (M4.66, M4.67, M4.142).

One object ties the pieces together so a process can own the provider streams safely:

1. take the single-owner lease; if another process owns it, do NOT start (the HTTP API is
   unaffected) and report ``owner=False``;
2. run the connection manager, feeding the sink;
3. every ``flush_interval`` write coalesced latest state, persist raised gaps and hand the buffered
   bars to the canonical writer; a flush that fails is counted and RETRIED next cycle (bars are
   put back in front of the buffer), never dropped silently;
4. watch the lease: if the connection holding it is lost, stop the streams (another process may
   already have taken over);
5. on stop, flush one last time and release the lease.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.marketdata.ingest import ingest_bars
from trading_platform.marketdata.live_manager import LiveManager
from trading_platform.marketdata.live_sink import LiveMarketSink
from trading_platform.marketdata.models import MarketBar
from trading_platform.marketdata.parquet_store import (
    HistoricalBarStore,
    StoreError,
    storage_problem,
)

logger = logging.getLogger(__name__)


class Lease(Protocol):
    """What the service asks of a lease. ``LiveManagerLease`` is one, and so is the borrowed view
    the runtime hands each provider's service (one lease for all providers, M4.67)."""

    async def acquire(self) -> bool: ...

    async def is_still_held(self) -> bool: ...

    async def release(self) -> None: ...


@dataclass
class ServiceStatus:
    owner: bool = False
    running: bool = False
    lease_lost: bool = False
    flushes: int = 0
    flush_failures: int = 0
    bars_written: int = 0
    # bars the store could not hold exactly: set aside, logged and counted, never retried for ever
    bars_rejected: int = 0
    last_error: str | None = None


class LiveMarketService:
    def __init__(
        self,
        *,
        lease: Lease,
        manager: LiveManager,
        sink: LiveMarketSink,
        session_factory: async_sessionmaker[AsyncSession],
        store: HistoricalBarStore,
        flush_interval_seconds: float = 1.0,
        lease_check_seconds: float = 5.0,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._lease = lease
        self._manager = manager
        self._sink = sink
        self._factory = session_factory
        self._store = store
        self._flush_interval = flush_interval_seconds
        self._lease_check = lease_check_seconds
        self._now = now
        self._stop = asyncio.Event()
        self.status = ServiceStatus()

    def stop(self) -> None:
        self._stop.set()
        self._manager.stop()

    async def run(self) -> ServiceStatus:
        if not await self._lease.acquire():
            return self.status  # someone else owns the streams: do not start a duplicate
        self.status.owner = True
        self.status.running = True
        tasks = [
            asyncio.create_task(self._manager.run()),
            asyncio.create_task(self._flush_loop()),
            asyncio.create_task(self._lease_watchdog()),
        ]
        try:
            await tasks[0]  # the manager decides when the service is done (or stop() is called)
        finally:
            self._stop.set()
            for task in tasks[1:]:
                task.cancel()
            await asyncio.gather(*tasks[1:], return_exceptions=True)
            await self._final_flush()  # nothing buffered is left behind
            self.status.running = False
            await self._lease.release()
        return self.status

    async def _flush_loop(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self._flush_interval)
            except TimeoutError:
                await self.flush_once()

    async def _lease_watchdog(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self._lease_check)
            except TimeoutError:
                if not await self._lease.is_still_held():
                    self.status.lease_lost = True  # another process may own the streams now
                    self._manager.stop()
                    return

    async def _final_flush(self, attempts: int = 3) -> None:
        """The last write before exit is retried a few times: there is no next cycle."""

        for attempt in range(attempts):
            failures = self.status.flush_failures
            await self.flush_once()
            if self.status.flush_failures == failures:
                return
            await asyncio.sleep(0.05 * (attempt + 1))

    async def flush_once(self) -> None:
        """One write cycle. Each part is independent: a failing part is counted and retried on
        the next cycle without blocking the others."""

        self.status.flushes += 1
        moment = self._now()
        taken = self._sink.take_pending()
        try:
            async with self._factory() as session:
                await self._sink.write_latest(session, taken)
                await self._sink.write_gaps(session, taken, now=moment)
                await session.commit()
        except asyncio.CancelledError:
            self._sink.restore(taken)  # cancelled mid-write: keep the state for the final flush
            raise
        except Exception as exc:  # noqa: BLE001 - a bad flush must not kill the stream
            self._sink.restore(taken)  # the same state is written on the next cycle
            self._failed("latest/gaps", exc)
        bars = self._reject_unstorable(self._sink.drain_bars())
        if not bars:
            return
        try:
            result = await ingest_bars(self._factory, self._store, bars, now=moment)
            self.status.bars_written += result.bars_written
        except asyncio.CancelledError:
            self._sink.requeue_bars(bars)
            raise
        except Exception as exc:  # noqa: BLE001
            self._sink.requeue_bars(bars)  # retried next cycle, never dropped
            self._failed("bars", exc)

    def _reject_unstorable(self, bars: list[MarketBar]) -> list[MarketBar]:
        keep: list[MarketBar] = []
        for bar in bars:
            problem = storage_problem(bar)
            if problem is None:
                keep.append(bar)
                continue
            self.status.bars_rejected += 1
            logger.warning(
                "market-data bar rejected: it cannot be stored exactly (%s, start %d): %s",
                bar.instrument_id,
                bar.bar_start_ns,
                problem,
            )
        return keep

    def _failed(self, part: str, exc: Exception) -> None:
        self.status.flush_failures += 1
        self.status.last_error = f"{part}: {type(exc).__name__}"
        # a store rejection says what was wrong with the data (never credentials), so it is logged
        detail = f": {str(exc)[:200]}" if isinstance(exc, StoreError) else ""
        logger.warning("market-data flush failed (%s): %s%s", part, type(exc).__name__, detail)
