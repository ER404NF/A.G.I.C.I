import pytest

from trading_platform.data_sources.providers.alpaca.websocket import (
    EventDeduplicator,
    SubscriptionState,
    build_subscribe_message,
    is_feed_stale,
    next_reconnect_delay,
)


def test_build_subscribe_message_matches_alpaca_wire_format() -> None:
    message = build_subscribe_message(trades=["AAPL"], quotes=["AMD", "CLDR"], bars=["*"])
    assert message == {
        "action": "subscribe",
        "trades": ["AAPL"],
        "quotes": ["AMD", "CLDR"],
        "bars": ["*"],
    }


def test_build_subscribe_message_omits_empty_channels() -> None:
    message = build_subscribe_message(trades=["AAPL"])
    assert message == {"action": "subscribe", "trades": ["AAPL"]}


def test_subscription_state_replays_all_subscriptions_after_reconnect() -> None:
    state = SubscriptionState()
    state.subscribe(trades=["AAPL"], quotes=["AAPL", "MSFT"])
    state.subscribe(bars=["AAPL"])
    assert state.resubscribe_message() == {
        "action": "subscribe",
        "trades": ["AAPL"],
        "quotes": ["AAPL", "MSFT"],
        "bars": ["AAPL"],
    }


def test_subscription_state_unsubscribe_removes_symbols() -> None:
    state = SubscriptionState()
    state.subscribe(trades=["AAPL", "MSFT"])
    state.unsubscribe(trades=["MSFT"])
    assert state.resubscribe_message() == {"action": "subscribe", "trades": ["AAPL"]}


def test_next_reconnect_delay_follows_m039_schedule_with_zero_jitter() -> None:
    no_jitter = lambda: 0.0  # noqa: E731
    assert next_reconnect_delay(0, jitter=no_jitter) == 0.0
    assert next_reconnect_delay(1, jitter=no_jitter) == 1.0
    assert next_reconnect_delay(2, jitter=no_jitter) == 2.0
    assert next_reconnect_delay(3, jitter=no_jitter) == 4.0
    assert next_reconnect_delay(4, jitter=no_jitter) == 8.0


def test_next_reconnect_delay_holds_at_final_step_beyond_schedule() -> None:
    no_jitter = lambda: 0.0  # noqa: E731
    assert next_reconnect_delay(10, jitter=no_jitter) == 8.0


def test_next_reconnect_delay_rejects_negative_attempt() -> None:
    with pytest.raises(ValueError):
        next_reconnect_delay(-1)


def test_event_deduplicator_flags_repeats_and_admits_new_events() -> None:
    dedup = EventDeduplicator()
    assert dedup.is_duplicate("trade", "AAPL", "t1") is False
    assert dedup.is_duplicate("trade", "AAPL", "t1") is True
    assert dedup.is_duplicate("trade", "AAPL", "t2") is False
    assert dedup.is_duplicate("quote", "AAPL", "t1") is False  # different channel, not a duplicate


def test_event_deduplicator_evicts_oldest_beyond_bound() -> None:
    dedup = EventDeduplicator(max_seen=2)
    dedup.is_duplicate("trade", "AAPL", "t1")
    dedup.is_duplicate("trade", "AAPL", "t2")
    dedup.is_duplicate("trade", "AAPL", "t3")  # evicts t1
    assert dedup.is_duplicate("trade", "AAPL", "t1") is False


def test_is_feed_stale_detects_silence_past_threshold() -> None:
    assert is_feed_stale(last_message_at=0.0, now=61.0, threshold_seconds=60.0) is True
    assert is_feed_stale(last_message_at=0.0, now=30.0, threshold_seconds=60.0) is False


def test_is_feed_stale_is_false_before_any_message_received() -> None:
    assert is_feed_stale(last_message_at=None, now=1000.0, threshold_seconds=60.0) is False
