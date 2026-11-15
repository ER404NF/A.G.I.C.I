import pytest

from trading_platform.data_sources.providers.coinbase.websocket import (
    SequenceGapDetector,
    build_subscribe_message,
)


def test_build_subscribe_message_matches_m0184_example() -> None:
    message = build_subscribe_message(["BTC-USD", "ETH-USD", "ETH-EUR"], ["ticker", "heartbeat"])
    assert message == {
        "type": "subscribe",
        "product_ids": ["BTC-USD", "ETH-USD", "ETH-EUR"],
        "channels": ["ticker", "heartbeat"],
    }


@pytest.mark.parametrize("product_ids,channels", [([], ["ticker"]), (["BTC-USD"], [])])
def test_build_subscribe_message_rejects_empty_lists(
    product_ids: list[str], channels: list[str]
) -> None:
    with pytest.raises(ValueError):
        build_subscribe_message(product_ids, channels)


def test_sequence_gap_detector_reports_ok_for_consecutive_sequences() -> None:
    detector = SequenceGapDetector()
    assert detector.observe("BTC-USD", 100) == "OK"
    assert detector.observe("BTC-USD", 101) == "OK"
    assert detector.observe("BTC-USD", 102) == "OK"


def test_sequence_gap_detector_detects_a_gap() -> None:
    detector = SequenceGapDetector()
    detector.observe("BTC-USD", 100)
    assert detector.observe("BTC-USD", 105) == "GAP"


def test_sequence_gap_detector_flags_duplicate_or_stale_without_moving_backward() -> None:
    detector = SequenceGapDetector()
    detector.observe("BTC-USD", 100)
    detector.observe("BTC-USD", 101)
    assert detector.observe("BTC-USD", 100) == "DUPLICATE_OR_STALE"
    # a later observation must still compare against the real last (101), not the stale replay
    assert detector.observe("BTC-USD", 102) == "OK"


def test_sequence_gap_detector_tracks_products_independently() -> None:
    detector = SequenceGapDetector()
    detector.observe("BTC-USD", 100)
    assert detector.observe("ETH-USD", 1) == "OK"


def test_reset_allows_resuming_from_a_fresh_snapshot() -> None:
    detector = SequenceGapDetector()
    detector.observe("BTC-USD", 100)
    detector.observe("BTC-USD", 105)  # GAP, caller re-fetches a snapshot
    detector.reset("BTC-USD")
    assert detector.observe("BTC-USD", 9999) == "OK"  # no longer compared against 105
