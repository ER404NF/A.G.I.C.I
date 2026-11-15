"""Adapter protocol, requests/results and capabilities (M4.91, M4.92).

Everything crossing this boundary is canonical (``MarketBar`` ...). A provider's own message
classes stay inside its adapter (M4.100).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from trading_platform.marketdata.enums import AdjustmentMode, MarketDataQuality
from trading_platform.marketdata.models import MarketBar, MarketQuote, MarketTrade
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory


@dataclass(frozen=True)
class ProviderMarketCapabilities:
    historical_bar_timeframes: frozenset[int]
    realtime_channels: frozenset[str]
    latest_snapshot: bool
    trades: bool
    quotes: bool
    corporate_actions: bool
    reference_series: bool
    max_live_symbols: int | None
    historical_lookback: str | None
    quality: MarketDataQuality


@dataclass(frozen=True)
class BarFetchRequest:
    instrument_id: uuid.UUID
    provider_symbol: str
    timeframe_seconds: int
    start_ns: int  # inclusive
    end_ns: int  # exclusive
    adjustment_mode: AdjustmentMode = AdjustmentMode.RAW


@dataclass(frozen=True)
class RawResponse:
    """One provider answer exactly as received (M4.54, M4.62; CLOSEOUT 04-08). ``request`` holds the
    method, path and query parameters, never a header or a credential."""

    request: Mapping[str, str]
    status: int
    body: bytes


@dataclass(frozen=True)
class BarFetchResult:
    bars: Sequence[MarketBar]
    request_count: int = 1
    warnings: Sequence[str] = ()
    # the answers this result was parsed from, for the raw artifact store; empty when an adapter
    # does not keep them
    raw: Sequence[RawResponse] = ()
    # True when the provider signalled more data than one response holds (paged by the caller)
    truncated: bool = False


@dataclass(frozen=True)
class LatestRequest:
    instrument_id: uuid.UUID
    provider_symbol: str


@dataclass(frozen=True)
class LatestResult:
    quote: MarketQuote | None = None
    trade: MarketTrade | None = None
    bar: MarketBar | None = None


@dataclass(frozen=True)
class SubscriptionSet:
    provider_symbols: frozenset[str]
    channels: frozenset[str] = frozenset({"trades"})


@dataclass(frozen=True)
class ProviderEvent:
    """One normalized stream event; exactly one payload is set."""

    trade: MarketTrade | None = None
    quote: MarketQuote | None = None
    bar: MarketBar | None = None
    control: str | None = None  # e.g. "subscribed", "reconnected", "heartbeat"


@dataclass(frozen=True)
class ProviderHealth:
    ok: bool
    detail: str = ""
    checked_at_ns: int = 0
    warnings: tuple[str, ...] = field(default_factory=tuple)


@runtime_checkable
class MarketDataProvider(Protocol):
    provider_id: str
    capabilities: ProviderMarketCapabilities

    async def fetch_bars(self, request: BarFetchRequest) -> BarFetchResult: ...

    async def fetch_latest(self, request: LatestRequest) -> LatestResult: ...

    def stream(self, subscriptions: SubscriptionSet) -> AsyncIterator[ProviderEvent]: ...

    async def health(self) -> ProviderHealth: ...


def assert_bar_request_supported(
    provider_id: str, capabilities: ProviderMarketCapabilities, request: BarFetchRequest
) -> None:
    """Reject what the provider cannot serve BEFORE calling it: an unsupported timeframe is a
    caller bug (INVALID_REQUEST, never retried), not a transient failure."""

    if request.timeframe_seconds not in capabilities.historical_bar_timeframes:
        raise ProviderError(
            provider_id,
            ProviderErrorCategory.INVALID_REQUEST,
            f"unsupported timeframe {request.timeframe_seconds}s",
        )
    if not request.start_ns < request.end_ns:
        raise ProviderError(
            provider_id, ProviderErrorCategory.INVALID_REQUEST, "empty or reversed time range"
        )
