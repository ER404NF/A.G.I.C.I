"""Freshness, market state and connection state (M4.73, M4.74, M4.113, M4.114).

Four things are kept SEPARATE and never collapsed into one green dot: the market state (is the
market open), the connection state (is our link to the provider up), the data freshness (how old
is the last value relative to what to expect) and the data quality (what kind of source it is).
A closed market is not a provider outage, and a missing value is ``None``, never ``0``.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from trading_platform.marketdata.enums import MarketDataQuality
from trading_platform.marketdata.models import NS_PER_SECOND


class DataFreshness(StrEnum):
    LIVE = "LIVE"
    NEAR_LIVE = "NEAR_LIVE"
    DELAYED = "DELAYED"
    REFERENCE_DAILY = "REFERENCE_DAILY"
    STALE = "STALE"
    OFFLINE = "OFFLINE"
    UNKNOWN = "UNKNOWN"


class MarketState(StrEnum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"
    PREMARKET = "PREMARKET"
    AFTERMARKET = "AFTERMARKET"
    HALTED = "HALTED"
    CONTINUOUS = "CONTINUOUS"
    UNKNOWN = "UNKNOWN"


class ConnectionState(StrEnum):
    CONNECTED = "CONNECTED"
    CONNECTING = "CONNECTING"
    RECONNECTING = "RECONNECTING"
    DEGRADED = "DEGRADED"
    DISCONNECTED = "DISCONNECTED"
    AUTH_FAILED = "AUTH_FAILED"
    RATE_LIMITED = "RATE_LIMITED"
    DISABLED = "DISABLED"


_DOWN = frozenset(
    {ConnectionState.DISCONNECTED, ConnectionState.AUTH_FAILED, ConnectionState.DISABLED}
)
_IMPAIRED = frozenset(
    {
        ConnectionState.CONNECTING,
        ConnectionState.RECONNECTING,
        ConnectionState.DEGRADED,
        ConnectionState.RATE_LIMITED,
    }
)
_DELAYED_QUALITIES = frozenset(
    {MarketDataQuality.UNOFFICIAL_PERSONAL, MarketDataQuality.OFFICIAL_DELAYED_MANUAL}
)


@dataclass(frozen=True)
class FreshnessPolicy:
    live_seconds: float = (
        10.0  # an open, connected market is LIVE when the last event is this fresh
    )
    near_live_seconds: float = 120.0
    delayed_seconds: float = 20 * 60.0  # a delayed source is DELAYED while within this age
    reference_daily_seconds: float = 4 * 24 * 3600.0  # covers a weekend of a daily series
    closed_tolerance_seconds: float = 300.0  # a closed market's last value must reach the close


@dataclass(frozen=True)
class FreshnessInput:
    now_ns: int
    last_event_ns: int | None  # None: nothing was ever received (NOT zero)
    quality: MarketDataQuality
    market_state: MarketState
    connection: ConnectionState
    last_session_close_ns: int | None = None  # for a closed market
    streaming_source: bool = True  # False for REST-only / reference series


@dataclass(frozen=True)
class FreshnessResult:
    freshness: DataFreshness
    age_seconds: float | None
    reason: str


def compute_freshness(
    data: FreshnessInput, policy: FreshnessPolicy | None = None
) -> FreshnessResult:
    policy = policy or FreshnessPolicy()
    if data.last_event_ns is None:
        return FreshnessResult(DataFreshness.UNKNOWN, None, "no value has been received")
    age = max(0.0, (data.now_ns - data.last_event_ns) / NS_PER_SECOND)

    if data.quality is MarketDataQuality.OFFICIAL_REFERENCE:
        if age <= policy.reference_daily_seconds:
            return FreshnessResult(DataFreshness.REFERENCE_DAILY, age, "official daily reference")
        return FreshnessResult(DataFreshness.STALE, age, "reference series is overdue")

    if data.streaming_source and data.connection in _DOWN:
        return FreshnessResult(DataFreshness.OFFLINE, age, f"connection {data.connection.value}")

    if data.market_state in (MarketState.CLOSED, MarketState.HALTED):
        # A closed market is NOT an outage: the last value is fine as long as it reaches the
        # last session's close. A missing tail means data was lost before the close.
        close_ns = data.last_session_close_ns
        if close_ns is None:
            return FreshnessResult(DataFreshness.UNKNOWN, age, "market closed; close time unknown")
        tolerance_ns = int(policy.closed_tolerance_seconds * NS_PER_SECOND)
        if data.last_event_ns >= close_ns - tolerance_ns:
            return FreshnessResult(
                DataFreshness.NEAR_LIVE,
                age,
                f"market {data.market_state.value.lower()}; current as of the last session",
            )
        return FreshnessResult(DataFreshness.STALE, age, "the last session's data is incomplete")

    if data.quality in _DELAYED_QUALITIES:
        if age <= policy.delayed_seconds:
            return FreshnessResult(DataFreshness.DELAYED, age, "source is delayed by nature")
        return FreshnessResult(DataFreshness.STALE, age, "delayed source has not updated")

    if data.market_state is MarketState.UNKNOWN and data.last_session_close_ns is None:
        return FreshnessResult(DataFreshness.UNKNOWN, age, "market state is unknown")

    impaired = data.connection in _IMPAIRED
    if age <= policy.live_seconds and not impaired:
        return FreshnessResult(DataFreshness.LIVE, age, "recent event on a healthy connection")
    if age <= policy.near_live_seconds:
        reason = "connection impaired" if impaired else "last event is a little old"
        return FreshnessResult(DataFreshness.NEAR_LIVE, age, reason)
    return FreshnessResult(DataFreshness.STALE, age, "no recent event while the market is trading")


def freshness_label(
    freshness: DataFreshness, provider_label: str, *, last_update: str | None = None
) -> str:
    """The text a badge shows: ``LIVE · IEX``, ``DELAYED · Yahoo``, ``REFERENCE · ECB``,
    ``OFFLINE · last update ...``. There is deliberately no shared "green dot" for all sources."""

    if freshness is DataFreshness.OFFLINE:
        return f"OFFLINE · last update {last_update}" if last_update else "OFFLINE"
    if freshness is DataFreshness.REFERENCE_DAILY:
        return f"REFERENCE · {provider_label}"
    if freshness is DataFreshness.UNKNOWN:
        return "NO DATA"
    if freshness is DataFreshness.STALE:
        suffix = f" · last update {last_update}" if last_update else ""
        return f"STALE · {provider_label}{suffix}"
    if freshness is DataFreshness.NEAR_LIVE:
        return f"NEAR LIVE · {provider_label}"
    return f"{freshness.value} · {provider_label}"
