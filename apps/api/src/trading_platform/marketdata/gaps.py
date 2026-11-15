"""Missing-bar and gap detection (M4.48-M4.50).

The rule for persistent history is NO SILENT FORWARD FILL. A missing bucket is not automatically
a problem: it may be a closed market, no trades, a feed gap or a provider limit. So detection is
always relative to an EXPECTED set of bucket starts supplied by the caller (from a session
calendar, or every bucket for a 24/7 market), and every gap carries a reason that starts as
``UNKNOWN`` unless something independent explains it (a WebSocket disconnect window, a sequence
gap, a rate limit).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from trading_platform.marketdata.enums import GapReason
from trading_platform.marketdata.models import NS_PER_SECOND


@dataclass(frozen=True)
class Explanation:
    """An independent fact that covers a time range, e.g. a WebSocket disconnect."""

    start_ns: int
    end_ns: int
    reason: GapReason


@dataclass(frozen=True)
class DetectedGap:
    start_ns: int  # start of the first missing bucket
    end_ns: int  # end (exclusive) of the last missing bucket
    missing_buckets: int
    reason: GapReason


def continuous_expected_starts(start_ns: int, end_ns: int, timeframe_seconds: int) -> list[int]:
    """Every bucket start in ``[start_ns, end_ns)`` for a 24/7 market. ``start_ns`` must be
    aligned to the timeframe."""

    span = timeframe_seconds * NS_PER_SECOND
    if start_ns % span:
        raise ValueError("start_ns must be aligned to the timeframe")
    return list(range(start_ns, end_ns, span))


def detect_gaps(
    expected_starts: Sequence[int],
    present_starts: Iterable[int],
    timeframe_seconds: int,
    explanations: Sequence[Explanation] = (),
) -> list[DetectedGap]:
    """Runs of TIME-contiguous expected buckets that have no bar. An overnight closure between
    two sessions leaves a hole in the expected list, so the gaps on either side stay separate."""

    span = timeframe_seconds * NS_PER_SECOND
    present = set(present_starts)
    ordered = sorted(set(expected_starts))

    gaps: list[DetectedGap] = []
    run: list[int] = []

    def flush() -> None:
        if not run:
            return
        start, end = run[0], run[-1] + span
        gaps.append(DetectedGap(start, end, len(run), _reason(start, end, explanations)))
        run.clear()

    for start in ordered:
        if start in present:
            flush()  # a present bucket ends the run, wherever the calendar's closures fall
        else:
            if run and start != run[-1] + span:
                flush()  # a closure between two missing buckets keeps them as separate gaps
            run.append(start)
    flush()
    return gaps


def _reason(start_ns: int, end_ns: int, explanations: Sequence[Explanation]) -> GapReason:
    for explanation in explanations:
        if explanation.start_ns < end_ns and start_ns < explanation.end_ns:
            return explanation.reason
    return GapReason.UNKNOWN
