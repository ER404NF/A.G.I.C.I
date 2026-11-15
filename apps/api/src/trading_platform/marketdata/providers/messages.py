"""Provider stream messages -> canonical events (M4.10-M4.14, M4.19-M4.21, M4.100-M4.101).

Flow for every message, never a field-name-matching shortcut::

    raw JSON object -> provider DTO (validated) -> normalizer -> MarketTrade / MarketQuote /
    MarketBar / control event

Rules:

* unknown ADDITIVE fields are ignored; a missing or malformed REQUIRED field is a ``SCHEMA``
  ``ProviderError`` (the caller quarantines that message and degrades source health);
* a symbol that maps to no instrument is skipped and reported, never guessed;
* the three clocks stay separate: the provider's timestamp becomes ``event_time_ns`` (parsed to
  the exact nanosecond), our receive time ``received_at_ns``, and ``normalized_at_ns`` is taken
  when the canonical object is built;
* prices and sizes are read from the JSON text through ``Decimal(str(...))``-safe paths: a JSON
  number that arrives as a float is converted via its shortest repr, never via float arithmetic.

The field names follow the providers' public documentation as the project understood it; no
live message was ever captured (the fixtures are synthetic).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from trading_platform.marketdata.enums import (
    AdjustmentMode,
    AggregationOrigin,
    BarSettlementState,
    MarketDataQuality,
    SessionKind,
    TradeStatus,
)
from trading_platform.marketdata.models import (
    NS_PER_SECOND,
    InvalidMarketDataError,
    MarketBar,
    MarketQuote,
    MarketTrade,
)
from trading_platform.marketdata.providers.contracts import ProviderEvent
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory
from trading_platform.marketdata.sequence import SequenceResult, SequenceTracker, SequenceVerdict

_RFC3339 = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[Tt](\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?([Zz]|[+-]\d{2}:\d{2})$"
)

InstrumentLookup = Callable[[str], uuid.UUID | None]


def parse_rfc3339_ns(value: object, provider_id: str) -> int:
    """An RFC 3339 timestamp (up to nanosecond precision) as exact epoch nanoseconds."""

    match = _RFC3339.match(str(value))
    if match is None:
        raise ProviderError(provider_id, ProviderErrorCategory.SCHEMA, f"bad timestamp {value!r}")
    year, month, day, hour, minute, second, fraction, zone = match.groups()
    try:
        moment = datetime(
            int(year), int(month), int(day), int(hour), int(minute), int(second), tzinfo=UTC
        )
    except ValueError as exc:
        raise ProviderError(
            provider_id, ProviderErrorCategory.SCHEMA, f"bad timestamp {value!r}"
        ) from exc
    seconds = int(moment.timestamp())
    if zone not in ("Z", "z"):
        sign = 1 if zone[0] == "+" else -1
        seconds -= sign * (int(zone[1:3]) * 3600 + int(zone[4:6]) * 60)
    nanos = int((fraction or "0").ljust(9, "0"))
    return seconds * NS_PER_SECOND + nanos


def _decimal(
    raw: Mapping[str, Any], key: str, provider_id: str, *, optional: bool = False
) -> Decimal | None:
    value = raw.get(key)
    if value is None or value == "":
        if optional:
            return None
        raise ProviderError(provider_id, ProviderErrorCategory.SCHEMA, f"missing field {key!r}")
    if isinstance(value, bool):
        raise ProviderError(provider_id, ProviderErrorCategory.SCHEMA, f"bad number in {key!r}")
    try:
        number = Decimal(repr(value) if isinstance(value, float) else str(value))
    except InvalidOperation as exc:
        raise ProviderError(
            provider_id, ProviderErrorCategory.SCHEMA, f"bad number in {key!r}"
        ) from exc
    if not number.is_finite():
        raise ProviderError(provider_id, ProviderErrorCategory.SCHEMA, f"non-finite {key!r}")
    return number


def _text(
    raw: Mapping[str, Any], key: str, provider_id: str, *, optional: bool = False
) -> str | None:
    value = raw.get(key)
    if value is None or value == "":
        if optional:
            return None
        raise ProviderError(provider_id, ProviderErrorCategory.SCHEMA, f"missing field {key!r}")
    return str(value)


@dataclass(frozen=True)
class NormalizeOutcome:
    events: list[ProviderEvent] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # unmapped symbols / ignored message kinds
    gaps: list[SequenceResult] = field(default_factory=list)


# -- Alpaca -----------------------------------------------------------------------------------
ALPACA = "alpaca"


@dataclass(frozen=True)
class AlpacaTradeMessage:
    symbol: str
    trade_id: str
    exchange: str | None
    price: Decimal
    size: Decimal
    conditions: tuple[str, ...]
    timestamp_ns: int


@dataclass(frozen=True)
class AlpacaQuoteMessage:
    symbol: str
    bid_exchange: str | None
    bid_price: Decimal | None
    bid_size: Decimal | None
    ask_exchange: str | None
    ask_price: Decimal | None
    ask_size: Decimal | None
    conditions: tuple[str, ...]
    timestamp_ns: int


@dataclass(frozen=True)
class AlpacaBarMessage:
    symbol: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    vwap: Decimal | None
    trade_count: int | None
    timestamp_ns: int
    updated: bool  # True for an ``updatedBars`` message


@dataclass(frozen=True)
class AlpacaCorrectionMessage:
    symbol: str
    original_id: str
    corrected_id: str
    corrected_price: Decimal
    corrected_size: Decimal
    exchange: str | None
    conditions: tuple[str, ...]
    timestamp_ns: int


@dataclass(frozen=True)
class AlpacaCancelErrorMessage:
    symbol: str
    trade_id: str
    price: Decimal
    size: Decimal
    action: str  # "C" cancel | "E" error
    timestamp_ns: int


def _conditions(raw: Mapping[str, Any]) -> tuple[str, ...]:
    value = raw.get("c")
    return tuple(str(c) for c in value) if isinstance(value, list) else ()


def parse_alpaca_message(raw: Mapping[str, Any]) -> Any:
    """Validate one stream object into its DTO; control/unhandled kinds return ``None``."""

    kind = raw.get("T")
    if kind == "t":
        return AlpacaTradeMessage(
            symbol=_text(raw, "S", ALPACA) or "",
            trade_id=_text(raw, "i", ALPACA) or "",
            exchange=_text(raw, "x", ALPACA, optional=True),
            price=_decimal(raw, "p", ALPACA) or Decimal(0),
            size=_decimal(raw, "s", ALPACA) or Decimal(0),
            conditions=_conditions(raw),
            timestamp_ns=parse_rfc3339_ns(raw.get("t"), ALPACA),
        )
    if kind == "q":
        return AlpacaQuoteMessage(
            symbol=_text(raw, "S", ALPACA) or "",
            bid_exchange=_text(raw, "bx", ALPACA, optional=True),
            bid_price=_decimal(raw, "bp", ALPACA, optional=True),
            bid_size=_decimal(raw, "bs", ALPACA, optional=True),
            ask_exchange=_text(raw, "ax", ALPACA, optional=True),
            ask_price=_decimal(raw, "ap", ALPACA, optional=True),
            ask_size=_decimal(raw, "as", ALPACA, optional=True),
            conditions=_conditions(raw),
            timestamp_ns=parse_rfc3339_ns(raw.get("t"), ALPACA),
        )
    if kind in ("b", "u", "d"):
        trade_count = raw.get("n")
        return AlpacaBarMessage(
            symbol=_text(raw, "S", ALPACA) or "",
            open=_decimal(raw, "o", ALPACA) or Decimal(0),
            high=_decimal(raw, "h", ALPACA) or Decimal(0),
            low=_decimal(raw, "l", ALPACA) or Decimal(0),
            close=_decimal(raw, "c", ALPACA) or Decimal(0),
            volume=_decimal(raw, "v", ALPACA) or Decimal(0),
            vwap=_decimal(raw, "vw", ALPACA, optional=True),
            trade_count=int(trade_count) if isinstance(trade_count, int) else None,
            timestamp_ns=parse_rfc3339_ns(raw.get("t"), ALPACA),
            updated=kind == "u",
        )
    if kind == "c":
        return AlpacaCorrectionMessage(
            symbol=_text(raw, "S", ALPACA) or "",
            original_id=_text(raw, "oi", ALPACA) or "",
            corrected_id=_text(raw, "ci", ALPACA) or "",
            corrected_price=_decimal(raw, "cp", ALPACA) or Decimal(0),
            corrected_size=_decimal(raw, "cs", ALPACA) or Decimal(0),
            exchange=_text(raw, "x", ALPACA, optional=True),
            conditions=tuple(str(c) for c in raw.get("cc", []) if isinstance(raw.get("cc"), list)),
            timestamp_ns=parse_rfc3339_ns(raw.get("t"), ALPACA),
        )
    if kind == "x":
        action = _text(raw, "a", ALPACA) or ""
        if action not in ("C", "E"):
            raise ProviderError(
                ALPACA, ProviderErrorCategory.SCHEMA, f"unknown cancel action {action!r}"
            )
        return AlpacaCancelErrorMessage(
            symbol=_text(raw, "S", ALPACA) or "",
            trade_id=_text(raw, "i", ALPACA) or "",
            price=_decimal(raw, "p", ALPACA) or Decimal(0),
            size=_decimal(raw, "s", ALPACA) or Decimal(0),
            action=action,
            timestamp_ns=parse_rfc3339_ns(raw.get("t"), ALPACA),
        )
    return None


class AlpacaNormalizer:
    """One instance per connection: it remembers each bar's revision so an ``updatedBar`` (or a
    repeated bar) becomes revision + 1 of the SAME logical bar (M4.12)."""

    def __init__(
        self,
        lookup: InstrumentLookup,
        *,
        feed_id: str = "iex",
        clock_ns: Callable[[], int],
    ) -> None:
        self._lookup = lookup
        self._feed = feed_id
        self._clock = clock_ns
        self._quality = MarketDataQuality.FREE_EXCHANGE_LIMITED
        self._revision: dict[tuple[uuid.UUID, int], int] = {}

    def normalize(self, message: Mapping[str, Any], *, received_at_ns: int) -> NormalizeOutcome:
        outcome = NormalizeOutcome()
        dto = parse_alpaca_message(message)
        if dto is None:
            outcome.skipped.append(f"unhandled message type {message.get('T')!r}")
            return outcome
        instrument_id = self._lookup(dto.symbol)
        if instrument_id is None:
            outcome.skipped.append(f"unmapped symbol {dto.symbol!r}")
            return outcome
        normalized = self._clock()
        try:
            event = self._build(dto, instrument_id, received_at_ns, normalized)
        except InvalidMarketDataError as exc:
            raise ProviderError(ALPACA, ProviderErrorCategory.SCHEMA, str(exc)) from exc
        outcome.events.append(event)
        return outcome

    def _build(
        self, dto: Any, instrument_id: uuid.UUID, received: int, normalized: int
    ) -> ProviderEvent:
        common: dict[str, Any] = {
            "instrument_id": instrument_id,
            "provider_id": ALPACA,
            "feed_id": self._feed,
            "quality": self._quality,
        }
        if isinstance(dto, AlpacaTradeMessage):
            return ProviderEvent(
                trade=MarketTrade(
                    **common,
                    provider_trade_id=dto.trade_id,
                    provider_sequence=None,
                    venue_code=dto.exchange,
                    price=dto.price,
                    size=dto.size,
                    conditions=dto.conditions,
                    event_time_ns=dto.timestamp_ns,
                    received_at_ns=received,
                    normalized_at_ns=normalized,
                    status=TradeStatus.ACTIVE,
                    correction_of_provider_trade_id=None,
                )
            )
        if isinstance(dto, AlpacaCorrectionMessage):
            return ProviderEvent(
                trade=MarketTrade(
                    **common,
                    provider_trade_id=dto.corrected_id,
                    provider_sequence=None,
                    venue_code=dto.exchange,
                    price=dto.corrected_price,
                    size=dto.corrected_size,
                    conditions=dto.conditions,
                    event_time_ns=dto.timestamp_ns,
                    received_at_ns=received,
                    normalized_at_ns=normalized,
                    status=TradeStatus.CORRECTED,
                    correction_of_provider_trade_id=dto.original_id,
                )
            )
        if isinstance(dto, AlpacaCancelErrorMessage):
            return ProviderEvent(
                trade=MarketTrade(
                    **common,
                    provider_trade_id=f"{dto.trade_id}:{dto.action}",
                    provider_sequence=None,
                    venue_code=None,
                    price=dto.price,
                    size=dto.size,
                    conditions=(),
                    event_time_ns=dto.timestamp_ns,
                    received_at_ns=received,
                    normalized_at_ns=normalized,
                    status=TradeStatus.CANCELED if dto.action == "C" else TradeStatus.ERROR,
                    correction_of_provider_trade_id=dto.trade_id,
                )
            )
        if isinstance(dto, AlpacaQuoteMessage):
            return ProviderEvent(
                quote=MarketQuote(
                    **common,
                    bid_price=dto.bid_price,
                    bid_size=dto.bid_size,
                    bid_venue=dto.bid_exchange,
                    ask_price=dto.ask_price,
                    ask_size=dto.ask_size,
                    ask_venue=dto.ask_exchange,
                    conditions=dto.conditions,
                    provider_sequence=None,
                    event_time_ns=dto.timestamp_ns,
                    received_at_ns=received,
                    normalized_at_ns=normalized,
                )
            )
        key = (instrument_id, dto.timestamp_ns)
        revision = self._revision.get(key, 0) + 1
        self._revision[key] = revision
        return ProviderEvent(
            bar=MarketBar(
                **common,
                timeframe_seconds=60,
                bar_start_ns=dto.timestamp_ns,
                bar_end_ns=dto.timestamp_ns + 60 * NS_PER_SECOND,
                open=dto.open,
                high=dto.high,
                low=dto.low,
                close=dto.close,
                volume=dto.volume,
                vwap=dto.vwap,
                trade_count=dto.trade_count,
                adjustment_mode=AdjustmentMode.RAW,
                aggregation_origin=AggregationOrigin.PROVIDER_NATIVE,
                session_kind=SessionKind.UNKNOWN,  # the raw stream is not assumed REGULAR_ONLY
                revision=revision,
                settlement_state=BarSettlementState.PROVISIONAL,
                received_at_ns=received,
                last_observed_at_ns=received,
            )
        )


# -- Coinbase ---------------------------------------------------------------------------------
COINBASE = "coinbase_exchange"


@dataclass(frozen=True)
class CoinbaseMatch:
    product_id: str
    trade_id: str
    sequence: int | None
    price: Decimal
    size: Decimal
    side: str | None
    timestamp_ns: int


@dataclass(frozen=True)
class CoinbaseTicker:
    product_id: str
    sequence: int | None
    best_bid: Decimal | None
    best_bid_size: Decimal | None
    best_ask: Decimal | None
    best_ask_size: Decimal | None
    timestamp_ns: int


@dataclass(frozen=True)
class CoinbaseHeartbeat:
    product_id: str
    sequence: int | None
    last_trade_id: str | None
    timestamp_ns: int | None


def _int_or_none(raw: Mapping[str, Any], key: str) -> int | None:
    value = raw.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def parse_coinbase_message(raw: Mapping[str, Any]) -> Any:
    kind = raw.get("type")
    if kind in ("match", "last_match"):
        return CoinbaseMatch(
            product_id=_text(raw, "product_id", COINBASE) or "",
            trade_id=_text(raw, "trade_id", COINBASE) or "",
            sequence=_int_or_none(raw, "sequence"),
            price=_decimal(raw, "price", COINBASE) or Decimal(0),
            size=_decimal(raw, "size", COINBASE) or Decimal(0),
            side=_text(raw, "side", COINBASE, optional=True),
            timestamp_ns=parse_rfc3339_ns(raw.get("time"), COINBASE),
        )
    if kind == "ticker":
        return CoinbaseTicker(
            product_id=_text(raw, "product_id", COINBASE) or "",
            sequence=_int_or_none(raw, "sequence"),
            best_bid=_decimal(raw, "best_bid", COINBASE, optional=True),
            best_bid_size=_decimal(raw, "best_bid_size", COINBASE, optional=True),
            best_ask=_decimal(raw, "best_ask", COINBASE, optional=True),
            best_ask_size=_decimal(raw, "best_ask_size", COINBASE, optional=True),
            timestamp_ns=parse_rfc3339_ns(raw.get("time"), COINBASE),
        )
    if kind == "heartbeat":
        stamp = raw.get("time")
        return CoinbaseHeartbeat(
            product_id=_text(raw, "product_id", COINBASE) or "",
            sequence=_int_or_none(raw, "sequence"),
            last_trade_id=_text(raw, "last_trade_id", COINBASE, optional=True),
            timestamp_ns=parse_rfc3339_ns(stamp, COINBASE) if stamp else None,
        )
    if kind == "error":
        raise ProviderError(
            COINBASE,
            ProviderErrorCategory.INVALID_REQUEST,
            f"{raw.get('message', 'error')} {raw.get('reason', '')}".strip(),
        )
    return None


def _numeric_id(value: str) -> int | None:
    return int(value) if value.isdecimal() else None


class CoinbaseNormalizer:
    """One instance per connection; owns the trackers. A gap is REPORTED (with the missing range)
    and never hidden; a duplicate / out-of-order message is not applied twice.

    What is tracked, and why (found against the live feed, 2026-11-06). Coinbase's ``sequence`` is
    one counter per product that also counts the order-book events we do not subscribe to, and the
    ticker and match messages do not share its numbering. Read as one contiguous stream it reported
    a "gap" on nearly every message of a healthy connection (525 gaps in 436 events) and discarded
    real matches as "out of order". So:

    * matches are tracked by ``trade_id``, which is contiguous per product: a jump is a real gap
      (trades missed), a repeat or a lower id is a duplicate;
    * a ticker is a snapshot of the best bid and ask, not a fact to replay: only an older ticker is
      dropped (by its own sequence), and a hole between tickers is no data gap;
    * a heartbeat is liveness only."""

    def __init__(self, lookup: InstrumentLookup, *, clock_ns: Callable[[], int]) -> None:
        self._lookup = lookup
        self._clock = clock_ns
        self._trade_ids = SequenceTracker()
        self._tickers = SequenceTracker()
        self._quality = MarketDataQuality.EXCHANGE_PUBLIC_LIVE

    def reset_sequences(self) -> None:
        """Call after a reconnect + resubscribe (a new sequence context)."""

        self._trade_ids.reset()
        self._tickers.reset()

    def normalize(self, message: Mapping[str, Any], *, received_at_ns: int) -> NormalizeOutcome:
        outcome = NormalizeOutcome()
        dto = parse_coinbase_message(message)
        if dto is None:
            outcome.skipped.append(f"unhandled message type {message.get('type')!r}")
            return outcome

        if isinstance(dto, CoinbaseMatch):
            trade_id = _numeric_id(dto.trade_id)
            if trade_id is not None:
                verdict = self._trade_ids.observe(dto.product_id, trade_id)
                if verdict.verdict is SequenceVerdict.GAP:
                    outcome.gaps.append(verdict)
                elif verdict.verdict is SequenceVerdict.DUPLICATE_OR_OUT_OF_ORDER:
                    outcome.skipped.append(
                        f"duplicate/out-of-order {dto.product_id} trade {dto.trade_id}"
                    )
                    return outcome
        elif isinstance(dto, CoinbaseTicker) and dto.sequence is not None:
            if (
                self._tickers.observe(dto.product_id, dto.sequence).verdict
                is SequenceVerdict.DUPLICATE_OR_OUT_OF_ORDER
            ):
                outcome.skipped.append(
                    f"duplicate/out-of-order {dto.product_id} ticker {dto.sequence}"
                )
                return outcome
        if isinstance(dto, CoinbaseHeartbeat):
            outcome.events.append(ProviderEvent(control="heartbeat"))  # liveness only
            return outcome

        instrument_id = self._lookup(dto.product_id)
        if instrument_id is None:
            outcome.skipped.append(f"unmapped product {dto.product_id!r}")
            return outcome
        normalized = self._clock()
        common: dict[str, Any] = {
            "instrument_id": instrument_id,
            "provider_id": COINBASE,
            "feed_id": "ws",
            "quality": self._quality,
        }
        try:
            if isinstance(dto, CoinbaseMatch):
                outcome.events.append(
                    ProviderEvent(
                        trade=MarketTrade(
                            **common,
                            provider_trade_id=dto.trade_id,
                            provider_sequence=dto.sequence,
                            venue_code=None,
                            price=dto.price,
                            size=dto.size,
                            conditions=(dto.side,) if dto.side else (),
                            event_time_ns=dto.timestamp_ns,
                            received_at_ns=received_at_ns,
                            normalized_at_ns=normalized,
                            status=TradeStatus.ACTIVE,
                            correction_of_provider_trade_id=None,
                        )
                    )
                )
            else:
                outcome.events.append(
                    ProviderEvent(
                        quote=MarketQuote(
                            **common,
                            bid_price=dto.best_bid,
                            bid_size=dto.best_bid_size,
                            bid_venue=None,
                            ask_price=dto.best_ask,
                            ask_size=dto.best_ask_size,
                            ask_venue=None,
                            conditions=(),
                            provider_sequence=dto.sequence,
                            event_time_ns=dto.timestamp_ns,
                            received_at_ns=received_at_ns,
                            normalized_at_ns=normalized,
                        )
                    )
                )
        except InvalidMarketDataError as exc:
            raise ProviderError(COINBASE, ProviderErrorCategory.SCHEMA, str(exc)) from exc
        return outcome
