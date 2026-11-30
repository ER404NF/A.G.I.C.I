"""Differential tests: the Rust backfill planning against the Python module (ADR-0094).

Whenever Rust answers, it must equal Python exactly; when it steps aside (None) Python decides. The
idempotency key is compared byte for byte: if it differed, one request would become two jobs.
Skipped without the extension.
"""

from __future__ import annotations

import dataclasses
import json
import random
import uuid

import pytest

from trading_platform.marketdata.backfill import (
    BackfillRequest,
    clamp_to_provider,
    coalesce_requests,
    merge_intervals,
    missing_intervals,
    subtract_intervals,
)
from trading_platform.marketdata.providers.limits import SOURCE_LIMITS

native = pytest.importorskip("agici_native")

INSTRUMENTS = [uuid.UUID(int=n * 7919) for n in range(1, 4)]
PROVIDERS = ["alpaca", "coinbase_exchange", "café", 'q"\\', "x\U0001f600", ""]
FEEDS = ["iex", "public_rest", "ü\n\t\x07", "a/b"]


def intervals(rng: random.Random, count: int, span: int = 60) -> list[tuple[int, int]]:
    out = []
    for _ in range(count):
        a = rng.randint(0, span)
        out.append((a, a + rng.choice([-3, 0, 1, 2, 5, 12, 40])))  # includes empty and inverted
    return out


def test_interval_arithmetic_matches_python() -> None:
    rng = random.Random(1)
    for _ in range(20_000):
        covered, gaps = intervals(rng, rng.randint(0, 6)), intervals(rng, rng.randint(0, 4))
        a = rng.randint(0, 60)
        window = (a, a + rng.randint(-2, 70))
        assert native.backfill_merge(covered) == merge_intervals(covered), covered
        assert native.backfill_subtract(window, covered) == subtract_intervals(window, covered)
        assert native.backfill_missing(window, covered, gaps) == missing_intervals(
            window, covered, gaps
        ), (window, covered, gaps)


def payload(rng: random.Random, **override: object) -> dict[str, object]:
    start = rng.randint(0, 10**12)
    data: dict[str, object] = {
        "instrument_id": str(rng.choice(INSTRUMENTS)),
        "provider_id": rng.choice(PROVIDERS),
        "feed_id": rng.choice(FEEDS),
        "timeframe_seconds": rng.choice([60, 300, 3600, 86400]),
        "start_ns": start,
        "end_ns": start + rng.randint(1, 10**9),
        "adjustment_mode": rng.choice(["RAW", "SPLIT_ADJUSTED", "DERIVED_CUSTOM"]),
        "session_policy": rng.choice(["ALL_PROVIDER", "REGULAR_ONLY", "CONTINUOUS"]),
    }
    if rng.random() < 0.2:
        del data["adjustment_mode"]
    if rng.random() < 0.2:
        del data["session_policy"]
    data.update(override)
    return data


def test_the_idempotency_key_is_byte_identical() -> None:
    rng = random.Random(2)
    for _ in range(5_000):
        data = payload(rng)
        request = BackfillRequest.from_payload(data)
        mine = native.backfill_request(json.dumps(data))
        assert mine is not None, data
        assert mine[1] == request.idempotency_key(), data
        canonical = json.dumps(request.payload(), sort_keys=True, separators=(",", ":"))
        assert mine[0] == canonical


def test_payloads_outside_the_grammar_step_aside_or_agree() -> None:
    rng = random.Random(3)
    odd = [
        {"timeframe_seconds": 60.0}, {"timeframe_seconds": "60"}, {"start_ns": True},
        {"instrument_id": "{" + str(INSTRUMENTS[0]) + "}"}, {"instrument_id": INSTRUMENTS[0].hex},
        {"instrument_id": str(INSTRUMENTS[0]).upper()}, {"adjustment_mode": "NOPE"},
        {"session_policy": 3}, {"provider_id": 5}, {"end_ns": 0}, {"timeframe_seconds": 0},
        {"start_ns": "12", "end_ns": "13"}, {"start_ns": 10**30},
    ]  # fmt: skip
    for change in odd:
        data = payload(rng, **change)
        mine = native.backfill_request(json.dumps(data))
        try:
            expected = BackfillRequest.from_payload(data).idempotency_key()
        except (ValueError, TypeError):
            expected = None
        if mine is not None:
            assert mine[1] == expected, change


def test_coalescing_matches_python() -> None:
    rng = random.Random(4)
    for _ in range(2_000):
        base = [payload(rng, start_ns=0, end_ns=1) for _ in range(rng.randint(1, 4))]
        batch = []
        for _ in range(rng.randint(1, 8)):
            data = dict(rng.choice(base))
            start = rng.randint(0, 50)
            data["start_ns"], data["end_ns"] = start, start + rng.randint(1, 30)
            batch.append(data)
        expected = [
            json.dumps(r.payload(), sort_keys=True, separators=(",", ":"))
            for r in coalesce_requests(BackfillRequest.from_payload(d) for d in batch)
        ]
        mine = native.backfill_coalesce([json.dumps(d) for d in batch])
        assert mine == expected, batch


def test_clamping_matches_python() -> None:
    rng = random.Random(5)
    now = 1_800_000_000 * 10**9
    limit_sets = [None, *SOURCE_LIMITS.values()]
    for _ in range(300):
        limit_sets.append(
            dataclasses.replace(
                SOURCE_LIMITS["alpaca"],
                recent_history_restriction_minutes=rng.choice([None, 0, 15, 90]),
                intraday_history_days=rng.choice([None, 0, 7, 60]),
                history_start=rng.choice([None, "", "2016-01-01", "2024-02-29", "1999-12-31"]),
            )
        )
    for limits in limit_sets * 5:
        start = now - rng.randint(0, 400) * 86_400 * 10**9 - rng.randint(0, 10**9)
        end = start + rng.choice([1, 10**9, 3600 * 10**9, 90 * 86_400 * 10**9])
        end = min(end, now + rng.choice([0, 600 * 10**9]))
        tf = rng.choice([60, 3600, 86400])
        expected = clamp_to_provider((start, end), tf, limits, now)
        mine = native.backfill_clamp(
            start,
            end,
            tf,
            limits is not None,
            getattr(limits, "recent_history_restriction_minutes", None),
            getattr(limits, "intraday_history_days", None),
            getattr(limits, "history_start", None),
            now,
        )
        assert mine is not None, limits
        assert (mine[0], tuple(mine[1])) == (expected.interval, expected.notes), (
            limits,
            start,
            end,
        )
