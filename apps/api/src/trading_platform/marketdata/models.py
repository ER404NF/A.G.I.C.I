"""Canonical market-data objects (M4.32-M4.39).

Three clocks stay separate and are never collapsed into one ``timestamp`` (M4.32):
``event_time_ns`` (the exchange/provider's), ``received_at_ns`` (our adapter's wall clock) and
``normalized_at_ns``. All are Unix-epoch NANOSECONDS held as ``int`` (M4.33); money and size are
``Decimal`` (M4.35), never float.

A bar that breaks its OHLC invariants is REJECTED (``InvalidBarError``), never clamped: a
provider sending ``high < close`` is a data-quality event to quarantine, not to repair (M4.39).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Context, Decimal
from uuid import UUID

from trading_platform.marketdata.enums import (
    AdjustmentMode,
    AggregationOrigin,
    BarSettlementState,
    MarketDataQuality,
    SessionKind,
    TradeStatus,
)

NS_PER_SECOND = 1_000_000_000

#: Prices and volumes are stored with 18 decimals (parquet_store ``decimal128(38,18)``).
STORAGE_DECIMALS = 18
_SCALE = Decimal(1).scaleb(-STORAGE_DECIMALS)
_WIDE = Context(prec=60)


def ratio(numerator: Decimal, denominator: Decimal) -> Decimal:
    """A quotient at the storage scale. A volume-weighted average price of real trades is
    usually a repeating decimal (28 digits by default), which the store refuses rather than round
    silently; a DERIVED value is rounded here, once, to the 18 decimals every stored value has."""

    return _WIDE.divide(numerator, denominator).quantize(
        _SCALE, rounding=ROUND_HALF_EVEN, context=_WIDE
    )


SECONDS_PER_DAY = 86_400


class InvalidMarketDataError(ValueError):
    """A canonical object would violate its invariants; quarantine the source record."""


class InvalidBarError(InvalidMarketDataError):
    pass


def _finite(value: Decimal | None, name: str) -> None:
    if value is not None and not value.is_finite():
        raise InvalidMarketDataError(f"{name} must be finite, got {value}")


def _epoch_ns(value: int, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InvalidMarketDataError(f"{name} must be a non-negative integer of nanoseconds")


@dataclass(frozen=True)
class MarketTrade:
    instrument_id: UUID
    provider_id: str
    feed_id: str
    quality: MarketDataQuality
    provider_trade_id: str | None
    provider_sequence: int | None
    venue_code: str | None
    price: Decimal
    size: Decimal
    conditions: tuple[str, ...]
    event_time_ns: int
    received_at_ns: int
    normalized_at_ns: int
    status: TradeStatus
    correction_of_provider_trade_id: str | None

    def __post_init__(self) -> None:
        for name in ("event_time_ns", "received_at_ns", "normalized_at_ns"):
            _epoch_ns(getattr(self, name), name)
        _finite(self.price, "price")
        _finite(self.size, "size")
        if self.price <= 0:
            raise InvalidMarketDataError("trade price must be positive")
        if self.size < 0:
            raise InvalidMarketDataError("trade size must not be negative")


@dataclass(frozen=True)
class MarketQuote:
    instrument_id: UUID
    provider_id: str
    feed_id: str
    quality: MarketDataQuality
    bid_price: Decimal | None
    bid_size: Decimal | None
    bid_venue: str | None
    ask_price: Decimal | None
    ask_size: Decimal | None
    ask_venue: str | None
    conditions: tuple[str, ...]
    provider_sequence: int | None
    event_time_ns: int
    received_at_ns: int
    normalized_at_ns: int

    def __post_init__(self) -> None:
        for name in ("event_time_ns", "received_at_ns", "normalized_at_ns"):
            _epoch_ns(getattr(self, name), name)
        for name in ("bid_price", "bid_size", "ask_price", "ask_size"):
            value = getattr(self, name)
            _finite(value, name)
            if value is not None and value < 0:
                raise InvalidMarketDataError(f"{name} must not be negative")
        # A crossed book is a real, reportable market condition, so it is NOT rejected here.


@dataclass(frozen=True)
class MarketBar:
    instrument_id: UUID
    provider_id: str
    feed_id: str
    quality: MarketDataQuality
    timeframe_seconds: int
    bar_start_ns: int
    bar_end_ns: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    vwap: Decimal | None
    trade_count: int | None
    adjustment_mode: AdjustmentMode
    aggregation_origin: AggregationOrigin
    session_kind: SessionKind
    revision: int
    settlement_state: BarSettlementState
    received_at_ns: int
    last_observed_at_ns: int

    def __post_init__(self) -> None:
        try:
            self._validate()
        except InvalidBarError:
            raise
        except InvalidMarketDataError as exc:  # field-level failures are bar failures too
            raise InvalidBarError(str(exc)) from exc

    def _validate(self) -> None:
        if self.timeframe_seconds <= 0:
            raise InvalidBarError("timeframe_seconds must be positive")
        _epoch_ns(self.bar_start_ns, "bar_start_ns")
        _epoch_ns(self.bar_end_ns, "bar_end_ns")
        _epoch_ns(self.received_at_ns, "received_at_ns")
        _epoch_ns(self.last_observed_at_ns, "last_observed_at_ns")
        for name in ("open", "high", "low", "close", "volume"):
            _finite(getattr(self, name), name)
        _finite(self.vwap, "vwap")
        if not self.bar_start_ns < self.bar_end_ns:
            raise InvalidBarError("bar_start_ns must be before bar_end_ns")
        # Intraday bars have an exact span. Daily-and-longer bars follow session/calendar
        # boundaries (a DST day is 23 or 25 hours), so their span is not pinned here.
        if (
            self.timeframe_seconds < SECONDS_PER_DAY
            and self.bar_end_ns - self.bar_start_ns != self.timeframe_seconds * NS_PER_SECOND
        ):
            raise InvalidBarError("bar span must equal timeframe_seconds")
        if not (self.low <= self.open <= self.high and self.low <= self.close <= self.high):
            raise InvalidBarError("OHLC invariant violated: low <= open/close <= high")
        if self.volume < 0:
            raise InvalidBarError("volume must not be negative")
        if self.revision < 1:
            raise InvalidBarError("revision must be >= 1")
        if self.trade_count is not None and self.trade_count < 0:
            raise InvalidBarError("trade_count must not be negative")

    @property
    def logical_key(self) -> tuple[UUID, str, str, int, int, AdjustmentMode]:
        """Identity of the bar across revisions (M4.12); the session policy is part of the
        series a caller keeps, so it is not stored on the bar itself."""

        return (
            self.instrument_id,
            self.provider_id,
            self.feed_id,
            self.timeframe_seconds,
            self.bar_start_ns,
            self.adjustment_mode,
        )
