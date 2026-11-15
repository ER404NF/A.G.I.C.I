"""Rendering metadata per indicator (M6.154-M6.166, M6.186-M6.187).

The BACKEND tells the frontend how each indicator is drawn (which pane, which plots, which scale,
which reference lines). The frontend never infers "RSI sounds like an oscillator" from a name.
Reference-line levels are style state: changing RSI 70 to 75 does not recalculate anything
(M6.165), so nothing here affects a calculation.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from trading_platform.indicators.registry import ALGORITHMS


class PanePolicy(StrEnum):
    PRICE_OVERLAY = "PRICE_OVERLAY"  # drawn on the price pane, on the price scale
    SEPARATE = "SEPARATE"  # its own pane, allocated dynamically


class PlotType(StrEnum):
    LINE = "LINE"
    HISTOGRAM = "HISTOGRAM"
    # reserved, not required by M6: BAND_FILL, AREA, MARKER


class ScalePolicy(StrEnum):
    PRICE = "PRICE"  # shares the price scale (overlays)
    BOUNDED_0_100 = "BOUNDED_0_100"  # fixed visible range 0..100 (RSI, Stochastic, DMI)
    AUTOSCALE_INCLUDE_ZERO = "AUTOSCALE_INCLUDE_ZERO"  # MACD, ROC
    AUTOSCALE_NONNEGATIVE = "AUTOSCALE_NONNEGATIVE"  # ATR, NATR: lower bound conceptually >= 0
    AUTOSCALE = "AUTOSCALE"  # OBV


@dataclass(frozen=True)
class PlotSpec:
    output_key: str
    plot_type: PlotType
    scale_policy: ScalePolicy


@dataclass(frozen=True)
class RenderingSpec:
    pane_policy: PanePolicy
    plots: tuple[PlotSpec, ...]
    reference_lines: tuple[float, ...] = ()  # drawn by default (visual only)
    optional_reference_lines: tuple[float, ...] = ()  # offered in the style tab


def _lines(scale: ScalePolicy, *keys: str) -> tuple[PlotSpec, ...]:
    return tuple(PlotSpec(key, PlotType.LINE, scale) for key in keys)


_OVERLAY = PanePolicy.PRICE_OVERLAY
_SEPARATE = PanePolicy.SEPARATE

RENDERING: Mapping[str, RenderingSpec] = {
    "sma": RenderingSpec(_OVERLAY, _lines(ScalePolicy.PRICE, "value")),
    "ema": RenderingSpec(_OVERLAY, _lines(ScalePolicy.PRICE, "value")),
    "wma": RenderingSpec(_OVERLAY, _lines(ScalePolicy.PRICE, "value")),
    "rma": RenderingSpec(_OVERLAY, _lines(ScalePolicy.PRICE, "value")),
    "vwma": RenderingSpec(_OVERLAY, _lines(ScalePolicy.PRICE, "value")),
    "vwap": RenderingSpec(_OVERLAY, _lines(ScalePolicy.PRICE, "value")),
    # M6.43: three lines; a shaded band is a later optional primitive
    "bb": RenderingSpec(_OVERLAY, _lines(ScalePolicy.PRICE, "upper", "basis", "lower")),
    "rsi": RenderingSpec(
        _SEPARATE,
        _lines(ScalePolicy.BOUNDED_0_100, "value"),
        reference_lines=(30.0, 70.0),
        optional_reference_lines=(50.0,),
    ),
    # M6.186: the histogram is macd - signal; colour by sign, never read as a trading signal
    "macd": RenderingSpec(
        _SEPARATE,
        (
            PlotSpec("histogram", PlotType.HISTOGRAM, ScalePolicy.AUTOSCALE_INCLUDE_ZERO),
            PlotSpec("macd", PlotType.LINE, ScalePolicy.AUTOSCALE_INCLUDE_ZERO),
            PlotSpec("signal", PlotType.LINE, ScalePolicy.AUTOSCALE_INCLUDE_ZERO),
        ),
        reference_lines=(0.0,),
    ),
    "atr": RenderingSpec(_SEPARATE, _lines(ScalePolicy.AUTOSCALE_NONNEGATIVE, "value")),
    "natr": RenderingSpec(_SEPARATE, _lines(ScalePolicy.AUTOSCALE_NONNEGATIVE, "value")),
    # the raw FastK is an intermediate value, not drawn by default
    "stoch": RenderingSpec(
        _SEPARATE,
        _lines(ScalePolicy.BOUNDED_0_100, "k", "d"),
        reference_lines=(20.0, 80.0),
    ),
    # M6.187: ADX, +DI, -DI in one pane, each with its own style token; 25 is optional, never truth
    "dmi": RenderingSpec(
        _SEPARATE,
        _lines(ScalePolicy.BOUNDED_0_100, "adx", "plus_di", "minus_di"),
        optional_reference_lines=(20.0, 25.0),
    ),
    "roc": RenderingSpec(
        _SEPARATE, _lines(ScalePolicy.AUTOSCALE_INCLUDE_ZERO, "value"), reference_lines=(0.0,)
    ),
    "obv": RenderingSpec(_SEPARATE, _lines(ScalePolicy.AUTOSCALE, "value")),
}


def rendering_for(indicator_id: str) -> RenderingSpec:
    return RENDERING[indicator_id]


def _check_complete() -> None:
    """Import-time guard: every algorithm has rendering metadata and only plots real outputs."""

    missing = set(ALGORITHMS) - set(RENDERING)
    extra = set(RENDERING) - set(ALGORITHMS)
    if missing or extra:
        raise RuntimeError(f"rendering metadata mismatch: missing={missing} extra={extra}")
    for indicator_id, spec in RENDERING.items():
        outputs = set(ALGORITHMS[indicator_id].outputs)
        for plot in spec.plots:
            if plot.output_key not in outputs:
                raise RuntimeError(f"{indicator_id} plots unknown output {plot.output_key!r}")


_check_complete()
