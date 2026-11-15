"""How price responded to an event (M9.24): derived outcomes, kept apart from the evidence.

M9.24 names what to derive from stored market data for an event: the return after 1 minute, 5
minutes, 15 minutes, 1 hour and 1 day, the maximum favorable and adverse excursion, and the volume
and volatility response, all anchored at ``available_to_system_at`` (the moment this system first
knew of the event, M9.14). The spec defines none of them beyond the name, so the definitions here
are this module's, written down in ADR-0044 and in the response, and chosen to be the plainest that
cannot flatter the event:

* **Entry** is the open of the first bar that starts at or after the moment the event was known:
  the first price this system could have traded at. A bar already open at that moment is never
  used (its open predates the event). The delay between the two is reported, never hidden: news
  that arrives on a weekend is entered at Monday's open and says so.
* **Return +h** is the close of the last bar that has ended by entry + h, over the entry price,
  minus one. Bars that are missing are never filled forward: a horizon with no bar near it is "not
  measured" with the reason, not an interpolation. A horizon shorter than the bars is not measured
  either (daily bars cannot say what happened in a minute).
* **Excursions** are for a LONG position over the 24 hours after entry (a short's are the mirror):
  the highest high and the lowest low of the bars inside that window against the entry price, and
  how much of the window the bars cover.
* **Volume response** is the volume in the hour after entry over the median volume of the up to 24
  hours before it that have bars. **Volatility response** is the standard deviation of bar-to-bar
  log returns in the hour after entry over the median of the same measure for those earlier hours.
  Both are ratios to the instrument's own recent behavior (no seasonal adjustment: an event at the
  open is compared with the quiet hours before it, which flatters it, and the response says so).

Nothing here reads a database, a clock or the event: it is a pure function of the anchor time and
the bars it is given, so the same bars give the same answer. An outcome describes the past after an
event; it is not a forecast and not a trading signal, and it never feeds back into the evidence
document.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Protocol

NS = 1_000_000_000

# the horizons M9.24 names, with their labels
HORIZONS: tuple[tuple[str, int], ...] = (
    ("+1m", 60),
    ("+5m", 300),
    ("+15m", 900),
    ("+1h", 3600),
    ("+1d", 86400),
)
EXCURSION_SECONDS = 86400
RESPONSE_SECONDS = 3600  # the hour after entry that volume and volatility are measured over
BASELINE_WINDOWS = 24  # hours before entry that make the baseline
MIN_BASELINE_WINDOWS = 3
MIN_RETURNS = 10  # bar-to-bar returns an hour needs before its volatility means anything


class Reason(StrEnum):
    """Why a number is missing. A missing number is never zero and never filled in."""

    NO_BAR_AFTER_EVENT = "NO_BAR_AFTER_EVENT"  # no bar starts at or after the event
    BARS_LONGER_THAN_HORIZON = "BARS_LONGER_THAN_HORIZON"  # the bars cannot resolve this span
    # the nearest bar that ended by then is further than one bar away: a gap in the data, or the
    # horizon has not happened yet (the bars cannot tell the two apart)
    GAP_AT_HORIZON = "GAP_AT_HORIZON"
    NO_BASELINE = "NO_BASELINE"  # too few earlier hours with bars to compare against
    ZERO_BASELINE = "ZERO_BASELINE"  # the earlier hours had no volume or no movement to compare to
    TOO_FEW_BARS = "TOO_FEW_BARS"  # the hour after entry has too few bars to measure movement


class BarLike(Protocol):
    @property
    def bar_start_ns(self) -> int: ...
    @property
    def bar_end_ns(self) -> int: ...
    @property
    def open(self) -> Decimal: ...
    @property
    def high(self) -> Decimal: ...
    @property
    def low(self) -> Decimal: ...
    @property
    def close(self) -> Decimal: ...
    @property
    def volume(self) -> Decimal: ...


@dataclass(frozen=True)
class Reading:
    """A number, or why there is none."""

    value: float | None
    reason: Reason | None = None


@dataclass(frozen=True)
class Entry:
    start_ns: int
    price: Decimal
    # how long after the event was known the first tradable bar began (a weekend shows as days)
    delay_seconds: float


@dataclass(frozen=True)
class Horizon:
    label: str
    seconds: int
    result: Reading
    # when the bar whose close was used ended, if one was
    price_at_ns: int | None


@dataclass(frozen=True)
class Excursion:
    window_seconds: int
    max_favorable: Reading  # the highest high over entry, minus one
    max_adverse: Reading  # the lowest low over entry, minus one (zero or negative)
    bars: int
    # how much of the window the bars cover; less than the window means the answer is partial
    covered_seconds: float
    complete: bool


@dataclass(frozen=True)
class Response:
    ratio: Reading
    event_value: float | None  # the hour after entry
    baseline_value: float | None  # the median of the earlier hours
    baseline_windows: int


@dataclass(frozen=True)
class Outcomes:
    entry: Entry | None
    entry_reason: Reason | None
    horizons: tuple[Horizon, ...]
    excursion: Excursion | None
    volume: Response
    volatility: Response


def _missing_response(reason: Reason) -> Response:
    return Response(Reading(None, reason), None, None, 0)


def _inside(bars: Sequence[BarLike], start_ns: int, end_ns: int) -> list[BarLike]:
    """Bars that lie wholly inside ``[start_ns, end_ns]``."""

    return [b for b in bars if b.bar_start_ns >= start_ns and b.bar_end_ns <= end_ns]


def _log_return_deviation(window: Sequence[BarLike]) -> float | None:
    """The standard deviation of bar-to-bar log returns in a window, or None if too few."""

    closes = [float(b.close) for b in window]
    returns = [math.log(b / a) for a, b in zip(closes, closes[1:], strict=False) if a > 0 and b > 0]
    if len(returns) < MIN_RETURNS:
        return None
    return statistics.pstdev(returns)


def _baseline_windows(bars: Sequence[BarLike], entry_ns: int) -> list[list[BarLike]]:
    """The up to 24 hours before entry that have bars, nearest first."""

    windows: list[list[BarLike]] = []
    span = RESPONSE_SECONDS * NS
    for k in range(1, BASELINE_WINDOWS + 1):
        inside = _inside(bars, entry_ns - k * span, entry_ns - (k - 1) * span)
        if inside:
            windows.append(inside)
    return windows


def compute_outcomes(anchor_ns: int, bars: Sequence[BarLike], timeframe_seconds: int) -> Outcomes:
    """Everything M9.24 names, for an event known at ``anchor_ns`` (nanoseconds since the epoch),
    from ``bars`` of ``timeframe_seconds`` each. The bars need not be sorted."""

    ordered = sorted(bars, key=lambda b: b.bar_start_ns)
    bar_ns = timeframe_seconds * NS
    first = next((b for b in ordered if b.bar_start_ns >= anchor_ns), None)
    if first is None:
        gone = Reading(None, Reason.NO_BAR_AFTER_EVENT)
        return Outcomes(
            entry=None,
            entry_reason=Reason.NO_BAR_AFTER_EVENT,
            horizons=tuple(Horizon(label, secs, gone, None) for label, secs in HORIZONS),
            excursion=None,
            volume=_missing_response(Reason.NO_BAR_AFTER_EVENT),
            volatility=_missing_response(Reason.NO_BAR_AFTER_EVENT),
        )
    entry_ns, price = first.bar_start_ns, first.open
    entry = Entry(entry_ns, price, (entry_ns - anchor_ns) / NS)
    after = [b for b in ordered if b.bar_start_ns >= entry_ns]
    horizons: list[Horizon] = []
    for label, seconds in HORIZONS:
        target = entry_ns + seconds * NS
        if seconds * NS < bar_ns:
            horizons.append(
                Horizon(label, seconds, Reading(None, Reason.BARS_LONGER_THAN_HORIZON), None)
            )
            continue
        # never empty: the horizon is at least one bar long, so the entry bar has ended by then
        last = [b for b in after if b.bar_end_ns <= target][-1]
        if target - last.bar_end_ns > bar_ns:
            horizons.append(Horizon(label, seconds, Reading(None, Reason.GAP_AT_HORIZON), None))
            continue
        horizons.append(
            Horizon(label, seconds, Reading(float(last.close / price - 1)), last.bar_end_ns)
        )

    window_end = entry_ns + EXCURSION_SECONDS * NS
    window = _inside(after, entry_ns, window_end)
    excursion: Excursion | None = None
    if window:
        covered = (window[-1].bar_end_ns - entry_ns) / NS
        excursion = Excursion(
            window_seconds=EXCURSION_SECONDS,
            max_favorable=Reading(float(max(b.high for b in window) / price - 1)),
            max_adverse=Reading(float(min(b.low for b in window) / price - 1)),
            bars=len(window),
            covered_seconds=covered,
            complete=window_end - window[-1].bar_end_ns <= bar_ns,
        )

    volume: Response
    volatility: Response
    if RESPONSE_SECONDS * NS < bar_ns:
        volume = _missing_response(Reason.BARS_LONGER_THAN_HORIZON)
        volatility = _missing_response(Reason.BARS_LONGER_THAN_HORIZON)
    else:
        event_window = _inside(after, entry_ns, entry_ns + RESPONSE_SECONDS * NS)
        earlier = _baseline_windows(ordered, entry_ns)
        volume = _volume_response(event_window, earlier)
        volatility = _volatility_response(event_window, earlier)
    return Outcomes(entry, None, tuple(horizons), excursion, volume, volatility)


def _ratio(event: float | None, baseline: list[float], missing: Reason) -> Response:
    if event is None:
        return Response(Reading(None, missing), None, None, len(baseline))
    if len(baseline) < MIN_BASELINE_WINDOWS:
        return Response(Reading(None, Reason.NO_BASELINE), event, None, len(baseline))
    median = statistics.median(baseline)
    if median <= 0:
        return Response(Reading(None, Reason.ZERO_BASELINE), event, median, len(baseline))
    return Response(Reading(event / median), event, median, len(baseline))


def _volume_response(
    event_window: Sequence[BarLike], earlier: Sequence[Sequence[BarLike]]
) -> Response:
    # never empty: the entry bar lies inside the hour (the bars are no longer than the hour here)
    event = float(sum(b.volume for b in event_window))
    baseline = [float(sum(b.volume for b in w)) for w in earlier]
    return _ratio(event, baseline, Reason.TOO_FEW_BARS)


def _volatility_response(
    event_window: Sequence[BarLike], earlier: Sequence[Sequence[BarLike]]
) -> Response:
    event = _log_return_deviation(event_window)
    baseline = [d for d in (_log_return_deviation(w) for w in earlier) if d is not None]
    return _ratio(event, baseline, Reason.TOO_FEW_BARS)


__all__ = [
    "BASELINE_WINDOWS",
    "EXCURSION_SECONDS",
    "HORIZONS",
    "MIN_BASELINE_WINDOWS",
    "MIN_RETURNS",
    "NS",
    "RESPONSE_SECONDS",
    "BarLike",
    "Entry",
    "Excursion",
    "Horizon",
    "Outcomes",
    "Reading",
    "Reason",
    "Response",
    "compute_outcomes",
]
