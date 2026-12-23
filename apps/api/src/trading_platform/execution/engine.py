"""The demo matching loop (ADR-0101). It runs beside the API.

Each pass does two things. It keeps the live feed subscribed for every instrument that has a
working order or an open position (otherwise a stop loss would only work while a chart is open),
or whose price the order ticket is asking for. Then it lets current quotes fill working orders.
A failing pass is logged and tried again; it fills nothing.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator, Sequence
from datetime import UTC, datetime
from itertools import batched
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.execution.service import PaperService, chart_only
from trading_platform.marketdata.bus import (
    MAX_SUBSCRIPTIONS_PER_REQUEST,
    Channel,
    MarketDataBus,
    SubscriptionResolver,
)
from trading_platform.marketdata.ws_resolver import InstrumentSnapshot, load_instruments

logger = logging.getLogger(__name__)

CLIENT_ID = "demo-trading-engine"
INTERVAL_SECONDS = 1.0
WATCH_SECONDS = 30.0  # how long a price stays wanted after the order ticket last asked
MAX_WATCHED = 5  # the live symbol budget is shared with charts and watchlists

ResolverFactory = Callable[[dict[uuid.UUID, InstrumentSnapshot]], SubscriptionResolver]


def _request(kind: str, instruments: Sequence[uuid.UUID]) -> dict[str, Any]:
    return {
        "type": kind,
        "request_id": CLIENT_ID,
        "subscriptions": [
            {"instrument_id": str(i), "channels": [Channel.QUOTE.value]} for i in instruments
        ],
    }


def _batches(instruments: set[uuid.UUID]) -> Iterator[Sequence[uuid.UUID]]:
    """The bus takes a limited number per request; more than that must not stop the engine."""

    return batched(sorted(instruments, key=str), MAX_SUBSCRIPTIONS_PER_REQUEST, strict=False)


class DemoEngine:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        bus: MarketDataBus,
        resolver_for: ResolverFactory,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._sessions = session_factory
        self._bus = bus
        self._resolver_for = resolver_for
        self._now = now
        self._client = bus.connect(CLIENT_ID)
        self._subscribed: set[uuid.UUID] = set()
        self._monotonic = monotonic
        self._watched: dict[uuid.UUID, float] = {}  # instrument -> when the interest ends

    def watch(self, instrument_id: uuid.UUID) -> None:
        """Someone is looking at this price: keep it streaming for a short while."""

        self._watched.pop(instrument_id, None)
        self._watched[instrument_id] = self._monotonic() + WATCH_SECONDS
        while len(self._watched) > MAX_WATCHED:
            del self._watched[next(iter(self._watched))]  # the one asked for longest ago

    async def run(self, stopping: asyncio.Event) -> None:
        try:
            while not stopping.is_set():
                try:
                    await self.run_once()
                except Exception:
                    logger.exception("demo engine pass failed; nothing was filled")
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stopping.wait(), INTERVAL_SECONDS)
        finally:
            self._bus.disconnect(CLIENT_ID)

    async def run_once(self) -> int:
        async with self._sessions() as session:
            service = PaperService(session)
            now = self._monotonic()
            self._watched = {i: end for i, end in self._watched.items() if end > now}
            wanted = set(await service.active_instruments()) | set(self._watched)
            try:
                await self._follow(session, wanted)
            except Exception:  # quotes that already flow must still trigger stop losses
                logger.exception("demo engine could not follow its prices")
            wallets = await service.wallets_with_working_orders()
            to_roll = await service.wallets_to_roll(self._now())
        self._client.drain()  # the bus queues envelopes for every client; this one reads the table
        for wallet_id in to_roll:
            await self._per_wallet(wallet_id, self._roll_day)
        filled = 0
        for wallet_id in wallets:
            filled += await self._per_wallet(wallet_id, self._evaluate)
        return filled

    async def _per_wallet(
        self, wallet_id: uuid.UUID, step: Callable[[PaperService, uuid.UUID], Awaitable[int]]
    ) -> int:
        """One transaction per wallet: one failure never blocks another."""

        try:
            async with self._sessions() as session:
                result = await step(PaperService(session), wallet_id)
                await session.commit()
                return result
        except Exception:
            logger.exception("demo engine could not process wallet %s", wallet_id)
            return 0

    async def _evaluate(self, service: PaperService, wallet_id: uuid.UUID) -> int:
        return await service.evaluate(wallet_id, self._now())

    async def _roll_day(self, service: PaperService, wallet_id: uuid.UUID) -> int:
        await service.account(await service.wallet(None, wallet_id, lock=True), self._now())
        return 0

    async def _follow(self, session: AsyncSession, wanted: set[uuid.UUID]) -> None:
        added = wanted - self._subscribed
        removed = self._subscribed - wanted
        if removed:
            for batch in _batches(removed):
                self._bus.unsubscribe(CLIENT_ID, _request("unsubscribe", batch))
            self._subscribed -= removed
        for batch in _batches(added):
            snapshots = await load_instruments(session, batch)
            batch = [
                i
                for i in batch
                if i not in snapshots or not chart_only(snapshots[i].context.instrument_type)
            ]
            if not batch:
                continue
            ack = self._bus.subscribe(
                CLIENT_ID,
                _request("subscribe", batch),
                resolver=self._resolver_for(snapshots),
            )
            self._subscribed |= {uuid.UUID(item["instrument_id"]) for item in ack["accepted"]}
