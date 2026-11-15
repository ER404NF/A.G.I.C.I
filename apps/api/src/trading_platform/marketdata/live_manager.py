"""Live stream manager: connection state machine, reconnect and gap recording (M4.18, M4.66-M4.68).

The manager owns ONE provider connection. It knows nothing about a concrete provider or the
network: a ``transport`` (connect / subscribe / messages / close) and a ``normalizer`` are
injected, so the same code is driven by a scripted fake in tests and by a real client later.

Behaviour, in the order it happens::

    connect -> subscribe to the budget's plan -> CONNECTED -> pump messages
      dropped / silent too long -> record where the gap STARTS -> back off (full jitter)
      -> reconnect -> resubscribe the desired set -> record the finished gap (WS_DISCONNECT)
      so the caller can queue a closed-minute reconciliation

* a message that fails schema validation is quarantined and counted; it never stops the stream;
* a sequence gap or a disconnect is REPORTED to the sink, never hidden or back-filled here;
* AUTH / ENTITLEMENT failures stop the manager (retrying cannot help); a 429 backs everyone off;
* time, sleeping and randomness are injected: nothing here really waits in tests.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from trading_platform.marketdata.chunking import backoff_delay
from trading_platform.marketdata.enums import GapReason
from trading_platform.marketdata.freshness import ConnectionState
from trading_platform.marketdata.providers.contracts import ProviderEvent
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory
from trading_platform.marketdata.ratelimit import RateLimitBudget
from trading_platform.marketdata.sequence import SequenceResult
from trading_platform.marketdata.subscriptions import SubscriptionBudget, SubscriptionPlan


class StaleStreamError(ConnectionError):
    """Nothing (not even a heartbeat) arrived within the liveness window."""


class MarketTransport(Protocol):
    async def connect(self) -> None: ...

    async def subscribe(self, symbols: frozenset[str]) -> None: ...

    async def unsubscribe(self, symbols: frozenset[str]) -> None: ...

    def messages(self) -> AsyncIterator[Mapping[str, Any] | Sequence[Mapping[str, Any]]]: ...

    async def close(self) -> None: ...


class Normalizer(Protocol):
    def normalize(self, message: Mapping[str, Any], *, received_at_ns: int) -> Any: ...


@dataclass(frozen=True)
class GapNotice:
    """A period during which events may have been lost."""

    start_ns: int
    end_ns: int | None  # None while still open (a sequence gap awaiting its REST repair)
    reason: GapReason
    detail: str = ""
    symbol: str | None = None  # the provider symbol for a per-product gap; None = whole stream


class LiveSink(Protocol):
    def on_events(self, events: list[ProviderEvent]) -> None: ...

    def on_gap(self, gap: GapNotice) -> None: ...

    def on_state(self, state: ConnectionState) -> None: ...


@dataclass
class ManagerStatus:
    state: ConnectionState = ConnectionState.DISCONNECTED
    reconnects: int = 0
    messages: int = 0
    events: int = 0
    skipped: int = 0
    quarantined: int = 0
    duplicates_or_out_of_order: int = 0
    sequence_gaps: int = 0
    last_message_ns: int | None = None
    last_error: str | None = None
    subscribed: frozenset[str] = frozenset()
    history: list[ConnectionState] = field(default_factory=list)


class LiveManager:
    def __init__(
        self,
        *,
        transport_factory: Callable[[], MarketTransport],
        normalizer: Normalizer,
        budget: SubscriptionBudget,
        sink: LiveSink,
        clock_ns: Callable[[], int],
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rate_limit: RateLimitBudget | None = None,
        stale_after_seconds: float = 30.0,
        max_reconnect_attempts: int = 8,
        rng: Callable[[], float] = random.random,
    ) -> None:
        self._factory = transport_factory
        self._normalizer = normalizer
        self._budget = budget
        self._sink = sink
        self._clock = clock_ns
        self._sleep = sleep
        self._rate_limit = rate_limit
        self._stale_after = stale_after_seconds
        self._max_attempts = max_reconnect_attempts
        self._rng = rng
        self._stopping = False
        self._pump_task: asyncio.Future[None] | None = None
        self._transport: MarketTransport | None = None
        self._open_gap_start: int | None = None
        self._resumed_at: int | None = None  # when the link was re-established after a gap
        self.status = ManagerStatus()

    # -- control -----------------------------------------------------------------------------
    def stop(self) -> None:
        """End the manager, even while it waits on a silent stream."""

        self._stopping = True
        if self._pump_task is not None and not self._pump_task.done():
            self._pump_task.cancel()

    def _set_state(self, state: ConnectionState) -> None:
        if state is not self.status.state:
            self.status.state = state
            self.status.history.append(state)
            self._sink.on_state(state)

    async def apply_plan(self, plan: SubscriptionPlan) -> None:
        """Push a subscription change to the live connection (a minimal diff)."""

        transport = self._transport
        if transport is None or self.status.state is not ConnectionState.CONNECTED:
            return  # the next (re)connect subscribes to the current plan
        if plan.to_unsubscribe:
            await transport.unsubscribe(plan.to_unsubscribe)
        if plan.to_subscribe:
            await transport.subscribe(plan.to_subscribe)
        self._budget.commit(plan)
        self.status.subscribed = plan.streamed

    # -- main loop ---------------------------------------------------------------------------
    async def run(self) -> None:
        attempt = 0
        while not self._stopping:
            self._set_state(
                ConnectionState.CONNECTING if attempt == 0 else ConnectionState.RECONNECTING
            )
            transport = self._factory()
            self._transport = transport
            messages_before = self.status.messages
            try:
                await transport.connect()
                plan = self._budget.plan()
                if plan.streamed:
                    await transport.subscribe(plan.streamed)
                self._budget.commit(plan)
                self.status.subscribed = plan.streamed
                self._set_state(ConnectionState.CONNECTED)
                if attempt:
                    self.status.reconnects += 1
                if self._open_gap_start is not None:
                    self._resumed_at = self._clock()
                reset = getattr(self._normalizer, "reset_sequences", None)
                if callable(reset):
                    reset()  # a new connection is a new sequence context
                self._pump_task = asyncio.ensure_future(self._pump(transport))
                try:
                    await self._pump_task
                except asyncio.CancelledError:
                    if not self._stopping:
                        raise  # the caller cancelled US, not a stop request
                finally:
                    self._pump_task = None
            except ProviderError as exc:
                self.status.last_error = str(exc)
                if not await self._handle_provider_error(exc):
                    return
            except (ConnectionError, TimeoutError, OSError) as exc:
                if not self._stopping:  # a requested stop ends the stream: not an error
                    self.status.last_error = type(exc).__name__
            finally:
                self._transport = None
                self.status.subscribed = frozenset()
                # the budget must resubscribe everything on the next connection
                self._budget.commit(SubscriptionPlan(frozenset(), (), frozenset(), frozenset()))
                await transport.close()

            if self._stopping:
                break
            self._mark_disconnect_start()
            # a connection that carried data was healthy: the next drop starts a fresh backoff.
            # One that dropped at once (a flapping link) keeps growing the delay instead.
            attempt = 1 if self.status.messages > messages_before else attempt + 1
            if attempt > self._max_attempts:
                self._set_state(ConnectionState.DISCONNECTED)
                return
            self._set_state(ConnectionState.RECONNECTING)
            await self._sleep(backoff_delay(attempt, rng=self._rng))
        self._set_state(ConnectionState.DISCONNECTED)

    async def _handle_provider_error(self, exc: ProviderError) -> bool:
        """True to keep trying, False to stop the manager."""

        if exc.category is ProviderErrorCategory.AUTH:
            self._set_state(ConnectionState.AUTH_FAILED)
            return False
        if exc.category is ProviderErrorCategory.ENTITLEMENT:
            self._set_state(ConnectionState.DISABLED)
            return False
        if exc.category is ProviderErrorCategory.RATE_LIMIT:
            self._set_state(ConnectionState.RATE_LIMITED)
            if self._rate_limit is not None and exc.retry_after_seconds:
                self._rate_limit.penalize(exc.retry_after_seconds)
            if exc.retry_after_seconds:
                await self._sleep(exc.retry_after_seconds)
            return True
        if exc.retryable:
            return True
        self._set_state(ConnectionState.DISCONNECTED)  # invalid request / schema: retry is futile
        return False

    def _mark_disconnect_start(self) -> None:
        """A gap starts at the LAST thing we saw (the earliest moment data may be missing)."""

        if self._open_gap_start is None:
            self._open_gap_start = self.status.last_message_ns or self._clock()

    def _finish_disconnect_gap(self) -> None:
        """Close the gap only once the NEW connection has really delivered data: a link that
        reconnects and drops again without a message is one long gap, not several."""

        if self._open_gap_start is not None and self._resumed_at is not None:
            self._sink.on_gap(
                GapNotice(self._open_gap_start, self._resumed_at, GapReason.WS_DISCONNECT)
            )
            self._open_gap_start = None
            self._resumed_at = None

    # -- reading -----------------------------------------------------------------------------
    async def _pump(self, transport: MarketTransport) -> None:
        iterator = transport.messages().__aiter__()
        while not self._stopping:
            try:
                raw = await asyncio.wait_for(iterator.__anext__(), self._stale_after)
            except TimeoutError as exc:
                raise StaleStreamError("no message within the liveness window") from exc
            except StopAsyncIteration as exc:
                raise ConnectionError("stream closed by the provider") from exc
            batch = raw if isinstance(raw, Sequence) and not isinstance(raw, Mapping) else [raw]
            for message in batch:
                self._handle(message)

    def _handle(self, message: Mapping[str, Any]) -> None:
        received = self._clock()
        self._finish_disconnect_gap()
        self.status.messages += 1
        self.status.last_message_ns = received
        try:
            outcome = self._normalizer.normalize(message, received_at_ns=received)
        except ProviderError as exc:
            if exc.category in (ProviderErrorCategory.SCHEMA, ProviderErrorCategory.PARSE):
                self.status.quarantined += 1  # this message only: the stream carries on
                self.status.last_error = str(exc)
                return
            raise
        events = [e for e in outcome.events if e.control != "heartbeat"]
        if events:
            self.status.events += len(events)
            self._sink.on_events(events)
        for skipped in outcome.skipped:
            self.status.skipped += 1
            if "duplicate/out-of-order" in skipped:
                self.status.duplicates_or_out_of_order += 1
        for gap in outcome.gaps:
            self._sequence_gap(gap)

    def _sequence_gap(self, gap: SequenceResult) -> None:
        self.status.sequence_gaps += 1
        now = self._clock()
        self._sink.on_gap(
            GapNotice(
                now,
                None,  # open until a REST repair reconciles it
                GapReason.SEQUENCE_GAP,
                f"{gap.product_id} missing {gap.missing_from}-{gap.missing_to}",
                symbol=gap.product_id,
            )
        )
