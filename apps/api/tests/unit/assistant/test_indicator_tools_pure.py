"""The parts of the indicator tool and the point-in-time bar source that need no database."""

from __future__ import annotations

import math
import uuid
from typing import Any

import pytest

from tests.unit.marketdata.test_canonical_models import MIN, T0, make_bar
from trading_platform.assistant.pit_bars import WITHHELD_REVISED, PointInTimeBars, split_known
from trading_platform.assistant.tools import indicator_tools
from trading_platform.assistant.tools.indicator_tools import INDICATOR_IDS, _number, _series_body
from trading_platform.indicators.kernels import IndicatorSource
from trading_platform.indicators.quality import IndicatorPoint, IndicatorPointState
from trading_platform.indicators.service import IndicatorSeriesResult, SeriesQuality, WarmupInfo
from trading_platform.indicators.spec import IndicatorSpec
from trading_platform.marketdata.enums import SessionPolicy
from trading_platform.marketdata.query_service import BarsResult, GapInfo

DECISION = T0 + 10 * MIN
INSTRUMENT = uuid.uuid4()


def bar(index: int, **kw: Any) -> Any:
    return make_bar(T0 + index * MIN, **kw)


# ---- split_known --------------------------------------------------------------------------------


def test_split_known_keeps_closed_unrevised_bars_and_says_what_it_left_out() -> None:
    bars = [
        bar(0),
        bar(1, revision=2),  # closed and revised: withheld
        bar(9),  # ends exactly at the decision: closed, kept
        bar(10),  # still open
        bar(11, revision=3),  # open (and revised): counted as open only
    ]
    known = split_known(bars, DECISION)
    assert [b.bar_start_ns for b in known.kept] == [T0, T0 + 9 * MIN]
    assert known.open_left_out == 2
    assert [b.bar_start_ns for b in known.withheld_revised] == [T0 + MIN]


def test_split_known_of_nothing_is_nothing() -> None:
    known = split_known([], DECISION)
    assert (known.kept, known.open_left_out, known.withheld_revised) == ([], 0, [])


# ---- the point-in-time bar source ---------------------------------------------------------------


class FakeStore:
    def __init__(self, make: Any) -> None:
        self.make = make
        self.calls: list[dict[str, Any]] = []

    async def get_bars(self, instrument_id: uuid.UUID, **kwargs: Any) -> BarsResult:
        self.calls.append({"instrument_id": instrument_id, **kwargs})
        return self.make()  # type: ignore[no-any-return]


def stored() -> BarsResult:
    result = BarsResult(INSTRUMENT, 60, None)
    result.bars = [bar(0), bar(1, revision=2), bar(2), bar(10)]
    result.gaps = [GapInfo(T0 + 5 * MIN, T0 + 6 * MIN, "MISSING", "OPEN")]
    result.complete = True
    return result


def source(store: FakeStore, *, point_in_time: bool) -> PointInTimeBars:
    from datetime import UTC, datetime

    decision = datetime.fromtimestamp(DECISION // 1_000_000_000, UTC)
    return PointInTimeBars(store, decision, point_in_time=point_in_time)  # type: ignore[arg-type]


async def ask(pit: PointInTimeBars, **over: Any) -> BarsResult:
    args: dict[str, Any] = {
        "timeframe_seconds": 60,
        "start_ns": T0,
        "end_ns": T0 + 60 * MIN,
        "session_policy": SessionPolicy.EXTENDED,
        "provider_preference": "alpaca",
        "limit": 777,
    }
    return await pit.get_bars(INSTRUMENT, **{**args, **over})


async def test_the_window_never_ends_after_the_decision_and_the_request_is_passed_on() -> None:
    store = FakeStore(stored)
    await ask(source(store, point_in_time=True))
    assert store.calls == [
        {
            "instrument_id": INSTRUMENT,
            "timeframe_seconds": 60,
            "start_ns": T0,
            "end_ns": DECISION,
            "session_policy": SessionPolicy.EXTENDED,
            "provider_preference": "alpaca",
            "limit": 777,
        }
    ]


async def test_a_window_inside_the_decision_is_not_changed() -> None:
    store = FakeStore(stored)
    await ask(source(store, point_in_time=True), end_ns=T0 + 3 * MIN)
    assert store.calls[0]["end_ns"] == T0 + 3 * MIN


@pytest.mark.parametrize("start_ns", [DECISION, DECISION + MIN])
async def test_a_range_that_starts_at_or_after_the_decision_asks_the_store_nothing(
    start_ns: int,
) -> None:
    store = FakeStore(stored)
    pit = source(store, point_in_time=True)
    result = await ask(pit, start_ns=start_ns)
    assert store.calls == []
    assert result.bars == [] and result.source is None
    assert result.unavailable_reason == "the range is not before the point in time of the turn"
    assert (result.instrument_id, result.timeframe_seconds) == (INSTRUMENT, 60)


async def test_in_point_in_time_mode_open_and_revised_bars_go_and_withheld_ones_are_gaps() -> None:
    store = FakeStore(stored)
    pit = source(store, point_in_time=True)
    result = await ask(pit, end_ns=T0 + 60 * MIN)
    assert [b.bar_start_ns for b in result.bars] == [T0, T0 + 2 * MIN]
    # the store's own gap (learned later) is not passed on; the withheld bar is a gap
    assert result.gaps == [GapInfo(T0 + MIN, T0 + 2 * MIN, WITHHELD_REVISED, "WITHHELD")]
    assert (pit.open_bars_left_out, pit.withheld_revised) == (1, 1)  # bar 10 is still open


def test_the_gap_reason_for_a_withheld_bar_is_a_stable_name() -> None:
    assert WITHHELD_REVISED == "WITHHELD_REVISED"  # callers and logs may match on it


async def test_an_open_bar_inside_the_window_is_counted() -> None:
    def with_open() -> BarsResult:
        result = stored()
        result.bars = [bar(0), bar(9, revision=1), bar(10)]
        return result

    pit = source(FakeStore(with_open), point_in_time=True)
    result = await ask(pit)
    assert [b.bar_start_ns for b in result.bars] == [T0, T0 + 9 * MIN]
    assert (pit.open_bars_left_out, pit.withheld_revised) == (1, 0)


async def test_outside_point_in_time_mode_the_store_answer_is_left_alone() -> None:
    pit = source(FakeStore(stored), point_in_time=False)
    result = await ask(pit)
    assert len(result.bars) == 4
    assert result.gaps == [GapInfo(T0 + 5 * MIN, T0 + 6 * MIN, "MISSING", "OPEN")]
    assert result.complete is True
    assert (pit.open_bars_left_out, pit.withheld_revised) == (0, 0)


async def test_the_counts_describe_the_last_window_not_the_sum_of_all() -> None:
    pit = source(FakeStore(stored), point_in_time=True)
    await ask(pit)
    await ask(pit)  # the indicator service widens the window and asks again
    assert pit.withheld_revised == 1


# ---- numbers and schema -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        (math.nan, None),
        (math.inf, None),
        (-math.inf, None),
        (0.0, 0.0),
        (47.0, 47.0),
        (1 / 3, 0.3333333333),
        (-2 / 3, -0.6666666667),
        (123456.78901234567, 123456.789),
        (1234567890123.0, 1234567890000.0),
        (1e-12, 1e-12),
    ],
)
def test_a_value_is_ten_significant_digits_and_never_not_a_number(
    value: float | None, expected: float | None
) -> None:
    assert _number(value) == expected


def test_the_six_indicators_of_the_spec_and_no_more() -> None:
    assert INDICATOR_IDS == ("sma", "ema", "rsi", "macd", "bb", "atr")


def test_the_settings_schema_has_the_engines_own_names_and_bounds() -> None:
    schemas = indicator_tools._parameter_schemas()
    assert set(schemas) == {"length", "fast", "slow", "signal", "multiplier", "basis"}
    length = schemas["length"]
    assert (length["type"], length["minimum"], length["maximum"]) == ("integer", 1, 5000)
    assert (schemas["slow"]["minimum"], schemas["fast"]["minimum"]) == (2, 1)
    multiplier = schemas["multiplier"]
    assert (multiplier["type"], multiplier["minimum"], multiplier["maximum"]) == ("number", 0, 100)
    assert schemas["basis"] == {
        "type": "string",
        "enum": ["SMA", "EMA", "WMA", "RMA"],
        "description": "Setting of bb; default SMA.",
    }
    assert schemas["length"]["description"] == "Setting of sma; default 9."


# ---- one indicator's body -----------------------------------------------------------------------


def series_of(count: int, error: str | None = None) -> IndicatorSeriesResult:
    points = [
        IndicatorPoint(
            T0 + i * MIN, {"value": float(i)}, IndicatorPointState.VALID, False, False, False, 1
        )
        for i in range(count)
    ]
    return IndicatorSeriesResult(
        "i1",
        "sma",
        "sma/1",
        "h" * 64,
        "PLATFORM_V1",
        ("value",),
        points,
        WarmupInfo(None, 5, count),
        SeriesQuality("CLEAN", False, False),
        error,
    )


SPEC = IndicatorSpec("sma", "1", {"length": 5}, IndicatorSource.CLOSE, 60, "REGULAR_ONLY", "RAW")


@pytest.mark.parametrize(
    ("points", "asked", "shown", "omitted"),
    [
        (10, 4, 4, 6),
        (10, 10, 10, 0),
        (10, 15, 10, 0),
        (10, 19, 10, 0),
        (10, 0, 0, 10),
        (0, 5, 0, 0),
    ],
)
def test_a_body_shows_the_newest_points_asked_for_however_many_that_is(
    points: int, asked: int, shown: int, omitted: int
) -> None:
    body = _series_body(series_of(points), SPEC, asked)
    assert len(body["points"]) == shown and body["points_omitted"] == omitted
    assert body["points_in_range"] == points
    assert [p["values"]["value"] for p in body["points"]] == [
        float(i) for i in range(points - shown, points)
    ]


def test_a_body_without_points_has_no_latest_and_passes_the_engines_error_on() -> None:
    body = _series_body(series_of(0, error="session anchors are not available"), SPEC, 5)
    assert body["latest"] is None and body["error"] == "session anchors are not available"
    assert _series_body(series_of(3), SPEC, 0)["latest"]["values"] == {"value": 2.0}
