"""What the Coinbase normalizer treats as a gap, a duplicate or an old message.

Found against the live feed (2026-11-06): the product's ``sequence`` counts events we do not
subscribe to, and ticker and match messages do not share it. Treated as one contiguous stream it
made a gap of nearly every message of a healthy connection (525 gaps in 436 events, no reconnect)
and threw real matches away as "out of order". Matches are tracked by ``trade_id`` instead, which
is contiguous per product; a ticker is a snapshot; a heartbeat is liveness."""

from __future__ import annotations

from typing import Any

from tests.fakes.fake_market_ws import fixture
from trading_platform.marketdata.providers.messages import CoinbaseNormalizer

BTC = __import__("uuid").UUID(int=77)


def normalizer() -> CoinbaseNormalizer:
    return CoinbaseNormalizer(lambda p: BTC if p == "BTC-USD" else None, clock_ns=lambda: 1)


def match(trade_id: int, sequence: int, product: str = "BTC-USD") -> dict[str, Any]:
    return dict(
        fixture("coinbase", "match"), trade_id=trade_id, sequence=sequence, product_id=product
    )


def ticker(sequence: int, product: str = "BTC-USD") -> dict[str, Any]:
    return dict(fixture("coinbase", "ticker"), sequence=sequence, product_id=product)


def feed(messages: list[dict[str, Any]]) -> tuple[list[Any], list[Any], list[str]]:
    n = normalizer()
    events: list[Any] = []
    gaps: list[Any] = []
    skipped: list[str] = []
    for message in messages:
        outcome = n.normalize(message, received_at_ns=2)
        events += outcome.events
        gaps += outcome.gaps
        skipped += outcome.skipped
    return events, gaps, skipped


class TestMatchesAreTrackedByTradeId:
    def test_holes_in_the_product_sequence_are_not_gaps_when_the_trades_are_contiguous(
        self,
    ) -> None:
        # the sequence jumps by hundreds (order-book events we do not receive); the trades do not
        messages = [match(10, 5_000), match(11, 5_400), match(12, 5_900), match(13, 6_100)]
        events, gaps, skipped = feed(messages)
        assert len(events) == 4 and gaps == [] and skipped == []

    def test_a_missing_trade_is_a_gap_with_the_missing_trade_ids(self) -> None:
        _, gaps, _ = feed([match(10, 1), match(11, 2), match(15, 3)])
        (gap,) = gaps
        assert (gap.missing_from, gap.missing_to, gap.product_id) == (12, 14, "BTC-USD")

    def test_a_repeated_trade_is_applied_once(self) -> None:
        events, gaps, skipped = feed([match(10, 1), match(11, 2), match(11, 3)])
        assert len(events) == 2 and gaps == []
        assert skipped == ["duplicate/out-of-order BTC-USD trade 11"]

    def test_a_late_trade_after_a_newer_one_is_not_applied_and_the_gap_stays_reported(self) -> None:
        events, gaps, skipped = feed([match(10, 1), match(13, 2), match(12, 3), match(14, 4)])
        assert [e.trade.provider_trade_id for e in events] == ["10", "13", "14"]
        assert len(gaps) == 1 and len(skipped) == 1

    def test_each_product_has_its_own_trade_ids(self) -> None:
        n = normalizer()
        n.normalize(match(10, 1), received_at_ns=2)
        outcome = n.normalize(match(10, 1, product="ETH-USD"), received_at_ns=2)
        assert outcome.gaps == [] and outcome.skipped == ["unmapped product 'ETH-USD'"]

    def test_a_trade_id_that_is_not_a_number_is_applied_and_never_called_a_gap(self) -> None:
        raw = dict(match(10, 1), trade_id="abc-1")
        events, gaps, skipped = feed([raw, dict(raw, trade_id="abc-9")])
        assert len(events) == 2 and gaps == [] and skipped == []

    def test_a_new_connection_starts_the_trade_ids_afresh(self) -> None:
        n = normalizer()
        n.normalize(match(500, 1), received_at_ns=2)
        n.reset_sequences()
        outcome = n.normalize(match(10, 1), received_at_ns=2)  # after the reset it is the first
        assert len(outcome.events) == 1 and outcome.gaps == [] and outcome.skipped == []


class TestTickersAreSnapshots:
    def test_a_ticker_is_never_discarded_because_of_a_match_with_a_higher_sequence(self) -> None:
        events, gaps, skipped = feed([match(10, 900_000), ticker(500), ticker(501)])
        assert len(events) == 3 and gaps == [] and skipped == []

    def test_a_hole_between_tickers_is_not_a_data_gap(self) -> None:
        events, gaps, _ = feed([ticker(100), ticker(250), ticker(900)])
        assert len(events) == 3 and gaps == []

    def test_an_older_ticker_never_replaces_a_newer_one(self) -> None:
        events, _, skipped = feed([ticker(100), ticker(300), ticker(200)])
        assert len(events) == 2
        assert skipped == ["duplicate/out-of-order BTC-USD ticker 200"]

    def test_a_ticker_without_a_sequence_is_applied(self) -> None:
        raw = {k: v for k, v in ticker(1).items() if k != "sequence"}
        events, _, skipped = feed([raw, raw])
        assert len(events) == 2 and skipped == []

    def test_a_new_connection_starts_the_tickers_afresh(self) -> None:
        n = normalizer()
        n.normalize(ticker(9_000), received_at_ns=2)
        n.reset_sequences()
        assert len(n.normalize(ticker(5), received_at_ns=2).events) == 1


class TestHeartbeats:
    def test_a_heartbeat_is_liveness_only_whatever_its_sequence(self) -> None:
        beat = dict(fixture("coinbase", "heartbeat"), sequence=1)
        events, gaps, skipped = feed([match(10, 5_000), beat, beat, match(11, 5_050)])
        assert [e.control for e in events] == [None, "heartbeat", "heartbeat", None]
        assert gaps == [] and skipped == []
