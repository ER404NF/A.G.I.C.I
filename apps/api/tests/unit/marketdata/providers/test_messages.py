"""Alpaca / Coinbase message DTOs and normalizers (M4.100-M4.101, M4.138-M4.139).

Fixtures under ``tests/fixtures/market_data`` are synthetic (see the README there).
"""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from trading_platform.marketdata.dedup import affected_bucket_starts, resolve_trades
from trading_platform.marketdata.enums import (
    AggregationOrigin,
    BarSettlementState,
    MarketDataQuality,
    SessionKind,
    TradeStatus,
)
from trading_platform.marketdata.livebars import TickBarBuilder
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory
from trading_platform.marketdata.providers.messages import (
    AlpacaNormalizer,
    CoinbaseNormalizer,
    parse_alpaca_message,
    parse_rfc3339_ns,
)
from trading_platform.marketdata.sequence import SequenceVerdict

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "market_data"
AAPL, BTC = uuid.UUID(int=1), uuid.UUID(int=77)
NOW_NS = 1_800_000_000 * 1_000_000_000


def fixture(provider: str, name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / provider / f"{name}.json").read_text(encoding="utf-8"))


def alpaca() -> AlpacaNormalizer:
    return AlpacaNormalizer(lambda s: AAPL if s == "AAPL" else None, clock_ns=lambda: NOW_NS)


def coinbase() -> CoinbaseNormalizer:
    return CoinbaseNormalizer(lambda p: BTC if p == "BTC-USD" else None, clock_ns=lambda: NOW_NS)


# -- timestamps -------------------------------------------------------------------------------
def test_timestamps_keep_the_exact_nanosecond() -> None:
    base = parse_rfc3339_ns("2026-09-21T14:30:01Z", "p")
    assert parse_rfc3339_ns("2026-09-21T14:30:01.123456789Z", "p") == base + 123_456_789
    assert parse_rfc3339_ns("2026-09-21T14:30:01.5Z", "p") == base + 500_000_000
    assert parse_rfc3339_ns("2026-09-21T16:30:01+02:00", "p") == base  # offsets are honoured


@pytest.mark.parametrize(
    "bad", ["yesterday", "2026-09-21", "2026-13-01T00:00:00Z", 12345, None, "2026-09-21T14:30:01"]
)
def test_bad_timestamps_are_schema_errors(bad: object) -> None:
    with pytest.raises(ProviderError) as caught:
        parse_rfc3339_ns(bad, "p")
    assert caught.value.category is ProviderErrorCategory.SCHEMA


# -- Alpaca -----------------------------------------------------------------------------------
def test_an_alpaca_trade_becomes_a_canonical_trade_with_three_clocks() -> None:
    outcome = alpaca().normalize(fixture("alpaca", "trade"), received_at_ns=NOW_NS - 5)
    (event,) = outcome.events
    trade = event.trade
    assert trade is not None and outcome.skipped == []
    assert (trade.instrument_id, trade.provider_id, trade.feed_id) == (AAPL, "alpaca", "iex")
    assert trade.quality is MarketDataQuality.FREE_EXCHANGE_LIMITED
    assert (trade.price, trade.size, trade.conditions, trade.venue_code) == (
        Decimal("126.55"),
        Decimal(100),
        ("@", "I"),
        "D",
    )
    assert trade.provider_trade_id == "96921" and trade.status is TradeStatus.ACTIVE
    assert trade.event_time_ns % 1_000_000_000 == 123_456_789  # exact nanoseconds
    assert (trade.received_at_ns, trade.normalized_at_ns) == (NOW_NS - 5, NOW_NS)  # separate clocks


def test_an_alpaca_quote_can_be_one_sided_and_a_crossed_book_is_kept() -> None:
    (event,) = alpaca().normalize(fixture("alpaca", "quote"), received_at_ns=NOW_NS).events
    quote = event.quote
    assert quote is not None and (quote.bid_price, quote.ask_price) == (
        Decimal("126.5"),
        Decimal("126.6"),
    )
    one_sided = dict(fixture("alpaca", "quote"), ap=0, **{"as": 0})
    del one_sided["ap"], one_sided["as"], one_sided["ax"]
    (side,) = alpaca().normalize(one_sided, received_at_ns=NOW_NS).events
    assert side.quote is not None and side.quote.ask_price is None  # missing is None, not 0


def test_an_updated_bar_is_the_next_revision_of_the_same_logical_bar() -> None:
    normalizer = alpaca()
    (first,) = normalizer.normalize(fixture("alpaca", "bar"), received_at_ns=NOW_NS).events
    (second,) = normalizer.normalize(
        fixture("alpaca", "updated_bar"), received_at_ns=NOW_NS + 30
    ).events
    a, b = first.bar, second.bar
    assert a is not None and b is not None
    assert a.logical_key == b.logical_key  # 16:49-style scenario: same key ...
    assert (a.revision, b.revision) == (1, 2)  # ... revision increments ...
    assert (a.close, b.close, a.volume, b.volume) == (
        Decimal("126.6"),
        Decimal("126.7"),
        Decimal(5210),
        Decimal(5310),
    )
    assert (
        a.session_kind is SessionKind.UNKNOWN
        and a.aggregation_origin is AggregationOrigin.PROVIDER_NATIVE
    )
    assert (
        a.settlement_state is BarSettlementState.PROVISIONAL
        and a.bar_end_ns - a.bar_start_ns == 60 * 10**9
    )


def test_a_correction_and_a_cancel_rebuild_the_affected_bar() -> None:
    normalizer = alpaca()
    original = (
        normalizer.normalize(fixture("alpaca", "trade"), received_at_ns=NOW_NS).events[0].trade
    )
    correction = (
        normalizer.normalize(fixture("alpaca", "correction"), received_at_ns=NOW_NS).events[0].trade
    )
    cancel = (
        normalizer.normalize(fixture("alpaca", "cancel"), received_at_ns=NOW_NS).events[0].trade
    )
    assert original and correction and cancel
    assert (
        correction.status is TradeStatus.CORRECTED
        and correction.correction_of_provider_trade_id == "96921"
    )
    assert (correction.provider_trade_id, correction.price) == ("96922", Decimal("126.57"))
    assert (
        cancel.status is TradeStatus.CANCELED and cancel.correction_of_provider_trade_id == "96921"
    )

    corrected = resolve_trades([original, correction])
    assert [t.price for t in corrected.trades] == [Decimal("126.57")]  # the original is replaced
    cancelled = resolve_trades([original, cancel])
    assert cancelled.trades == []
    assert affected_bucket_starts(cancelled.affected_event_ns, 60)  # a bar needs rebuilding

    builder = TickBarBuilder(AAPL)
    builder.add(original, now_ns=NOW_NS)
    (rebuilt,) = builder.add(correction, now_ns=NOW_NS)
    assert rebuilt.close == Decimal("126.57") and rebuilt.trade_count == 1 and rebuilt.revision == 2


def test_an_error_cancel_is_distinct_from_a_cancel() -> None:
    error = dict(fixture("alpaca", "cancel"), a="E")
    trade = alpaca().normalize(error, received_at_ns=NOW_NS).events[0].trade
    assert trade is not None and trade.status is TradeStatus.ERROR
    with pytest.raises(ProviderError):
        alpaca().normalize(dict(fixture("alpaca", "cancel"), a="Z"), received_at_ns=NOW_NS)


def test_unknown_symbols_and_message_kinds_are_skipped_not_guessed() -> None:
    other = dict(fixture("alpaca", "trade"), S="ZZZZ")
    outcome = alpaca().normalize(other, received_at_ns=NOW_NS)
    assert outcome.events == [] and "unmapped symbol 'ZZZZ'" in outcome.skipped[0]
    status = {"T": "s", "S": "AAPL", "sc": "T", "t": "2026-09-21T14:30:00Z"}
    assert (
        "unhandled message type 's'" in alpaca().normalize(status, received_at_ns=NOW_NS).skipped[0]
    )
    assert parse_alpaca_message({"T": "success", "msg": "connected"}) is None


def test_schema_changes_are_schema_errors_not_silent_partial_data() -> None:
    for broken in (
        {k: v for k, v in fixture("alpaca", "trade").items() if k != "p"},  # required field gone
        dict(fixture("alpaca", "trade"), p="not-a-number"),
        dict(fixture("alpaca", "trade"), p=True),
        dict(fixture("alpaca", "trade"), t="soon"),
        dict(fixture("alpaca", "trade"), p="NaN"),
    ):
        with pytest.raises(ProviderError) as caught:
            alpaca().normalize(broken, received_at_ns=NOW_NS)
        assert caught.value.category is ProviderErrorCategory.SCHEMA and not caught.value.retryable


def test_a_value_that_breaks_a_canonical_invariant_is_quarantined_as_a_schema_error() -> None:
    bad_bar = dict(fixture("alpaca", "bar"), h=100.0)  # high below open/close
    with pytest.raises(ProviderError) as caught:
        alpaca().normalize(bad_bar, received_at_ns=NOW_NS)
    assert caught.value.category is ProviderErrorCategory.SCHEMA
    with pytest.raises(ProviderError):
        alpaca().normalize(dict(fixture("alpaca", "trade"), p=-1), received_at_ns=NOW_NS)


def test_additive_provider_fields_are_ignored() -> None:
    message = dict(fixture("alpaca", "trade"), brand_new_field={"nested": [1, 2, 3]})
    assert alpaca().normalize(message, received_at_ns=NOW_NS).events[0].trade is not None


def test_float_prices_do_not_pick_up_binary_noise() -> None:
    trade = (
        alpaca()
        .normalize(dict(fixture("alpaca", "trade"), p=0.1), received_at_ns=NOW_NS)
        .events[0]
        .trade
    )
    assert trade is not None and trade.price == Decimal("0.1")  # not 0.1000000000000000055...


# -- Coinbase ---------------------------------------------------------------------------------
def test_a_coinbase_match_is_a_trade_with_its_sequence() -> None:
    outcome = coinbase().normalize(fixture("coinbase", "match"), received_at_ns=NOW_NS - 1)
    trade = outcome.events[0].trade
    assert trade is not None
    assert (trade.price, trade.size, trade.provider_trade_id, trade.provider_sequence) == (
        Decimal("64000.23"),
        Decimal("0.00523512"),
        "10",
        50,
    )
    assert trade.quality is MarketDataQuality.EXCHANGE_PUBLIC_LIVE and trade.conditions == ("sell",)
    assert trade.event_time_ns % 1_000_000_000 == 28_459_000  # microsecond source, exact ns


def test_a_coinbase_ticker_is_a_quote_and_a_heartbeat_is_liveness_only() -> None:
    normalizer = coinbase()
    hb = normalizer.normalize(fixture("coinbase", "heartbeat"), received_at_ns=NOW_NS)
    assert [e.control for e in hb.events] == ["heartbeat"] and hb.events[0].trade is None
    quote = (
        normalizer.normalize(fixture("coinbase", "ticker"), received_at_ns=NOW_NS).events[0].quote
    )
    assert quote is not None and (quote.bid_price, quote.ask_price) == (
        Decimal("64000.10"),
        Decimal("64000.30"),
    )
    assert quote.provider_sequence == 91


def test_sequences_100_101_105_report_the_gap_102_to_104() -> None:
    normalizer = coinbase()
    sequences = []
    for number in (100, 101, 105):
        outcome = normalizer.normalize(
            dict(fixture("coinbase", "match"), sequence=number, trade_id=number),
            received_at_ns=NOW_NS,
        )
        sequences.extend(outcome.gaps)
        assert len(outcome.events) == 1  # the message after a gap is still applied
    (gap,) = sequences
    assert gap.verdict is SequenceVerdict.GAP and (gap.missing_from, gap.missing_to) == (102, 104)


def test_a_late_104_after_105_is_out_of_order_and_corrupts_nothing() -> None:
    normalizer = coinbase()
    for number in (100, 101, 105):
        normalizer.normalize(
            dict(fixture("coinbase", "match"), sequence=number, trade_id=number),
            received_at_ns=NOW_NS,
        )
    late = normalizer.normalize(
        dict(fixture("coinbase", "match"), sequence=104, trade_id=104), received_at_ns=NOW_NS
    )
    assert late.events == [] and "out-of-order" in late.skipped[0]
    duplicate = normalizer.normalize(
        dict(fixture("coinbase", "match"), sequence=105, trade_id=105), received_at_ns=NOW_NS
    )
    assert duplicate.events == []
    assert normalizer.normalize(
        dict(fixture("coinbase", "match"), sequence=106, trade_id=106), received_at_ns=NOW_NS
    ).events


def test_a_reconnect_starts_a_new_sequence_context() -> None:
    normalizer = coinbase()
    normalizer.normalize(dict(fixture("coinbase", "match"), sequence=500), received_at_ns=NOW_NS)
    normalizer.reset_sequences()
    fresh = normalizer.normalize(
        dict(fixture("coinbase", "match"), sequence=7), received_at_ns=NOW_NS
    )
    assert len(fresh.events) == 1 and fresh.gaps == []


def test_coinbase_errors_and_schema_problems() -> None:
    with pytest.raises(ProviderError) as caught:
        coinbase().normalize(
            {"type": "error", "message": "Failed to subscribe", "reason": "bad product"},
            received_at_ns=NOW_NS,
        )
    assert (
        caught.value.category is ProviderErrorCategory.INVALID_REQUEST
        and not caught.value.retryable
    )
    with pytest.raises(ProviderError) as schema:
        coinbase().normalize(
            {k: v for k, v in fixture("coinbase", "match").items() if k != "price"},
            received_at_ns=NOW_NS,
        )
    assert schema.value.category is ProviderErrorCategory.SCHEMA
    unmapped = coinbase().normalize(
        dict(fixture("coinbase", "match"), product_id="DOGE-USD"), received_at_ns=NOW_NS
    )
    assert unmapped.events == [] and "unmapped product" in unmapped.skipped[0]
    assert (
        "unhandled"
        in coinbase().normalize({"type": "subscriptions"}, received_at_ns=NOW_NS).skipped[0]
    )
