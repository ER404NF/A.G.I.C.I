"""The indicator execution service against a stub M4 bar source (M6.96, M6.233-235, M6.257-259)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from decimal import Decimal

import pytest

from tests.unit.indicators.test_incremental_and_quality import market_bars
from tests.unit.marketdata.test_canonical_models import INSTRUMENT, MIN, T0
from trading_platform.indicators import service as service_module
from trading_platform.indicators.incremental import IncrementalIndicator
from trading_platform.indicators.quality import IndicatorPointState
from trading_platform.indicators.service import (
    FieldError,
    IndicatorRequest,
    IndicatorRequestError,
    IndicatorService,
    ResultTooLargeError,
)
from trading_platform.marketdata.enums import MarketDataQuality, SessionPolicy
from trading_platform.marketdata.models import MarketBar
from trading_platform.marketdata.query_service import BarsResult, GapInfo, SourceInfo

SOURCE = SourceInfo("alpaca", "iex", MarketDataQuality.FREE_EXCHANGE_LIMITED)


class FakeBars:
    """Honours the requested window like M4 does; records every call."""

    def __init__(
        self,
        bars: list[MarketBar],
        *,
        gaps: list[GapInfo] | None = None,
        source=SOURCE,  # type: ignore[no-untyped-def]
        calendar=None,  # type: ignore[no-untyped-def]
    ) -> None:
        self.bars = bars
        self.gaps = gaps or []
        self.source = source
        self.calendar = calendar  # what M4 would answer for the sessions of this market
        self.calls: list[tuple[int, int]] = []

    async def session_calendar_for(self, instrument_id, first_ns, last_ns):  # type: ignore[no-untyped-def]
        return self.calendar

    async def get_bars(self, instrument_id, *, timeframe_seconds, start_ns, end_ns, **_):  # type: ignore[no-untyped-def]
        self.calls.append((start_ns, end_ns))
        inside = [b for b in self.bars if start_ns <= b.bar_start_ns < end_ns]
        return BarsResult(
            instrument_id,
            timeframe_seconds,
            self.source,
            bars=inside,
            gaps=self.gaps,
            unavailable_reason=None if self.source else "Alpaca is not configured",
        )


def request(
    indicator_id: str, instance: str | None = None, **parameters: object
) -> IndicatorRequest:
    return IndicatorRequest(instance or indicator_id, indicator_id, parameters)  # type: ignore[arg-type]


async def calculate(fake: FakeBars, requests: list[IndicatorRequest], first: int, last: int, **kw):  # type: ignore[no-untyped-def]
    return await IndicatorService(fake, **kw).calculate(
        INSTRUMENT,
        timeframe_seconds=60,
        requests=requests,
        start_ns=T0 + first * MIN,
        end_ns=T0 + last * MIN,
        session_policy=SessionPolicy.ALL_PROVIDER,
    )


async def test_the_hidden_preroll_is_loaded_but_only_the_requested_range_is_returned() -> None:
    bars = market_bars(700)
    fake = FakeBars(bars)
    bundle = await calculate(fake, [request("rsi")], 600, 700)
    (series,) = bundle.series
    assert [p.time_ns for p in series.points] == [T0 + i * MIN for i in range(600, 700)]  # trimmed
    assert all(p.values["value"] is not None for p in series.points)  # warm-up came from pre-roll
    # the values are those of a full-history calculation, not a cold start at the visible range
    full = IncrementalIndicator(series_spec(series))
    full.seed(bars)
    assert series.points[0].values["value"] == pytest.approx(full.points()[600].values["value"])
    assert fake.calls[0][0] < T0 + 600 * MIN  # M4 was asked for older data than the chart shows


def series_spec(series):  # type: ignore[no-untyped-def]
    from trading_platform.indicators.spec import IndicatorSpec

    return IndicatorSpec("rsi", "1", {}, None, 60, "ALL_PROVIDER", "RAW")


async def test_the_result_carries_reproducibility_and_lineage_metadata() -> None:
    bundle = await calculate(FakeBars(market_bars(300)), [request("sma", "a", length=20)], 100, 300)
    (series,) = bundle.series
    assert bundle.source == ("alpaca", "iex", "FREE_EXCHANGE_LIMITED")
    assert bundle.numeric_type == "float64" and bundle.indicator_engine_version == "1"
    assert bundle.input_series_build_id and len(bundle.input_series_build_id) == 32
    assert series.algorithm_version == "sma/1" and len(series.spec_hash) == 64
    assert series.compatibility_profile == "PLATFORM_V1"
    assert series.quality.gap_quality == "CLEAN"


@pytest.mark.parametrize("mode", ["SPLIT_ADJUSTED", "DIVIDEND_ADJUSTED", "NONSENSE", ""])
async def test_a_non_raw_adjustment_mode_is_refused_not_stamped_on_raw_numbers(mode: str) -> None:
    """The bars are always RAW, so a result must never claim another lineage (M6 traceability)."""

    fake = FakeBars(market_bars(100))
    with pytest.raises(IndicatorRequestError) as raised:
        await IndicatorService(fake).calculate(
            INSTRUMENT,
            timeframe_seconds=60,
            requests=[request("sma")],
            start_ns=T0 + 50 * MIN,
            end_ns=T0 + 100 * MIN,
            session_policy=SessionPolicy.ALL_PROVIDER,
            adjustment_mode=mode,
        )
    assert [e.field for e in raised.value.errors] == ["adjustment_mode"]
    assert fake.calls == []  # refused before any bar was read


async def test_the_input_digest_changes_when_a_bar_is_revised() -> None:
    bars = market_bars(100)
    one = await calculate(FakeBars(bars), [request("sma")], 50, 100)
    revised = list(bars)
    revised[60] = replace(bars[60], revision=2, close=bars[60].close, high=bars[60].high)
    two = await calculate(FakeBars(revised), [request("sma")], 50, 100)
    assert one.input_series_build_id != two.input_series_build_id


async def test_short_data_is_a_valid_response_with_warmup_info_not_an_error() -> None:
    bundle = await calculate(FakeBars(market_bars(8)), [request("rsi")], 0, 8)
    (series,) = bundle.series
    assert series.error is None
    assert all(p.values["value"] is None for p in series.points)
    assert all(p.state is IndicatorPointState.WARMUP for p in series.points)
    assert series.warmup.first_valid_time_ns is None
    assert (series.warmup.bars_required, series.warmup.bars_available) == (15, 8)


async def test_multi_output_points_are_aligned_and_never_zero_padded() -> None:
    bundle = await calculate(FakeBars(market_bars(300)), [request("macd")], 0, 300)
    (series,) = bundle.series
    early = series.points[28]  # MACD line exists from index 25, the signal from 33
    assert early.values["macd"] is not None
    assert early.values["signal"] is None and early.values["histogram"] is None
    assert series.outputs == ("macd", "signal", "histogram")
    assert series.points[40].values["signal"] is not None


async def test_the_preroll_window_widens_when_closures_leave_too_few_bars() -> None:
    bars = market_bars(900)
    # a "weekend": drop 300 bars just before the visible range so the first window is too small
    sparse = bars[:300] + bars[600:]
    fake = FakeBars(sparse)
    bundle = await calculate(fake, [request("ema", length=200)], 700, 900)
    assert len(fake.calls) >= 2  # it asked again with a wider window
    assert bundle.series[0].points[0].values["value"] is not None


async def test_invalid_requests_are_reported_together_and_nothing_is_corrected() -> None:
    fake = FakeBars(market_bars(50))
    with pytest.raises(IndicatorRequestError) as caught:
        await calculate(
            fake,
            [
                request("rsi", "a", length=0),
                request("macd", "b", fast=30, slow=10),
                request("hma", "c"),
                request("sma", "d"),
                request("sma", "d"),
            ],
            0,
            50,
        )
    errors = {(e.instance_id, e.field) for e in caught.value.errors}
    assert {("a", "parameters"), ("c", "indicator_id"), ("d", "instance_id")} <= errors
    assert fake.calls == []  # nothing was calculated or loaded for an invalid request


async def test_a_volume_or_session_indicator_that_cannot_run_reports_it_per_series() -> None:
    bundle = await calculate(FakeBars(market_bars(80)), [request("vwap"), request("sma")], 0, 80)
    vwap, sma = bundle.series
    assert vwap.error is not None and "anchors" in vwap.error and vwap.points == []
    assert sma.error is None and len(sma.points) == 80  # the others are unaffected


async def test_vwap_runs_when_the_market_supplies_session_anchors() -> None:
    from trading_platform.indicators.bars import utc_day_anchors

    bundle = await calculate(
        FakeBars(market_bars(80)), [request("vwap")], 0, 80, anchors=utc_day_anchors
    )
    assert bundle.series[0].error is None
    assert bundle.series[0].points[0].values["value"] is not None


async def test_a_known_gap_taints_the_series_quality() -> None:
    bars = market_bars(120)
    del bars[60]
    gap = GapInfo(T0 + 60 * MIN, T0 + 61 * MIN, "WS_DISCONNECT", "OPEN")
    bundle = await calculate(FakeBars(bars, gaps=[gap]), [request("sma", length=9)], 0, 120)
    series = bundle.series[0]
    assert series.quality.gap_quality == "TAINTED_INPUT_GAP"
    assert any(p.state is IndicatorPointState.TAINTED_INPUT_GAP for p in series.points)
    assert len(series.points) == 119  # the missing bar was not invented


async def test_a_provisional_live_bar_is_reported() -> None:
    from trading_platform.marketdata.enums import BarSettlementState

    bars = market_bars(60)
    bars[-1] = replace(bars[-1], settlement_state=BarSettlementState.PROVISIONAL)
    bundle = await calculate(FakeBars(bars), [request("sma")], 0, 60)
    assert bundle.series[0].quality.contains_provisional_bar is True


async def test_no_source_returns_the_reason_and_no_series_data() -> None:
    bundle = await calculate(FakeBars([], source=None), [request("rsi")], 0, 100)
    assert bundle.source is None and bundle.unavailable_reason == "Alpaca is not configured"
    assert bundle.series[0].points == [] and bundle.input_series_build_id is None


async def test_an_oversized_result_is_refused_not_truncated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(service_module, "MAX_RESULT_POINTS", 100)
    with pytest.raises(ResultTooLargeError):
        await calculate(FakeBars(market_bars(200)), [request("macd")], 0, 200)  # 200 x 3 outputs


async def test_a_reversed_range_is_rejected() -> None:
    with pytest.raises(ValueError, match="before"):
        await calculate(FakeBars(market_bars(10)), [request("sma")], 5, 5)


def test_field_error_is_plain_data() -> None:
    assert FieldError("a", "parameters", "bad").instance_id == "a"
    assert Decimal("1") == 1 and isinstance(uuid.UUID(int=1), uuid.UUID)
