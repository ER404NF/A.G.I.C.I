"""The delivery statistics, the live envelope and the hub's broadcast (M9.27, M9.39)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from trading_platform.api.user_events import MAX_QUEUED_EVENTS, UserEventHub
from trading_platform.api.ws_envelope import build_market_event_created_envelope
from trading_platform.news.live_events import STATS_WINDOW, LiveStats

WHEN = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)


def envelope(n: int = 1):  # type: ignore[no-untyped-def]
    return build_market_event_created_envelope(
        event_id=f"e{n}",
        event_type="EARNINGS",
        first_observed_at=WHEN,
        persisted_at=WHEN + timedelta(seconds=1),
        instrument_ids=["i1", "i2"],
    )


def test_an_empty_record_says_it_has_measured_nothing() -> None:
    snapshot = LiveStats().snapshot()
    assert (snapshot.count, snapshot.p50_seconds, snapshot.p95_seconds, snapshot.max_seconds) == (
        0,
        None,
        None,
        None,
    )


def test_percentiles_interpolate_between_ranked_values() -> None:
    stats = LiveStats()
    for seconds in (0.1, 0.2, 0.3, 0.4, 0.5):
        stats.record(seconds)
    snapshot = stats.snapshot()
    assert snapshot.count == 5
    assert snapshot.p50_seconds == pytest.approx(0.3)
    assert snapshot.p90_seconds == pytest.approx(0.46)  # 90% of the way from the 4th to the 5th
    assert snapshot.p95_seconds == pytest.approx(0.48)
    assert snapshot.max_seconds == 0.5


def test_one_delivery_is_every_percentile_of_itself() -> None:
    stats = LiveStats()
    stats.record(0.25)
    snapshot = stats.snapshot()
    assert snapshot.p50_seconds == snapshot.p95_seconds == snapshot.max_seconds == 0.25


def test_a_negative_delay_from_a_clock_disagreement_counts_as_zero_not_as_a_minus() -> None:
    stats = LiveStats()
    stats.record(-3.0)
    assert stats.snapshot().max_seconds == 0.0


def test_only_the_most_recent_deliveries_are_kept() -> None:
    stats = LiveStats()
    stats.record(99.0)  # the oldest, to be dropped
    for _ in range(STATS_WINDOW):
        stats.record(0.1)
    snapshot = stats.snapshot()
    assert snapshot.count == STATS_WINDOW and snapshot.max_seconds == 0.1


def test_the_envelope_names_the_event_says_when_it_was_known_and_carries_no_text() -> None:
    message = envelope(7)
    assert message.type == "market_event.created"
    assert message.occurred_at == WHEN + timedelta(seconds=1)
    assert message.payload == {
        "event_id": "e7",
        "event_type": "EARNINGS",
        "first_observed_at": WHEN.isoformat(),
        "persisted_at": (WHEN + timedelta(seconds=1)).isoformat(),
        "instrument_ids": ["i1", "i2"],
    }


def test_a_broadcast_reaches_every_socket_of_every_user_and_counts_them() -> None:
    hub = UserEventHub()
    alice, bob = uuid.uuid4(), uuid.uuid4()
    a1, a2, b1 = hub.subscribe(alice), hub.subscribe(alice), hub.subscribe(bob)
    assert hub.publish_all(envelope()) == 3
    for subscription in (a1, a2, b1):
        assert len(subscription._queue) == 1  # noqa: SLF001
    for subscription in (a1, a2, b1):
        subscription.close()
    assert hub.publish_all(envelope()) == 0  # nobody connected: delivered to no one


async def test_a_broadcast_to_a_socket_that_fell_behind_tells_it_to_resync() -> None:
    hub = UserEventHub()
    subscription = hub.subscribe(uuid.uuid4())
    for n in range(MAX_QUEUED_EVENTS + 1):
        hub.publish_all(envelope(n))
    assert await subscription.next() is None
