"""Deterministic fake market WebSocket (M4.137).

A scripted transport: each CONNECTION follows a list of steps, so a test states exactly what
arrives, when the link drops and when it goes silent. Nothing here sleeps or touches a network.

Scenarios (builders below): normal, disconnect, duplicate, out-of-order, sequence gap, late bar,
correction, flood.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "market_data"


def fixture(provider: str, name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / provider / f"{name}.json").read_text(encoding="utf-8"))


# -- script steps -----------------------------------------------------------------------------
@dataclass(frozen=True)
class Drop:
    """The connection resets."""


@dataclass(frozen=True)
class Silence:
    """The link stays up but nothing (not even a heartbeat) arrives."""


@dataclass(frozen=True)
class EndStream:
    """The provider closes the stream cleanly."""


@dataclass(frozen=True)
class StopManager:
    """Ask the manager under test to stop (ends the scenario)."""


@dataclass
class ConnectionScript:
    steps: list[Any] = field(default_factory=list)
    connect_error: ProviderError | None = None


class FakeTransport:
    def __init__(
        self, script: ConnectionScript, on_stop: Callable[[], None], log: list[str]
    ) -> None:
        self._script = script
        self._on_stop = on_stop
        self._log = log
        self.subscribed: set[str] = set()
        self.closed = False

    async def connect(self) -> None:
        self._log.append("connect")
        if self._script.connect_error is not None:
            raise self._script.connect_error

    async def subscribe(self, symbols: frozenset[str]) -> None:
        self._log.append(f"subscribe:{','.join(sorted(symbols))}")
        self.subscribed |= set(symbols)

    async def unsubscribe(self, symbols: frozenset[str]) -> None:
        self._log.append(f"unsubscribe:{','.join(sorted(symbols))}")
        self.subscribed -= set(symbols)

    async def messages(self) -> AsyncIterator[Mapping[str, Any] | Sequence[Mapping[str, Any]]]:
        for step in self._script.steps:
            await asyncio.sleep(0)
            if isinstance(step, Drop):
                raise ConnectionResetError("scripted drop")
            if isinstance(step, Silence):
                await asyncio.Event().wait()  # never set: the liveness timeout must fire
            if isinstance(step, EndStream):
                return
            if isinstance(step, StopManager):
                self._on_stop()
                return
            yield step

    async def close(self) -> None:
        self.closed = True
        self._log.append("close")


class FakeMarketWS:
    """Hands out one scripted transport per connection attempt."""

    def __init__(self, scripts: Sequence[ConnectionScript]) -> None:
        self._scripts = list(scripts)
        self.log: list[str] = []
        self.transports: list[FakeTransport] = []
        self.stop: Callable[[], None] = lambda: None

    def factory(self) -> FakeTransport:
        if not self._scripts:
            raise AssertionError("the manager opened more connections than the scenario scripted")
        transport = FakeTransport(self._scripts.pop(0), lambda: self.stop(), self.log)
        self.transports.append(transport)
        return transport


def auth_failure() -> ConnectionScript:
    return ConnectionScript(
        connect_error=ProviderError("fake", ProviderErrorCategory.AUTH, "bad key")
    )


def rate_limited(seconds: float) -> ConnectionScript:
    return ConnectionScript(
        connect_error=ProviderError(
            "fake", ProviderErrorCategory.RATE_LIMIT, "429", retry_after_seconds=seconds
        )
    )


# -- coinbase scenario builders ---------------------------------------------------------------
def match(sequence: int, price: str = "64000.23") -> dict[str, Any]:
    return dict(fixture("coinbase", "match"), sequence=sequence, trade_id=sequence, price=price)


def normal(count: int = 3, start: int = 100) -> list[Any]:
    return [match(start + i) for i in range(count)]


def duplicate() -> list[Any]:
    return [match(100), match(101), match(101)]


def out_of_order() -> list[Any]:
    return [match(100), match(101), match(105), match(104), match(106)]


def sequence_gap() -> list[Any]:
    return [match(100), match(101), match(105)]


def flood(count: int = 500) -> list[Any]:
    return [match(1000 + i, price="64000.23") for i in range(count)]


# -- alpaca scenario builders -----------------------------------------------------------------
def late_bar() -> list[Any]:
    return [fixture("alpaca", "bar"), fixture("alpaca", "updated_bar")]


def correction() -> list[Any]:
    return [fixture("alpaca", "trade"), fixture("alpaca", "correction")]


def alpaca_batch() -> list[Any]:
    """Alpaca delivers JSON ARRAYS of messages."""

    return [[fixture("alpaca", "trade"), fixture("alpaca", "quote")]]
