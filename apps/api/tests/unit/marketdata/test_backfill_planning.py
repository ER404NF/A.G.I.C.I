"""Backfill planning is pure: missing ranges, coalescing, limits, idempotency (M4.82-4.84)."""

from __future__ import annotations

import pytest

from tests.unit.marketdata.test_canonical_models import INSTRUMENT, MIN, T0
from trading_platform.marketdata.backfill import (
    BackfillRequest,
    clamp_to_provider,
    coalesce_requests,
    merge_intervals,
    missing_intervals,
    subtract_intervals,
)
from trading_platform.marketdata.enums import AdjustmentMode, SessionPolicy
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.providers.limits import (
    ALPACA_BASIC_IEX,
    COINBASE_EXCHANGE_PUBLIC,
    YAHOO_YFINANCE,
)

DAY = 86_400 * NS_PER_SECOND


def request(start: int, end: int, **kw: object) -> BackfillRequest:
    base: dict[str, object] = {
        "instrument_id": INSTRUMENT,
        "provider_id": "alpaca",
        "feed_id": "iex",
        "timeframe_seconds": 60,
        "start_ns": start,
        "end_ns": end,
    }
    base.update(kw)
    return BackfillRequest(**base)  # type: ignore[arg-type]


def test_merge_joins_overlapping_and_touching_half_open_intervals() -> None:
    assert merge_intervals([(5, 9), (0, 3), (3, 4), (8, 12)]) == [(0, 4), (5, 12)]
    assert merge_intervals([(4, 4)]) == []  # empty intervals vanish


def test_subtract_returns_only_what_is_not_covered() -> None:
    assert subtract_intervals((0, 100), [(10, 20), (50, 60)]) == [(0, 10), (20, 50), (60, 100)]
    assert subtract_intervals((0, 100), [(0, 100)]) == []
    assert subtract_intervals((10, 20), [(0, 5), (30, 40)]) == [(10, 20)]
    assert subtract_intervals((10, 20), [(0, 15)]) == [(15, 20)]


def test_missing_is_uncovered_time_plus_known_gaps_inside_the_window() -> None:
    assert missing_intervals((0, 100), [(0, 100)]) == []  # fully covered, nothing to do
    assert missing_intervals((0, 100), [(0, 100)], [(40, 50)]) == [(40, 50)]  # a gap inside
    assert missing_intervals((0, 100), [(0, 30)], [(20, 40)]) == [(20, 100)]  # gap + uncovered
    assert missing_intervals((10, 20), [], [(0, 100)]) == [(10, 20)]  # clipped to the window


def test_overlapping_requests_of_one_series_coalesce() -> None:
    merged = coalesce_requests([request(0, 3 * DAY), request(2 * DAY, 4 * DAY)])
    assert [(r.start_ns, r.end_ns) for r in merged] == [(0, 4 * DAY)]
    disjoint = coalesce_requests([request(0, DAY), request(2 * DAY, 3 * DAY)])
    assert len(disjoint) == 2


@pytest.mark.parametrize(
    "other",
    [
        {"provider_id": "coinbase_exchange"},
        {"feed_id": "sip"},
        {"timeframe_seconds": 300},
        {"adjustment_mode": AdjustmentMode.SPLIT_ADJUSTED},
        {"session_policy": SessionPolicy.REGULAR_ONLY},
        {"instrument_id": __import__("uuid").UUID(int=99)},
    ],
)
def test_requests_never_coalesce_across_series_semantics(other: dict[str, object]) -> None:
    assert len(coalesce_requests([request(0, 2 * DAY), request(DAY, 3 * DAY, **other)])) == 2


def test_the_idempotency_key_depends_on_every_semantic_field() -> None:
    base = request(0, DAY)
    assert base.idempotency_key() == request(0, DAY).idempotency_key()
    variants = [
        request(1, DAY),
        request(0, DAY + 1),
        request(0, DAY, feed_id="sip"),
        request(0, DAY, provider_id="coinbase_exchange"),
        request(0, DAY, timeframe_seconds=300),
        request(0, DAY, adjustment_mode=AdjustmentMode.SPLIT_ADJUSTED),
        request(0, DAY, session_policy=SessionPolicy.EXTENDED),
    ]
    keys = {v.idempotency_key() for v in variants} | {base.idempotency_key()}
    assert len(keys) == len(variants) + 1


def test_the_payload_round_trips_and_bad_payloads_are_rejected() -> None:
    original = request(T0, T0 + 10 * MIN)
    assert BackfillRequest.from_payload(original.payload()) == original
    for broken in (
        {},
        {**original.payload(), "start_ns": "x"},
        {**original.payload(), "end_ns": 0},
    ):
        with pytest.raises(ValueError):
            BackfillRequest.from_payload(broken)
    with pytest.raises(ValueError):
        request(10, 10)


def test_the_newest_window_is_withheld_not_fetched() -> None:
    now = T0  # November 2023
    clamped = clamp_to_provider((now - DAY, now), 60, ALPACA_BASIC_IEX, now)
    assert clamped.interval == (now - DAY, now - 15 * 60 * NS_PER_SECOND)
    assert clamped.notes
    inside = clamp_to_provider((now - 60 * NS_PER_SECOND, now), 60, ALPACA_BASIC_IEX, now)
    assert inside.interval is None  # entirely in the restricted window: it waits


def test_yfinance_intraday_history_is_limited_to_60_days_but_daily_is_not() -> None:
    now = 3_000 * DAY
    intraday = clamp_to_provider((now - 90 * DAY, now - DAY), 60, YAHOO_YFINANCE, now)
    assert intraday.interval == (now - 60 * DAY, now - DAY)
    daily = clamp_to_provider((now - 90 * DAY, now - DAY), 86_400, YAHOO_YFINANCE, now)
    assert daily.interval == (now - 90 * DAY, now - DAY) and not daily.notes


def test_alpaca_has_no_history_before_2016_and_coinbase_has_no_restrictions() -> None:
    now = 3_000 * DAY  # 1970 + ~8.2 years: everything requested is before 2016
    assert clamp_to_provider((0, DAY), 60, ALPACA_BASIC_IEX, now).interval is None
    assert clamp_to_provider((0, DAY), 60, COINBASE_EXCHANGE_PUBLIC, now).interval == (0, DAY)
    assert clamp_to_provider((0, DAY), 60, None, now).interval == (0, DAY)
