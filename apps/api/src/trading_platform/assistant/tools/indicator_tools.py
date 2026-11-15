"""The assistant's indicator tool (M10.12, M10.17): ``get_indicator_values``.

* **M6 is the source of truth** (M10.17, M6.212): the values come from the platform's indicator
  engine over the stored bars, with the engine's own warm-up and quality facts. The model is told
  not to calculate them and has no tool that would let it.
* **A closed menu.** The model may ask for the indicators M10.17 names (RSI, MACD, EMA, SMA,
  Bollinger bands, ATR) and only the settings those take, each with the engine's own bounds; every
  setting is resolved by the engine before anything is read, and a setting it refuses is reported
  back (nothing is calculated with a guessed value).
* **Point in time is the tool's job** (M10.27). The bars the engine reads, pre-roll included, come
  through ``PointInTimeBars``: the window ends at the decision time, in point-in-time mode an
  open bar is left out and a revised bar is withheld and reported as a gap, so a value that
  depended on it is marked tainted. The model cannot supply a time.
* **Bounded.** The newest value of each indicator is always returned; its recent series only when
  asked for (at most ``MAX_POINTS`` points, fewer if the result would exceed its budget, with the
  number left out).
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.assistant import permissions
from trading_platform.assistant.market_read import ns_to_utc, to_ns
from trading_platform.assistant.pit_bars import PointInTimeBars
from trading_platform.assistant.tools.common import decision_time, json_size, utc
from trading_platform.assistant.tools.registry import ToolContext, ToolRegistry, ToolSpec
from trading_platform.assistant.tools.shared import instrument_exists, session_policy_of
from trading_platform.assistant.workspace import MAX_TIMEFRAME_SECONDS
from trading_platform.indicators.engine import resolve_spec
from trading_platform.indicators.kernels import IndicatorParameterError, IndicatorSource
from trading_platform.indicators.quality import IndicatorPoint
from trading_platform.indicators.registry import ALGORITHMS
from trading_platform.indicators.service import (
    IndicatorRequest,
    IndicatorSeriesResult,
    IndicatorService,
    ResultTooLargeError,
)
from trading_platform.indicators.spec import IndicatorSpec
from trading_platform.marketdata.query_service import MarketDataQueryService

SessionFactory = async_sessionmaker[AsyncSession]
BarsServiceFactory = Callable[[AsyncSession], MarketDataQueryService]

INDICATOR_IDS = ("sma", "ema", "rsi", "macd", "bb", "atr")  # M10.17
MAX_INDICATORS = 6
DEFAULT_POINTS = 50
MAX_POINTS = 200
INDICATOR_BYTES = 60_000
SIGNIFICANT_DIGITS = 10

UUID = {"type": "string", "format": "uuid"}


def _parameter_schemas() -> dict[str, dict[str, Any]]:
    """The settings the six indicators take, with the engine's own bounds and defaults."""

    schemas: dict[str, dict[str, Any]] = {}
    for indicator_id in INDICATOR_IDS:
        for param in ALGORITHMS[indicator_id].params:
            if param.kind == "enum":
                schema: dict[str, Any] = {"type": "string", "enum": list(param.choices)}
            elif param.kind == "int":
                schema = {
                    "type": "integer",
                    "minimum": int(param.minimum or 0),
                    "maximum": int(param.maximum or 0),
                }
            else:
                schema = {"type": "number", "minimum": param.minimum, "maximum": param.maximum}
            schema["description"] = f"Setting of {indicator_id}; default {param.default}."
            schemas.setdefault(param.name, schema)
    return schemas


def _number(value: float | None) -> float | None:
    """A value at ten significant digits (far beyond a display), never NaN or infinity."""

    if value is None or not math.isfinite(value):
        return None
    return float(f"{value:.{SIGNIFICANT_DIGITS}g}")


def _point(point: IndicatorPoint, outputs: tuple[str, ...]) -> dict[str, Any]:
    return {
        "time": ns_to_utc(point.time_ns),
        "state": point.state.value,
        "values": {name: _number(point.values[name]) for name in outputs},
    }


def _series_body(series: IndicatorSeriesResult, spec: IndicatorSpec, count: int) -> dict[str, Any]:
    shown = series.points[len(series.points) - min(count, len(series.points)) :]
    first_valid = series.warmup.first_valid_time_ns
    return {
        "indicator_id": series.indicator_id,
        "algorithm_version": series.algorithm_version,
        "parameters": dict(spec.parameters),
        "source": spec.source.value if spec.source is not None else None,
        "spec_hash": series.spec_hash,
        "outputs": list(series.outputs),
        "error": series.error,
        "warmup": {
            "first_valid_time": ns_to_utc(first_valid) if first_valid is not None else None,
            "bars_required": series.warmup.bars_required,
            "bars_available": series.warmup.bars_available,
        },
        "quality": {
            "gap_quality": series.quality.gap_quality,
            "contains_provisional_bar": series.quality.contains_provisional_bar,
            "contains_revised_bar": series.quality.contains_revised_bar,
        },
        "points_in_range": len(series.points),
        "latest": _point(series.points[-1], series.outputs) if series.points else None,
        "points": [_point(p, series.outputs) for p in shown],
        "points_omitted": len(series.points) - len(shown),
    }


def _problems(*messages: str) -> dict[str, Any]:
    return {
        "calculated": False,
        "problems": [{"message": message} for message in messages],
        "note": "Nothing was calculated. Correct the request and ask again.",
    }


def _indicator_values(sessions: SessionFactory, bars_service_for: BarsServiceFactory) -> ToolSpec:
    async def execute(arguments: Mapping[str, Any], context: ToolContext) -> Mapping[str, Any]:
        when = decision_time(context)
        point_in_time = context.as_of is not None
        policy = session_policy_of(context)
        timeframe = int(arguments["timeframe"])
        start = datetime.fromisoformat(arguments["from"])
        end = datetime.fromisoformat(arguments["to"])
        start_ns, end_ns = to_ns(start), to_ns(end)
        if start_ns >= end_ns:
            return _problems("`from` must be before `to`.")
        requests: list[IndicatorRequest] = []
        specs: list[IndicatorSpec] = []
        problems: list[str] = []
        for number, item in enumerate(arguments["indicators"], 1):
            indicator_id = item["indicator_id"]
            source = IndicatorSource(item["source"]) if "source" in item else None
            settings = {k: v for k, v in item.items() if k not in ("indicator_id", "source")}
            try:
                spec = resolve_spec(
                    IndicatorSpec(
                        indicator_id,
                        ALGORITHMS[indicator_id].version,
                        settings,
                        source,
                        timeframe,
                        policy.value,
                        "RAW",
                    )
                )
            except IndicatorParameterError as exc:
                problems.append(f"indicator {number} ({indicator_id}): {exc}")
                continue
            specs.append(spec)
            requests.append(
                IndicatorRequest(f"i{number}", indicator_id, spec.parameters, spec.source)
            )
        if problems:
            return _problems(*problems)

        async with sessions() as session:
            bars = PointInTimeBars(bars_service_for(session), when, point_in_time=point_in_time)
            try:
                bundle = await IndicatorService(bars).calculate(
                    uuid.UUID(arguments["instrument_id"]),
                    timeframe_seconds=timeframe,
                    requests=requests,
                    start_ns=start_ns,
                    end_ns=end_ns,
                    session_policy=policy,
                )
            except ResultTooLargeError:
                return _problems("The range holds too many points. Ask for a narrower range.")

        def result_for(count: int) -> dict[str, Any]:
            return {
                "calculated": True,
                "instrument_id": arguments["instrument_id"],
                "timeframe_seconds": timeframe,
                "from": utc(start),
                "to": utc(min(end, when)),
                "as_of": utc(when),
                "session_policy": policy.value,
                "adjustment_mode": "RAW",
                "source": (
                    {
                        "provider_id": bundle.source[0],
                        "feed_id": bundle.source[1],
                        "quality": bundle.source[2],
                    }
                    if bundle.source is not None
                    else None
                ),
                "unavailable_reason": bundle.unavailable_reason,
                "input_series_build_id": bundle.input_series_build_id,
                "engine_version": bundle.indicator_engine_version,
                "numeric_type": bundle.numeric_type,
                "withheld_revised": bars.withheld_revised,
                "open_bars_left_out": bars.open_bars_left_out,
                "indicators": [
                    _series_body(series, spec, count)
                    for series, spec in zip(bundle.series, specs, strict=True)
                ],
                "note": (
                    "Values calculated by the platform's indicator engine from stored bars; use "
                    "them as given. latest is the newest point in the range (state WARMUP means "
                    "there were not enough bars yet). "
                    + (
                        "Point-in-time view: open bars are left out and revised bars are withheld "
                        "(a value that depended on one is marked tainted). "
                        if point_in_time
                        else ""
                    )
                    + "If points_omitted is above zero, only the newest points are shown."
                ),
            }

        count = int(arguments.get("max_points", DEFAULT_POINTS)) if arguments.get("series") else 0
        body = result_for(count)
        while json_size(body) > INDICATOR_BYTES and count > 1:
            count -= 1
            body = result_for(count)
        return body

    return ToolSpec(
        name="get_indicator_values",
        version="1.0.0",
        description=(
            "Values of standard indicators (SMA, EMA, RSI, MACD, Bollinger bands, ATR) that the "
            "platform calculates from its stored bars: the newest value of each, and with "
            "series=true its recent points. Never calculate an indicator yourself or read one "
            "from a picture. Give only the settings you want to change; the rest take their "
            "defaults, which are returned."
        ),
        parameters={
            "type": "object",
            "properties": {
                "instrument_id": {**UUID, "description": "The instrument."},
                "timeframe": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_TIMEFRAME_SECONDS,
                    "description": "Bar length in seconds (60, 300, 900, 3600, 86400 ...).",
                },
                "from": {"type": "string", "format": "date-time", "description": "Range start."},
                "to": {"type": "string", "format": "date-time", "description": "Range end."},
                "indicators": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": MAX_INDICATORS,
                    "items": {
                        "type": "object",
                        "properties": {
                            "indicator_id": {"type": "string", "enum": list(INDICATOR_IDS)},
                            "source": {
                                "type": "string",
                                "enum": [s.value for s in IndicatorSource],
                                "description": "The price it is calculated from (not for ATR).",
                            },
                            **_parameter_schemas(),
                        },
                        "required": ["indicator_id"],
                        "additionalProperties": False,
                    },
                },
                "series": {
                    "type": "boolean",
                    "description": "Also return the recent points, not only the newest.",
                },
                "max_points": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_POINTS,
                    "description": (
                        f"Points per indicator with series=true (default {DEFAULT_POINTS})."
                    ),
                },
            },
            "required": ["instrument_id", "timeframe", "from", "to", "indicators"],
            "additionalProperties": False,
        },
        execute=execute,
        authorize=instrument_exists(sessions),
        timeout_ms=10000,
        max_result_bytes=INDICATOR_BYTES,
        required_permissions=(permissions.MARKET_DATA_READ,),
        honors_as_of=True,
    )


def register_indicator_tools(
    registry: ToolRegistry, sessions: SessionFactory, bars_service_for: BarsServiceFactory
) -> None:
    registry.register(_indicator_values(sessions, bars_service_for))
