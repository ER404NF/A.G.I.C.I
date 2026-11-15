"""Negative and invalid volume (acceptance 21, M6.21): every indicator that weights by volume
refuses it, on the batch path and on the checkpointed path; never clamped, flipped or skipped."""

from __future__ import annotations

import math
from decimal import Decimal

import pytest

from tests.unit.marketdata.test_canonical_models import make_bar
from trading_platform.indicators import kernels
from trading_platform.indicators.checkpoints import pipeline_for
from trading_platform.indicators.engine import compute
from trading_platform.indicators.kernels import CompatibilityProfile, IndicatorParameterError
from trading_platform.indicators.registry import BarColumns
from trading_platform.indicators.spec import IndicatorSpec
from trading_platform.marketdata.models import InvalidBarError

CLOSE = [10.0, 11.0, 10.5, 11.5, 12.0, 11.0]
GOOD = [100.0, 120.0, 90.0, 80.0, 110.0, 70.0]
BAD = [100.0, 120.0, -90.0, 80.0, 110.0, 70.0]


def columns(volume: list[float]) -> BarColumns:
    return BarColumns(
        open=CLOSE,
        high=[c + 0.5 for c in CLOSE],
        low=[c - 0.5 for c in CLOSE],
        close=CLOSE,
        volume=volume,
        anchors=[0] * len(CLOSE),
    )


def spec(indicator_id: str, **parameters: object) -> IndicatorSpec:
    return IndicatorSpec(indicator_id, "1", parameters, None, 60, "ALL_PROVIDER", "RAW")  # type: ignore[arg-type]


def test_a_bar_with_negative_volume_cannot_exist() -> None:
    with pytest.raises(InvalidBarError, match="volume must not be negative"):
        make_bar(volume=Decimal("-1"))


@pytest.mark.parametrize(
    ("indicator_id", "parameters"),
    [("vwap", {}), ("obv", {}), ("vwma", {"length": 3})],
)
def test_every_volume_weighted_indicator_refuses_a_negative_volume(
    indicator_id: str, parameters: dict[str, object]
) -> None:
    compute(
        spec(indicator_id, **parameters), columns(GOOD)
    )  # the same call is fine with good input
    with pytest.raises(IndicatorParameterError, match="volume cannot be negative"):
        compute(spec(indicator_id, **parameters), columns(BAD))


def test_the_kernels_refuse_it_directly_too() -> None:
    with pytest.raises(IndicatorParameterError, match="volume cannot be negative"):
        kernels.obv(CLOSE, BAD)
    with pytest.raises(IndicatorParameterError, match="volume cannot be negative"):
        kernels.vwma(CLOSE, BAD, 3)
    with pytest.raises(IndicatorParameterError, match="volume cannot be negative"):
        kernels.vwap(CLOSE, CLOSE, CLOSE, BAD, [0] * 6)


def test_zero_volume_is_valid_and_is_not_negative() -> None:
    zero = [0.0, 0.0, 5.0, 0.0, 0.0, 1.0]
    assert kernels.obv(CLOSE, zero)[0] == 0.0
    assert kernels.vwap(CLOSE, CLOSE, CLOSE, zero, [0] * 6).values[:2] == [None, None]


@pytest.mark.parametrize("indicator_id", ["vwap", "obv"])
def test_the_checkpointed_path_refuses_it_as_well(indicator_id: str) -> None:
    pipeline = pipeline_for(indicator_id, {}, CompatibilityProfile.PLATFORM_V1)
    assert pipeline is not None
    with pytest.raises(IndicatorParameterError, match="volume cannot be negative"):
        for i in range(len(CLOSE)):
            pipeline.step(columns(BAD), None, i)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize("indicator_id", ["vwap", "obv"])
def test_a_nan_or_infinite_volume_is_a_calculation_error_not_a_value(
    indicator_id: str, bad: float
) -> None:
    volume = list(GOOD)
    volume[3] = bad
    with pytest.raises(IndicatorParameterError, match="NaN or infinite"):
        compute(spec(indicator_id), columns(volume))
