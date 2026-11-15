"""Incremental indicator updates: append, revise, recompute plans (M6.77-M6.85).

Correctness before micro-optimisation (M6.78): after a change the affected part is recomputed with
the SAME batch kernels, never patched by a separate formula, so batch and incremental results
cannot drift apart (M6.83). What differs by dependence class is only how much is recomputed:

* finite window: the changed bar and everything after it, from a slice that starts one lookback
  earlier (exact, because the window is the whole dependency);
* recursive (EMA, RMA, RSI, ATR, MACD, ADX): every later value can change, so from the beginning of
  the retained history, or, when a checkpoint store is given (M6.74-M6.76), from the newest intact
  checkpoint BEFORE the changed bar: the saved stepper state continues with the very arithmetic of
  the batch kernels, so the numbers are identical, only the work is smaller;
* cumulative: VWAP from the start of the changed bar's anchor, OBV from the beginning.

A live bar that gets a newer revision is a REVISE, never an append (M6.84).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Hashable, Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from trading_platform.indicators.anchors import anchor_ids
from trading_platform.indicators.bars import (
    Interval,
    bar_flags,
    columns_from_market_bars,
    utc_day_anchors,
)
from trading_platform.indicators.checkpoints import (
    DEFAULT_CHECKPOINT_EVERY,
    CheckpointContext,
    CheckpointStore,
    Pipeline,
    as_stateful,
    pipeline_for,
    resume_or_start,
    run_pipeline,
)
from trading_platform.indicators.engine import compute, prepare, resolve_spec
from trading_platform.indicators.kernels import StatefulSeries
from trading_platform.indicators.quality import IndicatorPoint, build_points
from trading_platform.indicators.registry import ALGORITHMS, Dependence
from trading_platform.indicators.spec import IndicatorSpec
from trading_platform.marketdata.models import MarketBar


class RecomputeKind(StrEnum):
    FINITE_SUFFIX = "FINITE_SUFFIX"
    ANCHOR = "ANCHOR"
    FULL_HISTORY = "FULL_HISTORY"
    CHECKPOINT = "CHECKPOINT"  # a recursive indicator resumed from a saved state


class UpdateOutcome(StrEnum):
    APPLIED = "APPLIED"
    IGNORED_STALE = "IGNORED_STALE"  # revision not newer than the one already applied


class ReconcileRequiredError(LookupError):
    """A revision for a bar this indicator never saw: the caller must reload, not guess."""


@dataclass(frozen=True)
class RecomputePlan:
    kind: RecomputeKind
    from_index: int  # first output index whose value may have changed
    slice_start: int  # first bar the recomputation read
    outcome: UpdateOutcome = UpdateOutcome.APPLIED


AnchorOf = Callable[[Sequence[MarketBar]], Sequence[Hashable]]


@dataclass(frozen=True)
class SeriesIdentity:
    """What a checkpoint is filed under besides the spec: the M4 series and its build."""

    instrument_id: uuid.UUID
    market_data_build_id: str


class IncrementalIndicator:
    def __init__(
        self,
        spec: IndicatorSpec,
        *,
        anchors: AnchorOf = utc_day_anchors,
        gaps: Iterable[Interval] = (),
        has_volume: bool = True,
        checkpoints: CheckpointStore | None = None,
        identity: SeriesIdentity | None = None,
        checkpoint_every: int = DEFAULT_CHECKPOINT_EVERY,
    ) -> None:
        if (checkpoints is None) != (identity is None):
            raise ValueError("checkpoints and the series identity are given together or not at all")
        self.spec = resolve_spec(spec)
        self._checkpoints = checkpoints
        self._identity = identity
        self._every = checkpoint_every
        self._definition = ALGORITHMS[self.spec.indicator_id]
        # the anchor parameter (SESSION, WEEK, ...) decides how coarse each bar's anchor id is
        self._anchors: AnchorOf = (
            anchor_ids(self.spec.parameters, anchors) if self._definition.needs_anchors else anchors
        )
        self._gaps = list(gaps)
        self._has_volume = has_volume
        self._bars: list[MarketBar] = []
        self._outputs: dict[str, StatefulSeries] = {}

    # -- the M6.82 interface --------------------------------------------------------------------
    def seed(self, bars: Sequence[MarketBar]) -> None:
        """Replace all state with a batch calculation over ``bars`` (initial load / reload)."""

        self._bars = list(bars)
        self._forget_checkpoints()  # the bars may differ from the ones the saved states saw
        self._recompute_all()

    def append(self, bar: MarketBar) -> RecomputePlan:
        """A bar LATER than every known bar."""

        if self._bars and bar.bar_start_ns <= self._bars[-1].bar_start_ns:
            raise ValueError("append needs a later bar: an existing bar is revised, not appended")
        self._bars.append(bar)
        return self._recompute_from(len(self._bars) - 1)

    def revise(self, bar: MarketBar) -> RecomputePlan:
        """A newer revision of a KNOWN bar (live bar update, or a late correction)."""

        index = self._index_of(bar.bar_start_ns)
        if index is None:
            raise ReconcileRequiredError(f"no bar starts at {bar.bar_start_ns}")
        if bar.revision <= self._bars[index].revision:
            return RecomputePlan(
                RecomputeKind.FINITE_SUFFIX, index, index, UpdateOutcome.IGNORED_STALE
            )
        self._bars[index] = bar
        self._forget_checkpoints(from_bar_start_ns=bar.bar_start_ns)  # M6.76: a revision
        return self._recompute_from(index)

    def snapshot(self) -> dict[str, StatefulSeries]:
        return {
            name: StatefulSeries(list(series.values), list(series.states))
            for name, series in self._outputs.items()
        }

    # -- results --------------------------------------------------------------------------------
    @property
    def bar_count(self) -> int:
        return len(self._bars)

    @property
    def last_bar_start_ns(self) -> int:
        return self._bars[-1].bar_start_ns

    def index_of(self, start_ns: int) -> int | None:
        return self._index_of(start_ns)

    def latest_values(self) -> dict[str, float | None]:
        """Every output at the newest bar, without building the whole series (a live update must
        cost one bar, not the history)."""

        return {name: series.values[-1] for name, series in self._outputs.items()}

    def points(self) -> list[IndicatorPoint]:
        anchors = self._anchors(self._bars) if self._definition.needs_anchors else None
        return build_points(
            self._definition,
            dict(self.spec.parameters),
            self._outputs,
            [b.bar_start_ns for b in self._bars],
            [b.revision for b in self._bars],
            bar_flags(self._bars, self._gaps),
            anchors,
        )

    # -- internals ------------------------------------------------------------------------------
    def _index_of(self, start_ns: int) -> int | None:
        for index in range(len(self._bars) - 1, -1, -1):
            if self._bars[index].bar_start_ns == start_ns:
                return index
            if self._bars[index].bar_start_ns < start_ns:
                return None
        return None

    def _recompute_all(self) -> None:
        if not self._bars:
            self._outputs = {}
            return
        if self._resumable():
            _, self._outputs = self._run_resumable(0)
            return
        self._outputs = self._run(0)

    # -- checkpoints (M6.74-M6.76) ---------------------------------------------------------------
    def _context(self) -> CheckpointContext | None:
        if self._checkpoints is None or self._identity is None:
            return None
        return CheckpointContext(
            spec_hash=self.spec.spec_hash,
            algorithm_version=self._definition.version,
            instrument_id=self._identity.instrument_id,
            timeframe_seconds=self.spec.timeframe_seconds,
            market_data_build_id=self._identity.market_data_build_id,
            session_policy=self.spec.session_policy,
            adjustment_mode=self.spec.adjustment_mode,
        )

    def _forget_checkpoints(self, from_bar_start_ns: int = 0) -> None:
        context = self._context()
        if context is not None and self._checkpoints is not None:
            self._checkpoints.invalidate_from(context.series_key(), from_bar_start_ns)

    def _resumable(self) -> bool:
        return (
            self._context() is not None
            and pipeline_for(
                self.spec.indicator_id, dict(self.spec.parameters), self.spec.compatibility_profile
            )
            is not None
        )

    def _run_resumable(self, index: int) -> tuple[int, dict[str, StatefulSeries]]:
        """Recalculate from the newest intact checkpoint before bar ``index``. Returns the first bar
        index calculated and the outputs from there. New checkpoints are saved on the way."""

        context = self._context()
        store = self._checkpoints
        assert context is not None and store is not None  # noqa: S101 - guarded by _resumable()

        def fresh() -> Pipeline:
            pipeline = pipeline_for(
                self.spec.indicator_id, dict(self.spec.parameters), self.spec.compatibility_profile
            )
            assert pipeline is not None  # noqa: S101
            return pipeline

        pipeline, saved = resume_or_start(
            store,
            context,
            fresh,
            changed_from_bar_start_ns=self._bars[index].bar_start_ns,
        )
        start, before = 0, 0
        if saved is not None:
            position = self._index_of(saved.bar_start_ns)
            if position is None or position >= index:
                # the bar it ended on is gone from what is held: it cannot be continued from
                pipeline = fresh()
            else:
                start, before = position + 1, saved.bars_consumed
        window = self._bars[start:]
        anchors = self._anchors(window) if self._definition.needs_anchors else None
        columns = columns_from_market_bars(window, anchors, has_volume=self._has_volume)
        _, _, source = prepare(self.spec, columns)
        run = run_pipeline(
            pipeline,
            columns,
            source,
            context,
            [bar.bar_start_ns for bar in window],
            bars_before=before,
            every=self._every,
        )
        store.put_all(run.checkpoints)
        return start, {name: as_stateful(run, name) for name in run.outputs}

    def _slice_start(self, index: int) -> tuple[RecomputeKind, int]:
        dependence = self._definition.dependence
        params = dict(self.spec.parameters)
        if dependence is Dependence.FINITE_WINDOW:
            lookback = self._definition.minimum_lookback(params)
            return RecomputeKind.FINITE_SUFFIX, max(0, index - lookback + 1)
        if dependence is Dependence.CUMULATIVE and self._definition.needs_anchors:
            anchors = self._anchors(self._bars)
            start = index
            while start > 0 and anchors[start - 1] == anchors[index]:
                start -= 1
            return RecomputeKind.ANCHOR, start
        return RecomputeKind.FULL_HISTORY, 0

    def _recompute_from(self, index: int) -> RecomputePlan:
        kind, start = self._slice_start(index)
        if self._resumable() and self._definition.dependence is not Dependence.FINITE_WINDOW:
            start, fresh = self._run_resumable(index)
            kind = RecomputeKind.CHECKPOINT if start > 0 else kind
        else:
            fresh = self._run(start)
        offset = index - start
        size = len(self._bars)
        for name, series in fresh.items():
            target = self._outputs.setdefault(name, StatefulSeries([], []))
            while len(target.values) < size:
                target.values.append(None)
                target.states.append(series.states[0])
            for position in range(offset, len(series.values)):
                target.values[start + position] = series.values[position]
                target.states[start + position] = series.states[position]
        return RecomputePlan(kind, index, start)

    def _run(self, start: int) -> dict[str, StatefulSeries]:
        window = self._bars[start:]
        anchors = self._anchors(window) if self._definition.needs_anchors else None
        columns = columns_from_market_bars(window, anchors, has_volume=self._has_volume)
        return compute(self.spec, columns).outputs
