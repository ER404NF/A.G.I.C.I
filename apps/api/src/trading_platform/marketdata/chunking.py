"""Request planning and reconnect/gap-window helpers (M4.18, M4.22, M4.23, M4.86).

Generic code never assumes a provider's per-request limit: each adapter passes its own
``max_candles`` (Coinbase: 300). Windows are aligned to the timeframe, non-overlapping unless an
overlap is requested for boundary safety, and cover the range exactly.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass

from trading_platform.marketdata.enums import GapStatus
from trading_platform.marketdata.models import NS_PER_SECOND


@dataclass(frozen=True)
class ProviderChunk:
    start_ns: int  # inclusive
    end_ns: int  # exclusive


def _ceil(value: int, span: int) -> int:
    return value if value % span == 0 else value + span - (value % span)


def plan_chunks(
    start_ns: int,
    end_ns: int,
    timeframe_seconds: int,
    max_candles: int,
    *,
    overlap_candles: int = 0,
) -> list[ProviderChunk]:
    if timeframe_seconds < 1 or max_candles < 1:
        raise ValueError("timeframe_seconds and max_candles must be positive")
    if not 0 <= overlap_candles < max_candles:
        raise ValueError("overlap_candles must be smaller than max_candles")
    if not start_ns < end_ns:
        return []
    span = timeframe_seconds * NS_PER_SECOND
    last_end = _ceil(end_ns, span)
    window = max_candles * span
    step = (max_candles - overlap_candles) * span
    chunks: list[ProviderChunk] = []
    cursor = start_ns - (start_ns % span)
    while cursor < last_end:
        chunk = ProviderChunk(cursor, min(cursor + window, last_end))
        chunks.append(chunk)
        if chunk.end_ns >= last_end:
            break
        cursor += step
    return chunks


def backoff_delay(
    attempt: int,
    *,
    base_seconds: float = 1.0,
    cap_seconds: float = 60.0,
    rng: Callable[[], float] = random.random,
) -> float:
    """Exponential backoff with FULL jitter for reconnects (M4.18): a uniform delay in
    ``[0, min(cap, base * 2**(attempt-1))]`` so many clients never reconnect in lockstep."""

    if attempt < 1:
        raise ValueError("attempt starts at 1")
    ceiling = min(cap_seconds, base_seconds * (2 ** (attempt - 1)))
    return rng() * ceiling


def repair_status_for_window(
    gap_end_ns: int, now_ns: int, *, recent_restriction_minutes: int
) -> GapStatus:
    """Basic (free) historical access refuses the newest window (Alpaca: 15 minutes). A gap
    that ends inside that window cannot be repaired yet: it WAITS, and is never fabricated."""

    cutoff = now_ns - recent_restriction_minutes * 60 * NS_PER_SECOND
    return GapStatus.WAITING_PROVIDER_WINDOW if gap_end_ns > cutoff else GapStatus.OPEN
