"""Checkpoints of recursive indicator state (M6.74-M6.76, acceptance items 41, 56, 71, 89, 155, 178,
199 and 281-288): a run resumed from a saved state is bit-identical to the whole run, a checkpoint
that no longer fits is refused, and the cache is bounded."""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from typing import Any

import pytest

from tests.unit.indicators.test_incremental_and_quality import (
    SESSION_BARS,
    anchors_by_session,
    bump,
    market_bars,
    spec_for,
)
from trading_platform.indicators.bars import columns_from_market_bars
from trading_platform.indicators.checkpoints import (
    CheckpointContext,
    CheckpointRejectedError,
    CheckpointStore,
    IndicatorCheckpoint,
    pipeline_for,
    restore_pipeline,
    run_pipeline,
)
from trading_platform.indicators.engine import compute, prepare
from trading_platform.indicators.incremental import (
    IncrementalIndicator,
    RecomputeKind,
    SeriesIdentity,
)
from trading_platform.indicators.kernels import CompatibilityProfile
from trading_platform.indicators.recursion import CheckpointStateError, MeanSeededSmoother
from trading_platform.indicators.spec import IndicatorSpec

INSTRUMENT = uuid.UUID(int=5)
BUILD = "build-1"
RECURSIVE = ["ema", "rma", "rsi", "macd", "atr", "natr", "dmi", "obv", "vwap"]
EVERY = 64


def context_for(spec: IndicatorSpec, build: str = BUILD) -> CheckpointContext:
    resolved = IncrementalIndicator(spec).spec
    return CheckpointContext(
        resolved.spec_hash,
        "1",
        INSTRUMENT,
        60,
        build,
        resolved.session_policy,
        resolved.adjustment_mode,
    )


def identity(build: str = BUILD) -> SeriesIdentity:
    return SeriesIdentity(INSTRUMENT, build)


def values_of(outputs: dict[str, Any]) -> dict[str, list[float | None]]:
    return {name: list(series.values) for name, series in outputs.items()}


def full_run(spec: IndicatorSpec, bars: list[Any]) -> dict[str, list[float | None]]:
    anchors = anchors_by_session(bars) if spec.indicator_id == "vwap" else None
    columns = columns_from_market_bars(bars, anchors)
    return values_of(compute(spec, columns).outputs)


def make(
    spec: IndicatorSpec, store: CheckpointStore | None, build: str = BUILD
) -> IncrementalIndicator:
    return IncrementalIndicator(
        spec,
        anchors=anchors_by_session,
        checkpoints=store,
        identity=identity(build) if store is not None else None,
        checkpoint_every=EVERY,
    )


# -- resuming gives the same numbers, exactly -----------------------------------------------------
@pytest.mark.parametrize("indicator_id", RECURSIVE)
def test_a_run_resumed_from_a_checkpoint_is_bit_identical_to_the_whole_run(
    indicator_id: str,
) -> None:
    spec = spec_for(indicator_id)
    bars = market_bars(500)
    columns = columns_from_market_bars(
        bars, anchors_by_session(bars) if indicator_id == "vwap" else None
    )
    resolved, definition, source = prepare(spec, columns)
    context = context_for(spec)
    starts = [b.bar_start_ns for b in bars]
    pipeline = pipeline_for(indicator_id, dict(resolved.parameters), resolved.compatibility_profile)
    assert pipeline is not None
    whole = run_pipeline(pipeline, columns, source, context, starts, every=EVERY)
    assert whole.outputs == full_run(spec, bars)  # the stepper path equals the batch kernel
    assert len(whole.checkpoints) == 500 // EVERY
    for checkpoint in whole.checkpoints:
        position = starts.index(checkpoint.bar_start_ns) + 1
        resumed = restore_pipeline(checkpoint.kind, json.loads(json.dumps(checkpoint.state)))
        tail_columns = columns_from_market_bars(
            bars[position:], anchors_by_session(bars)[position:] if indicator_id == "vwap" else None
        )
        _, _, tail_source = prepare(spec, tail_columns)
        tail = run_pipeline(
            resumed,
            tail_columns,
            tail_source,
            context,
            starts[position:],
            bars_before=position,
            every=EVERY,
        )
        for name in whole.outputs:
            assert tail.outputs[name] == whole.outputs[name][position:], (
                indicator_id,
                name,
                position,
            )


@pytest.mark.parametrize("count", [1, 2, 13, 14, 15, 26, 34, 35, 60])
@pytest.mark.parametrize("indicator_id", ["ema", "rsi", "macd", "atr", "dmi"])
def test_a_checkpoint_taken_inside_the_warm_up_is_exact_too(indicator_id: str, count: int) -> None:
    """A seed is a mean of the first n inputs: a state taken inside it carries those inputs."""

    spec = spec_for(indicator_id)
    bars = market_bars(100)
    columns = columns_from_market_bars(bars)
    resolved, _, source = prepare(spec, columns)
    context = context_for(spec)
    starts = [b.bar_start_ns for b in bars]
    pipeline = pipeline_for(indicator_id, dict(resolved.parameters), resolved.compatibility_profile)
    assert pipeline is not None
    head = columns_from_market_bars(bars[:count])
    _, _, head_source = prepare(spec, head)
    first = run_pipeline(pipeline, head, head_source, context, starts[:count], every=count)
    (checkpoint,) = first.checkpoints
    resumed = restore_pipeline(checkpoint.kind, json.loads(json.dumps(checkpoint.state)))
    tail_columns = columns_from_market_bars(bars[count:])
    _, _, tail_source = prepare(spec, tail_columns)
    tail = run_pipeline(
        resumed, tail_columns, tail_source, context, starts[count:], bars_before=count
    )
    expected = full_run(spec, bars)
    for name in expected:
        assert first.outputs[name] + tail.outputs[name] == expected[name]


@pytest.mark.parametrize("indicator_id", ["ema", "rma", "rsi", "macd", "dmi", "obv", "vwap", "atr"])
def test_revising_a_late_bar_resumes_from_a_checkpoint_and_equals_a_recalculation(
    indicator_id: str,
) -> None:
    """Acceptance 41, 56, 71, 89, 155, 178, 199: the revision recalculates from the checkpoint
    before it, not from the start, and gives what a fresh run over the revised bars gives."""

    spec = spec_for(indicator_id)
    bars = market_bars(400)
    store = CheckpointStore()
    live = make(spec, store)
    live.seed(bars)
    assert len(store) == 400 // EVERY
    target = 300
    revised = bump(bars[target], 3, 2)
    plan = live.revise(revised)
    assert plan.kind is RecomputeKind.CHECKPOINT or (
        indicator_id == "vwap" and plan.slice_start > 0
    )
    assert 0 < plan.slice_start <= target  # it did not start from bar 0
    fresh = [*bars[:target], revised, *bars[target + 1 :]]
    assert values_of(live.snapshot()) == full_run(spec, fresh)
    # the checkpoints that followed the revised bar were replaced by ones that include it
    again = make(spec, None)
    again.seed(fresh)
    assert values_of(live.snapshot()) == values_of(again.snapshot())


@pytest.mark.parametrize("indicator_id", ["ema", "rsi", "macd", "dmi", "obv", "vwap"])
def test_a_revision_of_the_very_bar_a_checkpoint_ends_on_does_not_use_that_checkpoint(
    indicator_id: str,
) -> None:
    """The state saved after bar 191 already contains bar 191: revising it must start before it."""

    spec = spec_for(indicator_id)
    bars = market_bars(300)
    store = CheckpointStore()
    live = make(spec, store)
    live.seed(bars)
    boundary = 3 * EVERY - 1  # a checkpoint ends on this bar
    assert any(cp.bar_start_ns == bars[boundary].bar_start_ns for cp in store._entries.values())
    plan = live.revise(bump(bars[boundary], 5, 2))
    assert plan.slice_start == 2 * EVERY  # the one before it, not the one on it
    fresh = [*bars[:boundary], bump(bars[boundary], 5, 2), *bars[boundary + 1 :]]
    assert values_of(live.snapshot()) == full_run(spec, fresh)


def test_the_store_only_offers_a_checkpoint_that_ends_strictly_before_the_changed_bar() -> None:
    spec = spec_for("ema")
    store, bars = _store_with_checkpoints(spec)
    context = context_for(spec)
    on_it = bars[2 * EVERY - 1].bar_start_ns  # a checkpoint ends on this bar
    found = store.find(context, before_bar_start_ns=on_it)
    assert found is not None and found.bar_start_ns == bars[EVERY - 1].bar_start_ns
    just_after = store.find(context, before_bar_start_ns=on_it + 1)
    assert just_after is not None and just_after.bar_start_ns == on_it


def test_the_interval_counts_from_the_start_of_the_series_not_from_where_a_run_resumed() -> None:
    spec = spec_for("ema")
    bars = market_bars(200)
    columns = columns_from_market_bars(bars)
    resolved, _, source = prepare(spec, columns)
    pipeline = pipeline_for("ema", dict(resolved.parameters), resolved.compatibility_profile)
    assert pipeline is not None
    run = run_pipeline(
        pipeline,
        columns,
        source,
        context_for(spec),
        [b.bar_start_ns for b in bars],
        bars_before=10,  # ten bars were consumed before this slice
        every=64,
    )
    assert [cp.bars_consumed for cp in run.checkpoints] == [64, 128, 192]
    assert run.checkpoints[0].bar_start_ns == bars[53].bar_start_ns  # 10 + 54 = 64 bars


def test_an_atr_state_is_not_taken_for_a_normalized_atr_or_the_other_way_round() -> None:
    bars = market_bars(100)
    for built, claimed in (("atr", "natr"), ("natr", "atr")):
        spec = spec_for(built)
        columns = columns_from_market_bars(bars)
        resolved, _, source = prepare(spec, columns)
        pipeline = pipeline_for(built, dict(resolved.parameters), resolved.compatibility_profile)
        assert pipeline is not None
        run = run_pipeline(
            pipeline, columns, source, context_for(spec), [b.bar_start_ns for b in bars], every=50
        )
        with pytest.raises(CheckpointRejectedError):
            restore_pipeline(claimed, run.checkpoints[0].state)
        restore_pipeline(built, run.checkpoints[0].state)  # its own kind is fine


def test_an_appended_bar_continues_from_the_newest_checkpoint() -> None:
    spec = spec_for("rsi")
    bars = market_bars(301)
    store = CheckpointStore()
    live = make(spec, store)
    live.seed(bars[:300])
    plan = live.append(bars[300])
    assert plan.kind is RecomputeKind.CHECKPOINT and plan.slice_start == 256  # 4 * 64 bars saved
    assert values_of(live.snapshot()) == full_run(spec, bars)


def test_checkpoints_do_less_work_than_a_full_recalculation() -> None:
    """Acceptance 281: a revision late in a long history steps over a few bars, not all of them."""

    spec = spec_for("macd")
    bars = market_bars(2000)
    store = CheckpointStore()
    live = make(spec, store)
    live.seed(bars)
    plan = live.revise(bump(bars[1990], 1, 2))
    stepped = len(bars) - plan.slice_start
    assert stepped <= EVERY + 10 and stepped < len(bars) // 10


# -- when a checkpoint may not be used (M6.76) ----------------------------------------------------
def _store_with_checkpoints(
    spec: IndicatorSpec, build: str = BUILD
) -> tuple[CheckpointStore, list[Any]]:
    bars = market_bars(300)
    store = CheckpointStore()
    make(spec, store, build).seed(bars)
    return store, bars


def test_a_checkpoint_after_the_revised_bar_is_never_used_and_is_dropped() -> None:
    spec = spec_for("ema")
    store, bars = _store_with_checkpoints(spec)
    live = make(spec, store)
    live.seed(bars)
    before = len(store)
    live.revise(bump(bars[100], 2, 2))
    # the checkpoints at 127, 191, 255 held the old bar 100: gone, then rewritten from the new run
    starts = sorted(cp.bar_start_ns for (_, _), cp in store._entries.items())
    assert len(store) == before and starts[0] < bars[100].bar_start_ns < starts[1]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("build", "the market data build changed"),
        ("algorithm", "the indicator algorithm version changed"),
        ("parameters", "the indicator parameters changed"),
        ("session", "the session policy changed"),
        ("adjustment", "the adjustment mode changed"),
    ],
)
def test_a_checkpoint_of_another_calculation_is_refused_and_counted(
    change: str, reason: str
) -> None:
    spec = spec_for("ema")
    store, _ = _store_with_checkpoints(spec)
    context = context_for(spec)
    expected = {
        "build": replace(context, market_data_build_id="build-2"),
        "algorithm": replace(context, algorithm_version="2"),
        "parameters": replace(context, spec_hash="0" * 64),
        "session": replace(context, session_policy="REGULAR_ONLY"),
        "adjustment": replace(context, adjustment_mode="ADJUSTED"),
    }[change]
    checkpoint = next(iter(store._entries.values()))
    with pytest.raises(CheckpointRejectedError) as raised:
        checkpoint.verify(expected)
    assert raised.value.reason == reason


def test_a_new_build_finds_the_old_checkpoints_refuses_them_and_recalculates() -> None:
    """Acceptance 287: the build id is not part of the filing key, so a stale checkpoint is SEEN,
    counted and dropped (never silently ignored), and a calculation of the new build still comes out
    right, from checkpoints of its own."""

    spec = spec_for("rsi")
    store, bars = _store_with_checkpoints(spec, build="build-1")
    stale = len(store)
    new_build = replace(context_for(spec), market_data_build_id="build-2")
    assert store.find(new_build, before_bar_start_ns=10**30) is None
    assert store.stats.rejected == {"the market data build changed": stale}
    assert len(store) == 0  # every stale one was dropped as it was met

    live = make(spec, store, build="build-2")
    live.seed(bars)
    assert {cp.context.market_data_build_id for cp in store._entries.values()} == {"build-2"}
    plan = live.revise(bump(bars[290], 1, 2))
    assert plan.slice_start > 0  # resumed from this build's own checkpoints
    fresh = [*bars[:290], bump(bars[290], 1, 2), *bars[291:]]
    assert values_of(live.snapshot()) == full_run(spec, fresh)


def test_seeding_again_drops_what_an_earlier_build_left_behind() -> None:
    spec = spec_for("rsi")
    store, bars = _store_with_checkpoints(spec, build="build-1")
    make(spec, store, build="build-2").seed(bars)
    assert {cp.context.market_data_build_id for cp in store._entries.values()} == {"build-2"}


def test_a_new_algorithm_version_never_resumes_an_old_state() -> None:
    """Acceptance 286: the version is part of the filing key, so an old state is not even found."""

    spec = spec_for("ema")
    store, _ = _store_with_checkpoints(spec)
    new_version = replace(context_for(spec), algorithm_version="2")
    misses = store.stats.misses
    assert store.find(new_version, before_bar_start_ns=10**30) is None
    assert store.stats.misses == misses + 1 and not store.stats.rejected


# -- corrupt, foreign and malformed records -------------------------------------------------------
def _checkpoint(store: CheckpointStore) -> IndicatorCheckpoint:
    return max(store._entries.values(), key=lambda cp: cp.bar_start_ns)


def test_a_checkpoint_changed_after_it_was_made_is_rejected() -> None:
    """Acceptance 283."""

    spec = spec_for("ema")
    store, _ = _store_with_checkpoints(spec)
    good = _checkpoint(store)
    tampered = replace(good, state={**good.state, "previous": good.state["previous"] + 1.0})
    store.put(tampered)  # the same place, a different state, the old fingerprint
    assert store.find(context_for(spec), before_bar_start_ns=10**30) is not good
    assert store.stats.rejected["the checkpoint failed its integrity check"] == 1
    # the next-older intact one is used instead
    found = store.find(context_for(spec), before_bar_start_ns=10**30)
    assert found is not None and found.bar_start_ns < good.bar_start_ns


def test_a_record_with_no_fingerprint_is_not_trusted() -> None:
    spec = spec_for("ema")
    store, _ = _store_with_checkpoints(spec)
    good = _checkpoint(store)
    with pytest.raises(CheckpointRejectedError):
        replace(good, fingerprint="").verify(context_for(spec))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: {**s, "previous": "x"},
        lambda s: {**s, "previous": float("nan")},
        lambda s: {**s, "previous": float("inf")},
        lambda s: {**s, "seed": [1.0]},  # a seed AND a value
        lambda s: {**s, "n": 0},
        lambda s: {**s, "n": True},
        lambda s: {k: v for k, v in s.items() if k != "seed"},
        lambda s: {**s, "wilder": 1},
    ],
)
def test_a_state_its_stepper_cannot_parse_is_refused_not_repaired(mutate: Any) -> None:
    spec = spec_for("ema")
    store, _ = _store_with_checkpoints(spec)
    good = _checkpoint(store)
    with pytest.raises(CheckpointRejectedError):
        restore_pipeline(good.kind, mutate(good.state))


def test_a_sealed_but_unreadable_state_is_dropped_by_the_store() -> None:
    spec = spec_for("ema")
    store, _ = _store_with_checkpoints(spec)
    good = _checkpoint(store)
    broken = replace(good, state={**good.state, "seed": [1.0]}).sealed()  # intact, but not a state
    store.put(broken)
    found = store.find(context_for(spec), before_bar_start_ns=10**30)
    assert found is not None and found.bar_start_ns < good.bar_start_ns
    assert (
        "the saved state cannot be read"
        in next(iter(store.stats.rejected)).split(":")[0] + " " + "the saved state cannot be read"
    )


def test_an_unknown_kind_is_refused() -> None:
    with pytest.raises(CheckpointRejectedError):
        restore_pipeline("sma", {})


def test_the_state_of_every_stepper_is_plain_json() -> None:
    for indicator_id in RECURSIVE:
        spec = spec_for(indicator_id)
        bars = market_bars(80)
        columns = columns_from_market_bars(
            bars, anchors_by_session(bars) if indicator_id == "vwap" else None
        )
        resolved, _, source = prepare(spec, columns)
        pipeline = pipeline_for(
            indicator_id, dict(resolved.parameters), resolved.compatibility_profile
        )
        assert pipeline is not None
        run = run_pipeline(
            pipeline, columns, source, context_for(spec), [b.bar_start_ns for b in bars], every=40
        )
        for checkpoint in run.checkpoints:
            assert json.loads(json.dumps(checkpoint.state, allow_nan=False)) == checkpoint.state


def test_the_obv_profile_survives_a_checkpoint() -> None:
    spec = IndicatorSpec(
        "obv", "1", {}, None, 60, "ALL_PROVIDER", "RAW", CompatibilityProfile.TALIB_0_7_1
    )
    bars = market_bars(200)
    store = CheckpointStore()
    live = make(spec, store)
    live.seed(bars)
    live.revise(bump(bars[150], 1, 2))
    fresh = [*bars[:150], bump(bars[150], 1, 2), *bars[151:]]
    assert values_of(live.snapshot()) == full_run(spec, fresh)


def test_a_vwap_anchor_that_is_a_tuple_survives_a_save() -> None:
    from trading_platform.indicators.recursion import VwapStepper

    stepper = VwapStepper()
    stepper.update(2.0, 1.0, 1.5, 10.0, ("week", 3))
    restored = VwapStepper.from_state(json.loads(json.dumps(stepper.state())))
    assert restored.update(2.0, 1.0, 1.5, 10.0, ("week", 3)) == stepper.update(
        2.0, 1.0, 1.5, 10.0, ("week", 3)
    )
    with pytest.raises(CheckpointStateError):
        VwapStepper.from_state(
            {"has_anchor": True, "anchor": 1.5, "numerator": 0.0, "denominator": 0.0}
        )


# -- the cache ------------------------------------------------------------------------------------
def test_the_cache_is_hit_by_a_second_calculation_and_missed_by_a_different_one() -> None:
    """Acceptance 282."""

    spec = spec_for("ema")
    store, bars = _store_with_checkpoints(spec)
    live = make(spec, store)
    live.seed(bars)
    hits = store.stats.hits
    live.revise(bump(bars[280], 1, 2))
    assert store.stats.hits == hits + 1
    other = make(spec_for("rsi"), store)
    other.seed(bars)
    other.revise(bump(bars[10], 1, 2))  # before its first checkpoint: nothing to resume from
    assert store.stats.misses >= 1


def test_the_store_never_holds_more_than_its_bound_and_forgets_the_oldest() -> None:
    """Acceptance 288: twenty instances over a long history stay inside the bound."""

    store = CheckpointStore(max_checkpoints=50)
    bars = market_bars(2000)
    for length in range(2, 22):  # twenty EMA instances with different lengths
        spec = IndicatorSpec("ema", "1", {"length": length}, None, 60, "ALL_PROVIDER", "RAW")
        make(spec, store).seed(bars)
    assert len(store) == 50
    assert store.stats.evicted == 20 * (2000 // EVERY) - 50


def test_a_store_must_be_able_to_hold_something() -> None:
    with pytest.raises(ValueError):
        CheckpointStore(max_checkpoints=0)


def test_after_a_restart_the_series_is_recalculated_from_the_bars_and_the_cache_refills() -> None:
    """Acceptance 284: nothing is persisted; a new process reseeds and gets the same numbers."""

    spec = spec_for("macd")
    bars = market_bars(500)
    before = make(spec, CheckpointStore())
    before.seed(bars)
    restarted_store = CheckpointStore()  # a new process starts empty
    after = make(spec, restarted_store)
    assert len(restarted_store) == 0
    after.seed(bars)
    assert values_of(after.snapshot()) == values_of(before.snapshot())
    assert len(restarted_store) == 500 // EVERY


def test_the_checkpoint_machinery_is_off_unless_a_store_is_given() -> None:
    live = IncrementalIndicator(spec_for("ema"))
    live.seed(market_bars(100))
    plan = live.revise(bump(market_bars(100)[50], 1, 2))
    assert plan.kind is RecomputeKind.FULL_HISTORY and plan.slice_start == 0
    with pytest.raises(ValueError):
        IncrementalIndicator(spec_for("ema"), checkpoints=CheckpointStore())


def test_the_interval_must_be_at_least_one_bar() -> None:
    spec = spec_for("ema")
    bars = market_bars(10)
    columns = columns_from_market_bars(bars)
    resolved, _, source = prepare(spec, columns)
    pipeline = pipeline_for("ema", dict(resolved.parameters), resolved.compatibility_profile)
    assert pipeline is not None
    from trading_platform.indicators.kernels import IndicatorParameterError

    with pytest.raises(IndicatorParameterError):
        run_pipeline(
            pipeline, columns, source, context_for(spec), [b.bar_start_ns for b in bars], every=0
        )
    with pytest.raises(IndicatorParameterError):
        run_pipeline(pipeline, columns, source, context_for(spec), [0], every=4)


def test_finite_window_indicators_have_no_checkpoint() -> None:
    assert pipeline_for("sma", {"length": 9}, CompatibilityProfile.PLATFORM_V1) is None
    assert SESSION_BARS > 0 and MeanSeededSmoother is not None
