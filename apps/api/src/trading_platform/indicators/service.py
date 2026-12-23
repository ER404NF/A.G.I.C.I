"""The indicator execution service (M6.96, M6.128, M6.233-M6.235, M6.257-M6.259).

resolve M4 bars (one provider/feed lineage, with its known gaps) -> load the hidden pre-roll ->
calculate -> trim to the requested range -> return aligned points with quality metadata.

The browser never loads warm-up bars: the service asks M4 for older data than the visible range and
returns only the requested interval. Nothing here modifies M4 data or persists indicator values.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from trading_platform.indicators.anchors import AnchorLoader, preroll_seconds
from trading_platform.indicators.engine import resolve_spec
from trading_platform.indicators.incremental import AnchorOf, IncrementalIndicator
from trading_platform.indicators.kernels import (
    CompatibilityProfile,
    IndicatorParameterError,
    IndicatorSource,
)
from trading_platform.indicators.quality import IndicatorPoint, IndicatorPointState
from trading_platform.indicators.registry import (
    ALGORITHMS,
    ProfileNotSupportedError,
    UnsupportedSeriesError,
)
from trading_platform.indicators.spec import ENGINE_VERSION, IndicatorSpec, JsonScalar
from trading_platform.marketdata.models import NS_PER_SECOND, MarketBar
from trading_platform.marketdata.query_service import BarsResult

MAX_RESULT_POINTS = 50_000  # M6.257: points across all outputs per interactive request
MAX_INPUT_BARS = 20_000  # the M4 read limit; more than this is a worker job, not a chart request
PREROLL_TIME_MARGINS = (4, 12, 40)  # widen the time window if closures leave too few bars


class BarSource(Protocol):
    async def get_bars(
        self,
        instrument_id: uuid.UUID,
        *,
        timeframe_seconds: int,
        start_ns: int,
        end_ns: int,
        session_policy: Any = ...,
        provider_preference: str | None = ...,
        limit: int = ...,
    ) -> BarsResult: ...


@dataclass(frozen=True)
class IndicatorRequest:
    instance_id: str
    indicator_id: str
    parameters: Mapping[str, JsonScalar] = field(default_factory=dict)
    source: IndicatorSource | None = None
    compatibility_profile: CompatibilityProfile = CompatibilityProfile.PLATFORM_V1


@dataclass(frozen=True)
class FieldError:
    instance_id: str
    field: str
    message: str


class IndicatorRequestError(ValueError):
    """One or more requested indicators are invalid; every problem is reported, none is fixed."""

    def __init__(self, errors: Sequence[FieldError]) -> None:
        super().__init__("; ".join(f"{e.instance_id}.{e.field}: {e.message}" for e in errors))
        self.errors = list(errors)


class ResultTooLargeError(ValueError):
    """More than MAX_RESULT_POINTS would be returned: narrow the range or use a worker job."""


@dataclass(frozen=True)
class WarmupInfo:
    first_valid_time_ns: int | None
    bars_required: int
    bars_available: int


@dataclass(frozen=True)
class SeriesQuality:
    gap_quality: str  # CLEAN | TAINTED_INPUT_GAP
    contains_provisional_bar: bool
    contains_revised_bar: bool


@dataclass(frozen=True)
class IndicatorSeriesResult:
    instance_id: str
    indicator_id: str
    algorithm_version: str  # "rsi/1"
    spec_hash: str
    compatibility_profile: str
    outputs: tuple[str, ...]
    points: list[IndicatorPoint]  # aligned: every output is present, None where it has no value
    warmup: WarmupInfo
    quality: SeriesQuality
    error: str | None = None  # set when this indicator could not run (e.g. VWAP without volume)


@dataclass(frozen=True)
class IndicatorBundle:
    instrument_id: uuid.UUID
    timeframe_seconds: int
    source: tuple[str, str, str] | None  # provider, feed, quality of the input lineage
    unavailable_reason: str | None
    input_series_build_id: str | None
    indicator_engine_version: str
    numeric_type: str
    series: list[IndicatorSeriesResult]


def _validate(requests: Sequence[IndicatorRequest], timeframe_seconds: int) -> list[IndicatorSpec]:
    specs: list[IndicatorSpec] = []
    errors: list[FieldError] = []
    seen: set[str] = set()
    for request in requests:
        if request.instance_id in seen:
            errors.append(FieldError(request.instance_id, "instance_id", "duplicate instance_id"))
            continue
        seen.add(request.instance_id)
        definition = ALGORITHMS.get(request.indicator_id)
        if definition is None:
            errors.append(FieldError(request.instance_id, "indicator_id", "unknown indicator"))
            continue
        try:
            specs.append(
                resolve_spec(
                    IndicatorSpec(
                        indicator_id=request.indicator_id,
                        algorithm_version=definition.version,
                        parameters=request.parameters,
                        source=request.source,
                        timeframe_seconds=timeframe_seconds,
                        session_policy="",  # filled by the caller's request below
                        adjustment_mode="RAW",
                        compatibility_profile=request.compatibility_profile,
                    )
                )
            )
        except IndicatorParameterError as exc:
            errors.append(FieldError(request.instance_id, "parameters", str(exc)))
    if errors:
        raise IndicatorRequestError(errors)
    return specs


def digest_of_bars(bars: Sequence[MarketBar]) -> str:
    """Identifies the exact input bars (lineage, range, count, revisions): the M6.2
    ``input_series_build_id``. Derived from the loaded bars, not from an M4 file manifest."""

    first, last = bars[0], bars[-1]
    text = "|".join(
        [
            str(first.instrument_id),
            first.provider_id,
            first.feed_id,
            str(first.timeframe_seconds),
            first.adjustment_mode.value,
            str(first.bar_start_ns),
            str(last.bar_start_ns),
            str(len(bars)),
            str(sum(b.revision for b in bars)),
            str(max(b.revision for b in bars)),
        ]
    )
    return hashlib.sha256(text.encode()).hexdigest()[:32]


class IndicatorService:
    def __init__(
        self,
        bars: BarSource,
        *,
        anchors: AnchorOf | None = None,
        anchor_loader: AnchorLoader | None = None,
    ) -> None:
        self._bars = bars
        self._anchors = anchors  # VWAP session anchors; None = not available for this market
        self._anchor_loader = anchor_loader

    async def calculate(
        self,
        instrument_id: uuid.UUID,
        *,
        timeframe_seconds: int,
        requests: Sequence[IndicatorRequest],
        start_ns: int,
        end_ns: int,
        session_policy: Any,
        adjustment_mode: str = "RAW",
    ) -> IndicatorBundle:
        if not start_ns < end_ns:
            raise ValueError("start must be before end")
        if adjustment_mode != "RAW":
            # M4 hands indicators RAW bars only. Stamping another mode on numbers computed from RAW
            # bars (it goes into the spec hash) would make the result claim a lineage it does not
            # have, which M6's "every result can be traced" rule forbids.
            raise IndicatorRequestError(
                [FieldError("*", "adjustment_mode", "indicators are calculated from RAW bars only")]
            )
        specs = [
            IndicatorSpec(
                s.indicator_id,
                s.algorithm_version,
                s.parameters,
                s.source,
                timeframe_seconds,
                str(getattr(session_policy, "value", session_policy)),
                adjustment_mode,
                s.compatibility_profile,
            )
            for s in _validate(requests, timeframe_seconds)
        ]
        preroll_bars = max(
            (ALGORITHMS[s.indicator_id].recommended_preroll(dict(s.parameters)) for s in specs),
            default=0,
        )
        # an anchored VWAP must read back to where the first visible bar's accumulation began
        preroll_ns = (
            max(
                (
                    preroll_seconds(dict(s.parameters), start_ns)
                    for s in specs
                    if ALGORITHMS[s.indicator_id].needs_anchors
                ),
                default=0,
            )
            * NS_PER_SECOND
        )
        bars_result = await self._load(
            instrument_id,
            timeframe_seconds,
            start_ns,
            end_ns,
            session_policy,
            preroll_bars,
            preroll_ns,
        )
        if bars_result.source is None or not bars_result.bars:
            return IndicatorBundle(
                instrument_id,
                timeframe_seconds,
                None,
                bars_result.unavailable_reason or "no bars are stored for this range",
                None,
                ENGINE_VERSION,
                "float64",
                [self._empty(request, spec) for request, spec in zip(requests, specs, strict=True)],
            )
        bars = bars_result.bars
        gaps = [(g.start_ns, g.end_ns) for g in bars_result.gaps]
        anchors = self._anchors
        if (
            anchors is None
            and self._anchor_loader is not None
            and any(ALGORITHMS[s.indicator_id].needs_anchors for s in specs)
        ):
            anchors = await self._anchor_loader(
                instrument_id, bars[0].bar_start_ns, bars[-1].bar_start_ns
            )
        series = [
            self._run(request, spec, bars, gaps, start_ns, end_ns, anchors)
            for request, spec in zip(requests, specs, strict=True)
        ]
        total = sum(len(s.points) * len(s.outputs) for s in series)
        if total > MAX_RESULT_POINTS:
            raise ResultTooLargeError(
                f"{total} points exceed the interactive limit of {MAX_RESULT_POINTS}"
            )
        source = bars_result.source
        return IndicatorBundle(
            instrument_id,
            timeframe_seconds,
            (source.provider_id, source.feed_id, source.quality.value),
            None,
            digest_of_bars(bars),
            ENGINE_VERSION,
            "float64",
            series,
        )

    async def load_bars(
        self,
        instrument_id: uuid.UUID,
        timeframe_seconds: int,
        *,
        start_ns: int,
        end_ns: int,
        session_policy: Any,
        preroll_bars: int,
        preroll_ns: int = 0,
    ) -> BarsResult:
        """The bars of a range plus the hidden pre-roll, as M4 holds them (the live hub seeds from
        this, with the same widening of the window as a REST request)."""

        return await self._load(
            instrument_id,
            timeframe_seconds,
            start_ns,
            end_ns,
            session_policy,
            preroll_bars,
            preroll_ns,
        )

    async def _load(
        self,
        instrument_id: uuid.UUID,
        timeframe_seconds: int,
        start_ns: int,
        end_ns: int,
        session_policy: Any,
        preroll_bars: int,
        preroll_ns: int = 0,
    ) -> BarsResult:
        """Ask M4 for the visible range plus enough earlier bars. Closures (nights, weekends)
        mean a bar count is not a time span, so the window widens until the pre-roll is met or
        M4 has nothing older."""

        result: BarsResult | None = None
        span = timeframe_seconds * NS_PER_SECOND
        for margin in PREROLL_TIME_MARGINS:
            wanted_start = max(0, start_ns - max(preroll_bars * span * margin, preroll_ns))
            result = await self._bars.get_bars(
                instrument_id,
                timeframe_seconds=timeframe_seconds,
                start_ns=wanted_start,
                end_ns=end_ns,
                session_policy=session_policy,
                limit=MAX_INPUT_BARS,
            )
            before = sum(1 for b in result.bars if b.bar_start_ns < start_ns)
            if before >= preroll_bars or wanted_start == 0 or result.source is None:
                break
        assert result is not None  # noqa: S101 - the loop runs at least once
        return result

    def _empty(self, request: IndicatorRequest, spec: IndicatorSpec) -> IndicatorSeriesResult:
        definition = ALGORITHMS[spec.indicator_id]
        params = dict(spec.parameters)
        return IndicatorSeriesResult(
            request.instance_id,
            spec.indicator_id,
            f"{spec.indicator_id}/{definition.version}",
            spec.spec_hash,
            spec.compatibility_profile.value,
            definition.outputs,
            [],
            WarmupInfo(None, definition.minimum_lookback(params), 0),
            SeriesQuality("CLEAN", False, False),
        )

    def _run(
        self,
        request: IndicatorRequest,
        spec: IndicatorSpec,
        bars: Sequence[MarketBar],
        gaps: list[tuple[int, int]],
        start_ns: int,
        end_ns: int,
        anchors: AnchorOf | None = None,
    ) -> IndicatorSeriesResult:
        definition = ALGORITHMS[spec.indicator_id]
        params = dict(spec.parameters)
        empty = self._empty(request, spec)
        try:
            if definition.needs_anchors and anchors is None:
                raise UnsupportedSeriesError(
                    "session anchors for this market are not available yet"
                )
            anchor_of: AnchorOf = anchors or _no_anchors
            indicator = IncrementalIndicator(spec, anchors=anchor_of, gaps=gaps)
            indicator.seed(bars)
            all_points = indicator.points()
        except (UnsupportedSeriesError, ProfileNotSupportedError, IndicatorParameterError) as exc:
            return IndicatorSeriesResult(
                empty.instance_id,
                empty.indicator_id,
                empty.algorithm_version,
                empty.spec_hash,
                empty.compatibility_profile,
                empty.outputs,
                [],
                empty.warmup,
                empty.quality,
                error=str(exc),
            )
        visible = [p for p in all_points if start_ns <= p.time_ns < end_ns]
        first_valid = next(
            (p.time_ns for p in all_points if _has_any_value(p)),
            None,
        )
        tainted = any(p.state is IndicatorPointState.TAINTED_INPUT_GAP for p in visible)
        return IndicatorSeriesResult(
            request.instance_id,
            spec.indicator_id,
            f"{spec.indicator_id}/{definition.version}",
            spec.spec_hash,
            spec.compatibility_profile.value,
            definition.outputs,
            visible,
            WarmupInfo(first_valid, definition.minimum_lookback(params), len(bars)),
            SeriesQuality(
                "TAINTED_INPUT_GAP" if tainted else "CLEAN",
                any(p.contains_provisional_bar for p in visible),
                any(p.contains_revised_bar for p in visible),
            ),
        )


def _has_any_value(point: IndicatorPoint) -> bool:
    return any(v is not None for v in point.values.values())


def _no_anchors(bars: Sequence[MarketBar]) -> Sequence[Hashable]:
    raise UnsupportedSeriesError("session anchors for this market are not available yet")
