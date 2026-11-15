"""Per-point state and quality metadata for indicator output (M6.12-M6.13, M6.16, M6.85-M6.86).

The kernel says whether a point HAS a value (warm-up, undefined). This module adds how far the
value can be trusted: the dependency window of the point (the bars it was computed from) decides
whether a known source gap, a still-forming bar or a revised bar touches it. It never changes a
number.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from trading_platform.indicators.bars import BarFlags
from trading_platform.indicators.kernels import PointState
from trading_platform.indicators.registry import AlgorithmDefinition, Dependence


class IndicatorPointState(StrEnum):
    UNAVAILABLE = "UNAVAILABLE"  # undefined for this input (zero denominator, no volume yet)
    WARMUP = "WARMUP"
    VALID = "VALID"
    TAINTED_INPUT_GAP = "TAINTED_INPUT_GAP"
    PROVISIONAL = "PROVISIONAL"
    REVISED = "REVISED"


@dataclass(frozen=True)
class IndicatorPoint:
    time_ns: int
    values: dict[str, float | None]
    state: IndicatorPointState
    gap_taint: bool
    contains_provisional_bar: bool
    contains_revised_bar: bool
    input_revision: int  # revision of the bar at this time


def dependency_window(
    definition: AlgorithmDefinition,
    params: dict[str, Any],
    index: int,
    anchors: Sequence[Any] | None,
) -> range:
    """The bar indices a point at ``index`` depends on (its quality horizon).

    * finite window: exactly its lookback;
    * recursive: the convergence horizon (recommended pre-roll), because older bars have decayed
      out of the value; a gap far in the past does not taint a converged result forever;
    * cumulative: everything since the anchor (VWAP) or since the start (OBV)."""

    if definition.dependence is Dependence.FINITE_WINDOW:
        return range(max(0, index - definition.minimum_lookback(params) + 1), index + 1)
    if definition.dependence is Dependence.RECURSIVE:
        return range(max(0, index - definition.recommended_preroll(params)), index + 1)
    if anchors is None:
        return range(0, index + 1)
    start = index
    while start > 0 and anchors[start - 1] == anchors[index]:
        start -= 1
    return range(start, index + 1)


def build_points(
    definition: AlgorithmDefinition,
    params: dict[str, Any],
    outputs: dict[str, Any],
    bar_times_ns: Sequence[int],
    bar_revisions: Sequence[int],
    flags: Sequence[BarFlags],
    anchors: Sequence[Any] | None = None,
) -> list[IndicatorPoint]:
    """One point per bar: the values of every output, the state and the quality metadata."""

    count = len(bar_times_ns)
    if not (len(bar_revisions) == len(flags) == count):
        raise ValueError("bar times, revisions and flags must have the same length")
    points: list[IndicatorPoint] = []
    for index in range(count):
        values = {name: series.values[index] for name, series in outputs.items()}
        kernel_states = [series.states[index] for series in outputs.values()]
        window = dependency_window(definition, params, index, anchors)
        gap = any(
            flags[j].gap_before for j in window if j > window.start
        )  # holes INSIDE the window
        provisional = any(flags[j].provisional for j in window)
        revised = any(flags[j].revised for j in window)
        points.append(
            IndicatorPoint(
                time_ns=bar_times_ns[index],
                values=values,
                state=_state(kernel_states, gap, provisional, revised),
                gap_taint=gap,
                contains_provisional_bar=provisional,
                contains_revised_bar=revised,
                input_revision=bar_revisions[index],
            )
        )
    return points


def _state(
    kernel_states: Sequence[PointState], gap: bool, provisional: bool, revised: bool
) -> IndicatorPointState:
    if all(s is PointState.WARMUP for s in kernel_states):
        return IndicatorPointState.WARMUP
    if any(
        s in (PointState.INVALID_INPUT_DENOMINATOR, PointState.UNAVAILABLE_VOLUME)
        for s in kernel_states
    ):
        return IndicatorPointState.UNAVAILABLE
    if gap:
        return IndicatorPointState.TAINTED_INPUT_GAP
    if provisional:
        return IndicatorPointState.PROVISIONAL
    if revised:
        return IndicatorPointState.REVISED
    return IndicatorPointState.VALID
