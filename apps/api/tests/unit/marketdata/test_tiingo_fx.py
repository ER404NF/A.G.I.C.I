"""ADR-0102: Tiingo forex messages, and candles built from quotes."""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from typing import Any

import pytest

from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory
from trading_platform.marketdata.providers.tiingo_fx import (
    TiingoFxNormalizer,
    TiingoFxTransport,
    to_symbol,
    to_ticker,
)
from trading_platform.marketdata.quote_bars import QuoteBarBuilder

PAIR = uuid.uuid4()
NOW = 1_800_000_000_000_000_000


def _normalizer() -> TiingoFxNormalizer:
    return TiingoFxNormalizer({"EUR/USD": PAIR}.get, clock_ns=lambda: NOW)


def _quote(at: str, bid: str, ask: str, ticker: str = "eurusd") -> dict[str, Any]:
    return {
        "service": "fx",
        "messageType": "A",
        "data": ["Q", ticker, at, 1000000, Decimal(bid), Decimal("0"), 2000000, Decimal(ask)],
    }


def test_pair_names_translate_both_ways() -> None:
    assert to_ticker("EUR/USD") == "eurusd" and to_symbol("usdjpy") == "USD/JPY"


def test_a_quote_becomes_bid_and_ask_in_the_documented_positions() -> None:
    outcome = _normalizer().normalize(
        _quote("2027-01-15T08:00:01.250000+00:00", "1.1000", "1.1002"), received_at_ns=NOW
    )
    (event,) = outcome.events
    quote = event.quote
    assert quote is not None and quote.instrument_id == PAIR and quote.provider_id == "tiingo"
    assert (quote.bid_price, quote.ask_price) == (Decimal("1.1000"), Decimal("1.1002"))
    assert (quote.bid_size, quote.ask_size) == (Decimal(1000000), Decimal(2000000))
    assert quote.event_time_ns == 1_800_000_001_250_000_000


def test_heartbeat_info_and_unknown_pairs_produce_no_quote() -> None:
    normalizer = _normalizer()
    beat = normalizer.normalize({"messageType": "H"}, received_at_ns=NOW)
    assert [e.control for e in beat.events] == ["heartbeat"]
    info = normalizer.normalize({"messageType": "I", "data": {}}, received_at_ns=NOW)
    other = normalizer.normalize(
        _quote("2027-01-15T08:00:00+00:00", "1", "2", "gbpusd"), received_at_ns=NOW
    )
    assert not info.events and not other.events and other.skipped


@pytest.mark.parametrize(
    ("message", "category"),
    [
        ({"messageType": "E", "response": {"code": 401}}, ProviderErrorCategory.AUTH),
        ({"messageType": "A", "data": ["Q", "eurusd"]}, ProviderErrorCategory.SCHEMA),
        (_quote("not a time", "1", "2"), ProviderErrorCategory.PARSE),
        (_quote("2027-01-15T08:00:00", "1", "2"), ProviderErrorCategory.PARSE),  # no zone
    ],
)
def test_errors_are_classified_never_swallowed(
    message: dict[str, Any], category: ProviderErrorCategory
) -> None:
    with pytest.raises(ProviderError) as raised:
        _normalizer().normalize(message, received_at_ns=NOW)
    assert raised.value.category is category


async def test_the_subscribe_envelope_and_the_id_used_to_unsubscribe() -> None:
    class Socket:
        sent: list[dict[str, Any]] = []

        async def send(self, text: str) -> None:
            self.sent.append(json.loads(text))

        async def __aiter__(self):  # type: ignore[no-untyped-def]
            yield '{"messageType": "I", "data": {"subscriptionId": 61}}'

        async def close(self) -> None:
            return None

    transport = TiingoFxTransport("tok-123")
    transport._connection = Socket()  # type: ignore[assignment]
    await transport.subscribe(frozenset({"USD/JPY", "EUR/USD"}))
    async for _ in transport.messages():
        pass
    await transport.unsubscribe(frozenset({"EUR/USD"}))
    assert Socket.sent == [
        {
            "eventName": "subscribe",
            "authorization": "tok-123",
            "eventData": {"thresholdLevel": 4, "tickers": ["eurusd", "usdjpy"]},
        },
        {
            "eventName": "unsubscribe",
            "authorization": "tok-123",
            "eventData": {"tickers": ["eurusd"], "subscriptionId": 61},
        },
    ]


def test_candles_follow_the_mid_price_and_claim_no_volume() -> None:
    normalizer, builder = _normalizer(), QuoteBarBuilder()
    bars = []
    for at, bid in (
        ("2027-01-15T08:00:01+00:00", "1.1000"),
        ("2027-01-15T08:00:20+00:00", "1.1010"),
        ("2027-01-15T08:00:40+00:00", "1.0990"),
        ("2027-01-15T08:01:05+00:00", "1.1004"),
        ("2027-01-15T08:00:59+00:00", "9.0000"),  # late: must not rewrite the finished minute
    ):
        outcome = normalizer.normalize(
            _quote(at, bid, str(Decimal(bid) + Decimal("0.0002"))), received_at_ns=NOW
        )
        quote = outcome.events[0].quote
        assert quote is not None
        bars.append(builder.add(quote, now_ns=quote.event_time_ns))
    first = bars[2][-1]
    assert (first.open, first.high, first.low, first.close) == (
        Decimal("1.1001"),
        Decimal("1.1011"),
        Decimal("1.0991"),
        Decimal("1.0991"),
    )
    assert first.volume == 0 and first.trade_count is None and first.vwap is None
    assert first.revision == 3
    assert bars[3][-1].bar_start_ns == first.bar_end_ns and bars[4] == []


def test_a_quote_dated_in_the_future_does_not_silence_the_real_ones() -> None:
    normalizer, builder = _normalizer(), QuoteBarBuilder()
    made = []
    for at in ("2099-01-01T00:00:00+00:00", "2027-01-15T08:00:01+00:00"):
        quote = normalizer.normalize(_quote(at, "1.1", "1.2"), received_at_ns=NOW).events[0].quote
        assert quote is not None
        made.append(builder.add(quote, now_ns=NOW))
    assert made[0] == [] and len(made[1]) == 1
