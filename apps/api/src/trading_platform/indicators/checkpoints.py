"""Checkpoints of recursive indicator state (M6.74-M6.76): a derived cache, never market data.

A recursive indicator (EMA, RMA, RSI, ATR, MACD, DMI/ADX) or a cumulative one (VWAP, OBV) needs
the whole history before a bar to know that bar's value. A checkpoint is the saved state of its
steppers (``recursion.py``) at one bar, so a later calculation, or a revision of a later bar, starts
from there instead of from the first bar. Because the batch kernels are built from the same steppers
(M6.83), a run resumed from a checkpoint gives bit-identical numbers: the tests compare them with
``==``, not with a tolerance.

What makes a checkpoint usable is exactly what M6.76 lists, and nothing else is trusted:

* the same indicator spec (so the same parameters and source), the same algorithm version,
* the same M4 market-data build id, session policy and adjustment mode,
* a checkpoint no later than the first bar that changed, and
* an intact record: the state is fingerprinted when it is made and checked when it is read, and a
  state its stepper cannot parse is refused (M6.283), never repaired.

Anything else is a recalculation from an earlier checkpoint or from the start. A checkpoint that is
refused is dropped from the store and counted; the calculation still succeeds.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from trading_platform.indicators.kernels import (
    CompatibilityProfile,
    IndicatorParameterError,
    PointState,
    StatefulSeries,
    require_volume,
)
from trading_platform.indicators.recursion import (
    BEFORE_ANCHOR,
    AtrStepper,
    CheckpointStateError,
    DmiStepper,
    MacdStepper,
    MeanSeededSmoother,
    ObvStepper,
    RsiStepper,
    State,
    VwapStepper,
    ema_stepper,
    rma_stepper,
)
from trading_platform.indicators.registry import BarColumns, UnsupportedSeriesError

DEFAULT_CHECKPOINT_EVERY = 1024  # M6.75: every 1024 valid bars for long recursive series
STATE_FORMAT = 1

Outputs = dict[str, float | None]


class CheckpointRejectedError(ValueError):
    """The checkpoint cannot be used for this calculation; ``reason`` says why (it is counted)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# -- pipelines: one indicator as a stepper over bar rows -----------------------------------------
class Pipeline:
    """An indicator as steppers: ``step`` reads bar ``i`` and answers every output at that bar."""

    kind: str
    outputs: tuple[str, ...]

    def step(self, columns: BarColumns, source: Sequence[float] | None, i: int) -> Outputs:
        raise NotImplementedError

    def state(self) -> State:
        raise NotImplementedError

    def point_state(self, outputs: Outputs) -> PointState | None:
        """A non-default state for the first output (VWAP before any volume), else None."""

        return None


class _SmootherPipeline(Pipeline):
    outputs = ("value",)

    def __init__(self, stepper: MeanSeededSmoother) -> None:
        self.stepper = stepper
        self.kind = "rma" if stepper.wilder else "ema"

    def step(self, columns: BarColumns, source: Sequence[float] | None, i: int) -> Outputs:
        assert source is not None  # noqa: S101 - the engine supplies the source this indicator needs
        return {"value": self.stepper.update(source[i])}

    def state(self) -> State:
        return self.stepper.state()


class _RsiPipeline(Pipeline):
    kind = "rsi"
    outputs = ("value",)

    def __init__(self, stepper: RsiStepper) -> None:
        self.stepper = stepper

    def step(self, columns: BarColumns, source: Sequence[float] | None, i: int) -> Outputs:
        assert source is not None  # noqa: S101
        return {"value": self.stepper.update(source[i])}

    def state(self) -> State:
        return self.stepper.state()


class _MacdPipeline(Pipeline):
    kind = "macd"
    outputs = ("macd", "signal", "histogram")

    def __init__(self, stepper: MacdStepper) -> None:
        self.stepper = stepper

    def step(self, columns: BarColumns, source: Sequence[float] | None, i: int) -> Outputs:
        assert source is not None  # noqa: S101
        line, signal, histogram = self.stepper.update(source[i])
        return {"macd": line, "signal": signal, "histogram": histogram}

    def state(self) -> State:
        return self.stepper.state()


class _AtrPipeline(Pipeline):
    kind = "atr"
    outputs = ("value",)

    def __init__(self, stepper: AtrStepper, normalized: bool) -> None:
        self.stepper = stepper
        self.normalized = normalized
        if normalized:
            self.kind = "natr"

    def step(self, columns: BarColumns, source: Sequence[float] | None, i: int) -> Outputs:
        value = self.stepper.update(columns.high[i], columns.low[i], columns.close[i])
        if self.normalized and value is not None:
            close = columns.close[i]
            value = None if close == 0.0 else 100.0 * value / close
        return {"value": value}

    def state(self) -> State:
        return {"atr": self.stepper.state(), "normalized": self.normalized}


class _DmiPipeline(Pipeline):
    kind = "dmi"
    outputs = ("plus_di", "minus_di", "adx")

    def __init__(self, stepper: DmiStepper) -> None:
        self.stepper = stepper

    def step(self, columns: BarColumns, source: Sequence[float] | None, i: int) -> Outputs:
        plus, minus, _dx, adx = self.stepper.update(
            columns.high[i], columns.low[i], columns.close[i]
        )
        return {"plus_di": plus, "minus_di": minus, "adx": adx}

    def state(self) -> State:
        return self.stepper.state()


class _ObvPipeline(Pipeline):
    kind = "obv"
    outputs = ("value",)

    def __init__(self, stepper: ObvStepper) -> None:
        self.stepper = stepper

    def step(self, columns: BarColumns, source: Sequence[float] | None, i: int) -> Outputs:
        if columns.volume is None:
            raise UnsupportedSeriesError("this indicator requires volume and the series has none")
        require_volume(columns.volume[i])
        return {"value": self.stepper.update(columns.close[i], columns.volume[i])}

    def state(self) -> State:
        return self.stepper.state()


class _VwapPipeline(Pipeline):
    kind = "vwap"
    outputs = ("value",)

    def __init__(self, stepper: VwapStepper) -> None:
        self.stepper = stepper
        self._before_anchor = False

    def step(self, columns: BarColumns, source: Sequence[float] | None, i: int) -> Outputs:
        if columns.anchors is None:
            raise UnsupportedSeriesError("VWAP needs an anchor id per bar from M4 session data")
        if columns.volume is None:
            raise UnsupportedSeriesError("this indicator requires volume and the series has none")
        require_volume(columns.volume[i])
        self._before_anchor = columns.anchors[i] == BEFORE_ANCHOR
        value = self.stepper.update(
            columns.high[i], columns.low[i], columns.close[i], columns.volume[i], columns.anchors[i]
        )
        return {"value": value}

    def state(self) -> State:
        return self.stepper.state()

    def point_state(self, outputs: Outputs) -> PointState | None:
        if outputs["value"] is not None:
            return None
        return PointState.WARMUP if self._before_anchor else PointState.UNAVAILABLE_VOLUME


def pipeline_for(
    indicator_id: str, parameters: Mapping[str, Any], profile: CompatibilityProfile
) -> Pipeline | None:
    """The resumable form of an indicator, or None for one that has no state worth saving (a finite
    window recomputes from its own lookback)."""

    if indicator_id == "ema":
        return _SmootherPipeline(ema_stepper(int(parameters["length"])))
    if indicator_id == "rma":
        return _SmootherPipeline(rma_stepper(int(parameters["length"])))
    if indicator_id == "rsi":
        return _RsiPipeline(RsiStepper(int(parameters["length"])))
    if indicator_id == "macd":
        return _MacdPipeline(
            MacdStepper(int(parameters["fast"]), int(parameters["slow"]), int(parameters["signal"]))
        )
    if indicator_id in ("atr", "natr"):
        return _AtrPipeline(AtrStepper(int(parameters["length"])), indicator_id == "natr")
    if indicator_id == "dmi":
        return _DmiPipeline(
            DmiStepper(int(parameters["di_length"]), int(parameters["adx_smoothing"]))
        )
    if indicator_id == "obv":
        return _ObvPipeline(ObvStepper(profile is CompatibilityProfile.TALIB_0_7_1))
    if indicator_id == "vwap":
        return _VwapPipeline(VwapStepper())
    return None


def restore_pipeline(kind: str, state: State) -> Pipeline:
    """Rebuild a pipeline from saved state; a state its stepper cannot parse is refused."""

    try:
        if kind in ("ema", "rma"):
            return _SmootherPipeline(MeanSeededSmoother.from_state(state))
        if kind == "rsi":
            return _RsiPipeline(RsiStepper.from_state(state))
        if kind == "macd":
            return _MacdPipeline(MacdStepper.from_state(state))
        if kind in ("atr", "natr"):
            inner = state.get("atr")
            normalized = state.get("normalized")
            if not isinstance(inner, dict) or not isinstance(normalized, bool):
                raise CheckpointStateError("checkpoint state of an ATR is malformed")
            if normalized != (kind == "natr"):
                raise CheckpointStateError("checkpoint state of an ATR is of the other kind")
            return _AtrPipeline(AtrStepper.from_state(inner), normalized)
        if kind == "dmi":
            return _DmiPipeline(DmiStepper.from_state(state))
        if kind == "obv":
            return _ObvPipeline(ObvStepper.from_state(state))
        if kind == "vwap":
            return _VwapPipeline(VwapStepper.from_state(state))
    except CheckpointStateError as exc:
        raise CheckpointRejectedError(f"the saved state cannot be read: {exc}") from exc
    raise CheckpointRejectedError(f"unknown checkpoint kind {kind!r}")


# -- the checkpoint record -----------------------------------------------------------------------
@dataclass(frozen=True)
class CheckpointContext:
    """Everything that, if different, makes a saved state a state of some other calculation."""

    spec_hash: str
    algorithm_version: str
    instrument_id: uuid.UUID
    timeframe_seconds: int
    market_data_build_id: str
    session_policy: str
    adjustment_mode: str

    def series_key(self) -> tuple[str, str, uuid.UUID, int, str, str]:
        """What a store files checkpoints under: the build id is deliberately NOT in it, so a
        checkpoint of an old build is found and refused (and counted) instead of never seen."""

        return (
            self.spec_hash,
            self.algorithm_version,
            self.instrument_id,
            self.timeframe_seconds,
            self.session_policy,
            self.adjustment_mode,
        )


@dataclass(frozen=True)
class IndicatorCheckpoint:
    context: CheckpointContext
    bar_start_ns: int  # the LAST bar the state includes
    bars_consumed: int  # how many bars (from the first one this series was calculated over)
    kind: str
    state: State
    fingerprint: str = field(default="")

    def sealed(self) -> IndicatorCheckpoint:
        return replace(self, fingerprint=self._digest())

    def _digest(self) -> str:
        payload = {
            "format": STATE_FORMAT,
            "context": [
                self.context.spec_hash,
                self.context.algorithm_version,
                str(self.context.instrument_id),
                self.context.timeframe_seconds,
                self.context.market_data_build_id,
                self.context.session_policy,
                self.context.adjustment_mode,
            ],
            "bar_start_ns": self.bar_start_ns,
            "bars_consumed": self.bars_consumed,
            "kind": self.kind,
            "state": self.state,
        }
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def verify(self, expected: CheckpointContext) -> None:
        """Raises ``CheckpointRejectedError`` unless this record is intact AND belongs to this
        calculation (M6.76)."""

        if not self.fingerprint or self.fingerprint != self._digest():
            raise CheckpointRejectedError("the checkpoint failed its integrity check")
        mine = self.context
        if mine.spec_hash != expected.spec_hash:
            raise CheckpointRejectedError("the indicator parameters changed")
        if mine.algorithm_version != expected.algorithm_version:
            raise CheckpointRejectedError("the indicator algorithm version changed")
        if mine.market_data_build_id != expected.market_data_build_id:
            raise CheckpointRejectedError("the market data build changed")
        if mine.session_policy != expected.session_policy:
            raise CheckpointRejectedError("the session policy changed")
        if mine.adjustment_mode != expected.adjustment_mode:
            raise CheckpointRejectedError("the adjustment mode changed")
        if (mine.instrument_id, mine.timeframe_seconds) != (
            expected.instrument_id,
            expected.timeframe_seconds,
        ):
            raise CheckpointRejectedError("the checkpoint belongs to another series")


# -- running with checkpoints --------------------------------------------------------------------
@dataclass
class ResumableRun:
    outputs: dict[str, list[float | None]]
    states: list[PointState | None]  # first-output state per bar (None = the default one)
    checkpoints: list[IndicatorCheckpoint]
    start_index: int  # first bar index calculated (0 for a full run)


def run_pipeline(
    pipeline: Pipeline,
    columns: BarColumns,
    source: Sequence[float] | None,
    context: CheckpointContext,
    bar_starts: Sequence[int],
    *,
    first_bar: int = 0,
    bars_before: int = 0,
    every: int = DEFAULT_CHECKPOINT_EVERY,
) -> ResumableRun:
    """Step ``pipeline`` over bars ``first_bar..`` of ``columns`` and take a checkpoint after every
    ``every``-th bar counted from the series start (``bars_before`` bars were consumed already)."""

    if every < 1:
        raise IndicatorParameterError("a checkpoint interval must be at least 1 bar")
    if len(bar_starts) != len(columns):
        raise IndicatorParameterError("every bar needs its start time")
    outputs: dict[str, list[float | None]] = {name: [] for name in pipeline.outputs}
    states: list[PointState | None] = []
    checkpoints: list[IndicatorCheckpoint] = []
    for i in range(first_bar, len(columns)):
        answer = pipeline.step(columns, source, i)
        for name in pipeline.outputs:
            outputs[name].append(answer[name])
        states.append(pipeline.point_state(answer))
        consumed = bars_before + (i - first_bar) + 1
        if consumed % every == 0:
            checkpoints.append(
                IndicatorCheckpoint(
                    context, bar_starts[i], consumed, pipeline.kind, pipeline.state()
                ).sealed()
            )
    return ResumableRun(outputs, states, checkpoints, first_bar)


def as_stateful(run: ResumableRun, name: str) -> StatefulSeries:
    values = run.outputs[name]
    if name == next(iter(run.outputs)) and any(s is not None for s in run.states):
        states = [
            s if s is not None else (PointState.WARMUP if v is None else PointState.VALID)
            for s, v in zip(run.states, values, strict=True)
        ]
    else:
        states = [PointState.WARMUP if v is None else PointState.VALID for v in values]
    return StatefulSeries(list(values), states)


# -- the cache -----------------------------------------------------------------------------------
@dataclass
class CheckpointStats:
    stored: int = 0
    hits: int = 0
    misses: int = 0
    rejected: dict[str, int] = field(default_factory=dict)
    evicted: int = 0


SeriesKey = tuple[str, str, uuid.UUID, int, str, str]


class CheckpointStore:
    """A bounded in-process cache of checkpoints (M6.74: derived, not canonical; M6.288: memory
    bounded). Oldest entries leave first. Nothing here is persisted: after a restart the series is
    recalculated from M4 bars and the cache refills (M6.284)."""

    def __init__(self, max_checkpoints: int = 4096) -> None:
        if max_checkpoints < 1:
            raise ValueError("a checkpoint store must hold at least one checkpoint")
        self.max_checkpoints = max_checkpoints
        self._entries: OrderedDict[tuple[SeriesKey, int], IndicatorCheckpoint] = OrderedDict()
        self.stats = CheckpointStats()

    def __len__(self) -> int:
        return len(self._entries)

    def put(self, checkpoint: IndicatorCheckpoint) -> None:
        key = (checkpoint.context.series_key(), checkpoint.bar_start_ns)
        self._entries.pop(key, None)
        self._entries[key] = checkpoint
        self.stats.stored += 1
        while len(self._entries) > self.max_checkpoints:
            self._entries.popitem(last=False)
            self.stats.evicted += 1

    def put_all(self, checkpoints: Sequence[IndicatorCheckpoint]) -> None:
        for checkpoint in checkpoints:
            self.put(checkpoint)

    def find(
        self, expected: CheckpointContext, *, before_bar_start_ns: int
    ) -> IndicatorCheckpoint | None:
        """The newest intact checkpoint of this calculation that ends strictly before
        ``before_bar_start_ns`` (a revised bar's start: the state must not include it). A record
        that fails verification is dropped and counted; the search then goes on to an older one."""

        series = expected.series_key()
        candidates = sorted(
            (cp for (key, _), cp in self._entries.items() if key == series),
            key=lambda cp: cp.bar_start_ns,
            reverse=True,
        )
        for checkpoint in candidates:
            if checkpoint.bar_start_ns >= before_bar_start_ns:
                continue
            try:
                checkpoint.verify(expected)
                restore_pipeline(checkpoint.kind, checkpoint.state)  # a state it cannot read
            except CheckpointRejectedError as exc:
                self._entries.pop((series, checkpoint.bar_start_ns), None)
                self.stats.rejected[exc.reason] = self.stats.rejected.get(exc.reason, 0) + 1
                continue
            self.stats.hits += 1
            return checkpoint
        self.stats.misses += 1
        return None

    def invalidate_from(self, series: SeriesKey, bar_start_ns: int) -> int:
        """A bar at or before a checkpoint was revised: that checkpoint and every later one is
        wrong (M6.76: "input bar revision before checkpoint")."""

        doomed = [key for key in self._entries if key[0] == series and key[1] >= bar_start_ns]
        for key in doomed:
            del self._entries[key]
        return len(doomed)

    def clear(self) -> None:
        self._entries.clear()


def resume_or_start(
    store: CheckpointStore,
    expected: CheckpointContext,
    pipeline_factory: Callable[[], Pipeline],
    *,
    changed_from_bar_start_ns: int,
) -> tuple[Pipeline, IndicatorCheckpoint | None]:
    """The pipeline to continue with: restored from the newest usable checkpoint before the first
    changed bar, or a fresh one (None) when there is none."""

    checkpoint = store.find(expected, before_bar_start_ns=changed_from_bar_start_ns)
    if checkpoint is None:
        return pipeline_factory(), None
    return restore_pipeline(checkpoint.kind, checkpoint.state), checkpoint


__all__ = [
    "DEFAULT_CHECKPOINT_EVERY",
    "CheckpointContext",
    "CheckpointRejectedError",
    "CheckpointStore",
    "IndicatorCheckpoint",
    "Pipeline",
    "ResumableRun",
    "pipeline_for",
    "restore_pipeline",
    "resume_or_start",
    "run_pipeline",
]
