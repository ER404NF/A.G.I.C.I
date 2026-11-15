"""A saved stepper state that is not one the stepper could have written is refused (M6.283).

Each case starts from a real state, changes it in one way that makes it impossible, and expects the
stepper to say so. The untouched state is accepted and continues exactly (test_checkpoints.py)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from tests.unit.indicators.test_incremental_and_quality import market_bars
from trading_platform.indicators.recursion import (
    AtrStepper,
    CheckpointStateError,
    DmiStepper,
    MacdStepper,
    MeanSeededSmoother,
    ObvStepper,
    RsiStepper,
    VwapStepper,
    ema_stepper,
    rma_stepper,
)

BARS = market_bars(120)
CLOSE = [float(b.close) for b in BARS]
HIGH = [float(b.high) for b in BARS]
LOW = [float(b.low) for b in BARS]


def smoother_seeding() -> MeanSeededSmoother:
    stepper = ema_stepper(10)
    for x in CLOSE[:4]:
        stepper.update(x)
    return stepper


def smoother_seeded() -> MeanSeededSmoother:
    stepper = rma_stepper(10)
    for x in CLOSE[:30]:
        stepper.update(x)
    return stepper


def rsi_seeding() -> RsiStepper:
    stepper = RsiStepper(10)
    for x in CLOSE[:5]:
        stepper.update(x)
    return stepper


def rsi_seeded() -> RsiStepper:
    stepper = RsiStepper(10)
    for x in CLOSE[:40]:
        stepper.update(x)
    return stepper


def atr_state() -> AtrStepper:
    stepper = AtrStepper(10)
    for i in range(40):
        stepper.update(HIGH[i], LOW[i], CLOSE[i])
    return stepper


def macd_state() -> MacdStepper:
    stepper = MacdStepper(5, 12, 4)
    for x in CLOSE[:60]:
        stepper.update(x)
    return stepper


def dmi_seeding() -> DmiStepper:
    stepper = DmiStepper(10, 5)
    for i in range(6):
        stepper.update(HIGH[i], LOW[i], CLOSE[i])
    return stepper


def dmi_in_adx_seed() -> DmiStepper:
    stepper = DmiStepper(10, 5)
    for i in range(13):
        stepper.update(HIGH[i], LOW[i], CLOSE[i])
    return stepper


def dmi_seeded() -> DmiStepper:
    stepper = DmiStepper(10, 5)
    for i in range(60):
        stepper.update(HIGH[i], LOW[i], CLOSE[i])
    return stepper


def obv_state() -> ObvStepper:
    stepper = ObvStepper(False)
    for i in range(20):
        stepper.update(CLOSE[i], float(BARS[i].volume))
    return stepper


def vwap_state() -> VwapStepper:
    stepper = VwapStepper()
    for i in range(20):
        stepper.update(HIGH[i], LOW[i], CLOSE[i], float(BARS[i].volume), "day-1")
    return stepper


Case = tuple[str, Callable[[], Any], type, Callable[[dict[str, Any]], dict[str, Any]]]

CASES: list[Case] = [
    (
        "smoother: seed as long as n",
        smoother_seeding,
        MeanSeededSmoother,
        lambda s: {**s, "seed": [1.0] * 10},
    ),
    (
        "smoother: seed AND value",
        smoother_seeded,
        MeanSeededSmoother,
        lambda s: {**s, "seed": [1.0]},
    ),
    (
        "smoother: not a number",
        smoother_seeded,
        MeanSeededSmoother,
        lambda s: {**s, "previous": "x"},
    ),
    (
        "smoother: infinite",
        smoother_seeded,
        MeanSeededSmoother,
        lambda s: {**s, "previous": float("inf")},
    ),
    (
        "smoother: wilder is a flag",
        smoother_seeded,
        MeanSeededSmoother,
        lambda s: {**s, "wilder": 1},
    ),
    ("smoother: n of zero", smoother_seeded, MeanSeededSmoother, lambda s: {**s, "n": 0}),
    (
        "smoother: no seed list",
        smoother_seeded,
        MeanSeededSmoother,
        lambda s: {k: v for k, v in s.items() if k != "seed"},
    ),
    ("rsi: one average only", rsi_seeded, RsiStepper, lambda s: {**s, "avg_loss": None}),
    (
        "rsi: gains and losses differ in length",
        rsi_seeding,
        RsiStepper,
        lambda s: {**s, "losses": s["losses"][:-1]},
    ),
    (
        "rsi: seed as long as n",
        rsi_seeding,
        RsiStepper,
        lambda s: {**s, "gains": [1.0] * 10, "losses": [1.0] * 10},
    ),
    (
        "rsi: seed AND averages",
        rsi_seeded,
        RsiStepper,
        lambda s: {**s, "gains": [1.0], "losses": [1.0]},
    ),
    ("rsi: n of zero", rsi_seeded, RsiStepper, lambda s: {**s, "n": 0}),
    ("atr: smoother of another length", atr_state, AtrStepper, lambda s: {**s, "n": 11}),
    (
        "atr: smoother of another kind",
        atr_state,
        AtrStepper,
        lambda s: {**s, "smoother": {**s["smoother"], "wilder": False}},
    ),
    (
        "macd: a wilder smoother inside",
        macd_state,
        MacdStepper,
        lambda s: {**s, "fast": {**s["fast"], "wilder": True}},
    ),
    (
        "macd: a smoother missing",
        macd_state,
        MacdStepper,
        lambda s: {k: v for k, v in s.items() if k != "slow"},
    ),
    (
        "dmi: previous bar of the wrong size",
        dmi_seeded,
        DmiStepper,
        lambda s: {**s, "previous": [1.0, 2.0]},
    ),
    (
        "dmi: seeds of different lengths",
        dmi_seeding,
        DmiStepper,
        lambda s: {**s, "seed_plus": s["seed_plus"][:-1]},
    ),
    (
        "dmi: seeds as long as n",
        dmi_seeding,
        DmiStepper,
        lambda s: {**s, "seed_tr": [1.0] * 10, "seed_plus": [1.0] * 10, "seed_minus": [1.0] * 10},
    ),
    ("dmi: some smoothed values missing", dmi_seeded, DmiStepper, lambda s: {**s, "plus": None}),
    (
        "dmi: a seed AND smoothed values",
        dmi_seeded,
        DmiStepper,
        lambda s: {**s, "seed_tr": [1.0], "seed_plus": [1.0], "seed_minus": [1.0]},
    ),
    ("dmi: ADX before DI", dmi_seeding, DmiStepper, lambda s: {**s, "adx": 5.0}),
    ("dmi: ADX seed before DI", dmi_seeding, DmiStepper, lambda s: {**s, "seed_dx": [1.0]}),
    ("dmi: an ADX seed AND an ADX", dmi_seeded, DmiStepper, lambda s: {**s, "seed_dx": [1.0]}),
    (
        "dmi: an ADX seed as long as m",
        dmi_in_adx_seed,
        DmiStepper,
        lambda s: {**s, "seed_dx": [1.0] * 5},
    ),
    ("dmi: a length of zero", dmi_seeded, DmiStepper, lambda s: {**s, "m": 0}),
    ("obv: no total", obv_state, ObvStepper, lambda s: {**s, "total": None}),
    (
        "obv: the profile is not a flag",
        obv_state,
        ObvStepper,
        lambda s: {**s, "seed_with_first_volume": 1},
    ),
    ("vwap: an anchor that is a float", vwap_state, VwapStepper, lambda s: {**s, "anchor": 1.5}),
    ("vwap: no sums", vwap_state, VwapStepper, lambda s: {**s, "numerator": None}),
    ("vwap: a negative denominator", vwap_state, VwapStepper, lambda s: {**s, "denominator": -1.0}),
    (
        "vwap: has_anchor is not a flag",
        vwap_state,
        VwapStepper,
        lambda s: {**s, "has_anchor": "yes"},
    ),
]


@pytest.mark.parametrize(("name", "build", "cls", "mutate"), CASES, ids=[c[0] for c in CASES])
def test_an_impossible_state_is_refused(
    name: str,
    build: Callable[[], Any],
    cls: type,
    mutate: Callable[[dict[str, Any]], dict[str, Any]],
) -> None:
    state = build().state()
    cls.from_state(json.loads(json.dumps(state)))  # the untouched state is accepted
    with pytest.raises(CheckpointStateError):
        cls.from_state(mutate(json.loads(json.dumps(state))))
