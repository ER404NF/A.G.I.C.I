"""Run an indicator specification over a bar sequence (M6.0, M6.2, M6.8).

The engine validates the spec against the registry, refuses what it cannot do faithfully (an
unimplemented compatibility profile, a volume indicator on a series without volume) and returns
every output series with its per-point state and the metadata M6.2/M6.8 demand.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from trading_platform.indicators.kernels import (
    CompatibilityProfile,
    IndicatorParameterError,
    IndicatorSource,
    PointState,
    StatefulSeries,
    price_source,
)
from trading_platform.indicators.registry import (
    ALGORITHMS,
    AlgorithmDefinition,
    BarColumns,
    ProfileNotSupportedError,
    UnsupportedSeriesError,
    normalize_parameters,
)
from trading_platform.indicators.spec import ENGINE_VERSION, NUMERIC_TYPE, IndicatorSpec


@dataclass(frozen=True)
class IndicatorResult:
    spec_hash: str
    indicator_id: str
    algorithm_version: str
    engine_version: str
    compatibility_profile: CompatibilityProfile
    numeric_type: str
    bar_count: int
    outputs: dict[str, StatefulSeries]


def resolve_spec(spec: IndicatorSpec) -> IndicatorSpec:
    """The spec with defaults filled in, so that "RSI" and "RSI(14)" hash identically."""

    definition = ALGORITHMS.get(spec.indicator_id)
    if definition is None:
        raise IndicatorParameterError(f"unknown indicator {spec.indicator_id!r}")
    source = spec.source
    if definition.default_source is None:
        if source is not None:
            raise IndicatorParameterError(f"{definition.indicator_id} does not take a price source")
    elif source is None:
        source = definition.default_source
    return IndicatorSpec(
        indicator_id=definition.indicator_id,
        algorithm_version=definition.version,
        parameters=normalize_parameters(definition, spec.parameters),
        source=source,
        timeframe_seconds=spec.timeframe_seconds,
        session_policy=spec.session_policy,
        adjustment_mode=spec.adjustment_mode,
        compatibility_profile=spec.compatibility_profile,
    )


def prepare(
    spec: IndicatorSpec, columns: BarColumns
) -> tuple[IndicatorSpec, AlgorithmDefinition, list[float] | None]:
    """Everything a calculation checks before it runs, shared by the batch kernels and by a run
    resumed from a checkpoint: the spec resolves, the version and profile are supported, the columns
    are finite and complete, and the price source (if the indicator takes one) is built."""

    resolved = resolve_spec(spec)
    definition = ALGORITHMS[resolved.indicator_id]
    if spec.algorithm_version != definition.version:
        raise IndicatorParameterError(
            f"{definition.indicator_id} is at algorithm version {definition.version}, "
            f"not {spec.algorithm_version!r}"
        )
    if resolved.compatibility_profile not in definition.profiles:
        raise ProfileNotSupportedError(
            f"{definition.indicator_id} is not implemented for profile "
            f"{resolved.compatibility_profile.value}"
        )
    size = len(columns)
    _require_finite(columns)
    if not (len(columns.open) == len(columns.high) == len(columns.low) == size):
        raise IndicatorParameterError("the bar columns differ in length")
    if definition.needs_volume and columns.volume is None:
        raise UnsupportedSeriesError(f"{definition.indicator_id} requires volume")
    source: list[float] | None = None
    if resolved.source is not None:
        source = price_source(
            IndicatorSource(resolved.source), columns.open, columns.high, columns.low, columns.close
        )
    return resolved, definition, source


def compute(spec: IndicatorSpec, columns: BarColumns) -> IndicatorResult:
    resolved, definition, source = prepare(spec, columns)
    size = len(columns)
    raw = definition.compute(resolved.parameters, columns, source, resolved.compatibility_profile)
    outputs: dict[str, StatefulSeries] = {}
    for name in definition.outputs:
        series = raw[name]
        if isinstance(series, StatefulSeries):
            outputs[name] = series
        else:
            outputs[name] = StatefulSeries(
                series, [PointState.WARMUP if v is None else PointState.VALID for v in series]
            )
    return IndicatorResult(
        spec_hash=resolved.spec_hash,
        indicator_id=resolved.indicator_id,
        algorithm_version=definition.version,
        engine_version=ENGINE_VERSION,
        compatibility_profile=resolved.compatibility_profile,
        numeric_type=NUMERIC_TYPE,
        bar_count=size,
        outputs=outputs,
    )


def _require_finite(columns: BarColumns) -> None:
    """M6.117: a NaN or infinite input is a calculation error (quarantine), never a value that
    quietly flows through a recurrence."""

    named: dict[str, Sequence[float] | None] = {
        "open": columns.open,
        "high": columns.high,
        "low": columns.low,
        "close": columns.close,
        "volume": columns.volume,
    }
    for name, values in named.items():
        if values is not None and not all(math.isfinite(v) for v in values):
            raise IndicatorParameterError(f"the {name} column contains a NaN or infinite value")
