"""``/api/v1/indicators`` (M6.127-M6.129, M6.135, M6.257-M6.259).

* ``GET /registry`` and ``GET /registry/{indicator_id}``: the frontend builds its Add Indicator
  dialog from this metadata, so default parameters are never duplicated in React.
* ``POST /calculate``: owner-only, READ-ONLY (it changes nothing, so it needs no CSRF token). One or
  more specs over an M4 range; the hidden pre-roll is loaded here and only the requested range is
  returned. Invalid specs are a 422 with a per-field list and nothing is corrected.

Indicator values are float64 derived numbers and serialise as JSON numbers; nanosecond timestamps
are decimal strings (they exceed 2^53); M4 prices elsewhere stay decimal strings.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.api.routes.market_data import get_market_data_service
from trading_platform.auth.dependencies import require_owner
from trading_platform.db.models.user import User
from trading_platform.indicators.anchors import anchor_loader
from trading_platform.indicators.kernels import CompatibilityProfile, IndicatorSource
from trading_platform.indicators.registry import (
    ALGORITHMS,
    AlgorithmDefinition,
    registry_build_id,
)
from trading_platform.indicators.rendering import rendering_for
from trading_platform.indicators.service import (
    IndicatorRequest,
    IndicatorRequestError,
    IndicatorSeriesResult,
    IndicatorService,
    ResultTooLargeError,
)
from trading_platform.marketdata.enums import SessionPolicy
from trading_platform.marketdata.query_service import (
    InstrumentNotFoundError,
    MarketDataQueryService,
)

router = APIRouter(prefix="/indicators", tags=["indicators"])

TIMEFRAME_SECONDS = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "4h": 14400,
    "1D": 86400,
}
MAX_INDICATORS_PER_REQUEST = 20
PARAMETER_INVALID = "INDICATOR_PARAMETER_INVALID"


# -- registry -------------------------------------------------------------------------------------
class ParamOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    kind: str
    default: str | int | float | bool | None
    minimum: float | None
    maximum: float | None
    choices: list[str]


class PlotOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    output_key: str
    plot_type: str
    scale_policy: str


class RenderingOut(BaseModel):
    """How the indicator is drawn (M6.154): the frontend never infers it from a name."""

    model_config = ConfigDict(extra="forbid")

    pane_policy: str
    plots: list[PlotOut]
    reference_lines: list[float]
    optional_reference_lines: list[float]


class AlgorithmOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    indicator_id: str
    label: str
    aliases: list[str]
    category: str
    dependence: str
    algorithm_version: str
    parameters: list[ParamOut]
    outputs: list[str]
    default_source: str | None
    needs_volume: bool
    needs_session_anchors: bool
    profiles: list[str]
    minimum_lookback: int
    recommended_preroll: int
    rendering: RenderingOut


class RegistryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    engine_version: str
    registry_build_id: str
    numeric_type: str
    indicators: list[AlgorithmOut]


def _rendering_out(indicator_id: str) -> RenderingOut:
    spec = rendering_for(indicator_id)
    return RenderingOut(
        pane_policy=spec.pane_policy.value,
        plots=[
            PlotOut(
                output_key=p.output_key,
                plot_type=p.plot_type.value,
                scale_policy=p.scale_policy.value,
            )
            for p in spec.plots
        ],
        reference_lines=list(spec.reference_lines),
        optional_reference_lines=list(spec.optional_reference_lines),
    )


def _algorithm_out(definition: AlgorithmDefinition) -> AlgorithmOut:
    defaults = {p.name: p.default for p in definition.params}
    return AlgorithmOut(
        indicator_id=definition.indicator_id,
        label=definition.label,
        aliases=list(definition.aliases),
        category=definition.category.value,
        dependence=definition.dependence.value,
        algorithm_version=definition.version,
        parameters=[
            ParamOut(
                name=p.name,
                kind=p.kind,
                default=p.default,
                minimum=p.minimum,
                maximum=p.maximum,
                choices=list(p.choices),
            )
            for p in definition.params
        ],
        outputs=list(definition.outputs),
        default_source=None
        if definition.default_source is None
        else definition.default_source.value,
        needs_volume=definition.needs_volume,
        needs_session_anchors=definition.needs_anchors,
        profiles=sorted(p.value for p in definition.profiles),
        minimum_lookback=definition.minimum_lookback(defaults),
        recommended_preroll=definition.recommended_preroll(defaults),
        rendering=_rendering_out(definition.indicator_id),
    )


@router.get("/registry", response_model=RegistryResponse)
async def get_registry(_owner: Annotated[User, Depends(require_owner)]) -> RegistryResponse:
    from trading_platform.indicators.spec import ENGINE_VERSION, NUMERIC_TYPE

    return RegistryResponse(
        engine_version=ENGINE_VERSION,
        registry_build_id=registry_build_id(),
        numeric_type=NUMERIC_TYPE,
        indicators=[_algorithm_out(d) for d in ALGORITHMS.values()],
    )


@router.get("/registry/{indicator_id}", response_model=AlgorithmOut)
async def get_registry_entry(
    indicator_id: str, _owner: Annotated[User, Depends(require_owner)]
) -> AlgorithmOut:
    definition = ALGORITHMS.get(indicator_id)
    if definition is None:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Indicator not found.")
    return _algorithm_out(definition)


# -- calculate ------------------------------------------------------------------------------------
class IndicatorRequestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instance_id: str = Field(min_length=1, max_length=64)
    indicator_id: str = Field(min_length=1, max_length=32)
    parameters: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    source: str | None = None


class CalculateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument_id: uuid.UUID
    timeframe: str
    start_ns: str
    end_ns: str
    session_policy: SessionPolicy = SessionPolicy.REGULAR_ONLY
    adjustment_mode: str = "RAW"
    indicators: list[IndicatorRequestIn] = Field(min_length=1)


class PointOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    time_ns: str
    values: dict[str, float | None]
    state: str
    gap_taint: bool
    contains_provisional_bar: bool
    contains_revised_bar: bool
    input_revision: int


class WarmupOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    first_valid_time_ns: str | None
    bars_required: int
    bars_available: int


class QualityOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gap_quality: str
    contains_provisional_bar: bool
    contains_revised_bar: bool


class IndicatorSeriesOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instance_id: str
    indicator_id: str
    algorithm_version: str
    spec_hash: str
    compatibility_profile: str
    outputs: list[str]
    points: list[PointOut]
    warmup: WarmupOut
    quality: QualityOut
    error: str | None


class IndicatorSourceOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: str
    feed_id: str
    quality: str


class CalculateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument_id: uuid.UUID
    timeframe: str
    source: IndicatorSourceOut | None
    unavailable_reason: str | None
    input_series_build_id: str | None
    indicator_engine_version: str
    numeric_type: str
    series: list[IndicatorSeriesOut]


def _series_out(series: IndicatorSeriesResult) -> IndicatorSeriesOut:
    return IndicatorSeriesOut(
        instance_id=series.instance_id,
        indicator_id=series.indicator_id,
        algorithm_version=series.algorithm_version,
        spec_hash=series.spec_hash,
        compatibility_profile=series.compatibility_profile,
        outputs=list(series.outputs),
        points=[
            PointOut(
                time_ns=str(p.time_ns),
                values=p.values,
                state=p.state.value,
                gap_taint=p.gap_taint,
                contains_provisional_bar=p.contains_provisional_bar,
                contains_revised_bar=p.contains_revised_bar,
                input_revision=p.input_revision,
            )
            for p in series.points
        ],
        warmup=WarmupOut(
            first_valid_time_ns=(
                None
                if series.warmup.first_valid_time_ns is None
                else str(series.warmup.first_valid_time_ns)
            ),
            bars_required=series.warmup.bars_required,
            bars_available=series.warmup.bars_available,
        ),
        quality=QualityOut(
            gap_quality=series.quality.gap_quality,
            contains_provisional_bar=series.quality.contains_provisional_bar,
            contains_revised_bar=series.quality.contains_revised_bar,
        ),
        error=series.error,
    )


def _invalid(details: list[dict[str, str]]) -> ApiError:
    return ApiError(
        ErrorCode.VALIDATION_ERROR,
        "One or more indicator settings are invalid.",
        details={"reason": PARAMETER_INVALID, "fields": details},
    )


def _requests(body: CalculateRequest) -> list[IndicatorRequest]:
    problems: list[dict[str, str]] = []
    requests: list[IndicatorRequest] = []
    for item in body.indicators:
        parameters = dict(item.parameters)
        raw_source = item.source if item.source is not None else parameters.pop("source", None)
        source: IndicatorSource | None = None
        if raw_source is not None:
            try:
                source = IndicatorSource(str(raw_source))
            except ValueError:
                problems.append(
                    {
                        "instance_id": item.instance_id,
                        "field": "source",
                        "message": "unknown source",
                    }
                )
                continue
        requests.append(
            IndicatorRequest(
                item.instance_id,
                item.indicator_id,
                parameters,
                source,
                CompatibilityProfile.PLATFORM_V1,
            )
        )
    if problems:
        raise _invalid(problems)
    return requests


@router.post("/calculate", response_model=CalculateResponse)
async def calculate(
    body: CalculateRequest,
    _owner: Annotated[User, Depends(require_owner)],
    market: Annotated[MarketDataQueryService, Depends(get_market_data_service)],
) -> CalculateResponse:
    timeframe_seconds = TIMEFRAME_SECONDS.get(body.timeframe)
    if timeframe_seconds is None:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Unknown timeframe.")
    if len(body.indicators) > MAX_INDICATORS_PER_REQUEST:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Too many indicators in one request.")
    try:
        start_ns, end_ns = int(body.start_ns), int(body.end_ns)
    except ValueError as exc:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "start_ns and end_ns must be integers.") from exc
    if not 0 <= start_ns < end_ns:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "`start_ns` must be before `end_ns`.")
    # VWAP anchors come from M4 session data: the stored calendar for U.S. equities, the UTC day
    # for crypto, nothing for a market whose sessions M4 does not hold (never a guess, M6.53)
    service = IndicatorService(market, anchor_loader=anchor_loader(market))
    requests: list[Any] = _requests(body)
    try:
        bundle = await service.calculate(
            body.instrument_id,
            timeframe_seconds=timeframe_seconds,
            requests=requests,
            start_ns=start_ns,
            end_ns=end_ns,
            session_policy=body.session_policy,
            adjustment_mode=body.adjustment_mode,
        )
    except IndicatorRequestError as exc:
        raise _invalid(
            [
                {"instance_id": e.instance_id, "field": e.field, "message": e.message}
                for e in exc.errors
            ]
        ) from exc
    except ResultTooLargeError as exc:
        raise ApiError(ErrorCode.VALIDATION_ERROR, str(exc)) from exc
    except InstrumentNotFoundError as exc:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Instrument not found.") from exc
    return CalculateResponse(
        instrument_id=bundle.instrument_id,
        timeframe=body.timeframe,
        source=(
            None
            if bundle.source is None
            else IndicatorSourceOut(
                provider_id=bundle.source[0], feed_id=bundle.source[1], quality=bundle.source[2]
            )
        ),
        unavailable_reason=bundle.unavailable_reason,
        input_series_build_id=bundle.input_series_build_id,
        indicator_engine_version=bundle.indicator_engine_version,
        numeric_type=bundle.numeric_type,
        series=[_series_out(s) for s in bundle.series],
    )
