"""The assistant's indicator tool on real PostgreSQL (M10.12, M10.17, M10.26-M10.27).

The rules under test: the values are the platform's own (the engine's numbers, warm-up and quality
facts, never the model's); a setting the engine refuses is reported and nothing is calculated; the
model cannot choose a time, a session policy or an indicator outside the menu; in point-in-time
mode the bars behind a value (pre-roll included) are only those closed and unrevised then, and a
value that depended on a withheld bar says so; and what is too big says what it left out.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.integration.conftest import Factory
from tests.integration.ledger_support import tagged
from tests.integration.test_assistant_market_tools_postgres import (
    NOW,
    OWNER,
    at,
    body,
    chart,
    ctx,
    z,
)
from tests.integration.test_marketdata_query_postgres import AAPL, _seed_instruments, _service
from tests.unit.marketdata.test_canonical_models import MIN, T0, make_bar
from trading_platform.assistant import permissions
from trading_platform.assistant.providers.base import ToolCall
from trading_platform.assistant.tools import indicator_tools
from trading_platform.assistant.tools.executor import Reason, run_tool_call
from trading_platform.assistant.tools.indicator_tools import register_indicator_tools
from trading_platform.assistant.tools.registry import ToolContext, ToolRegistry
from trading_platform.indicators import service as indicator_service
from trading_platform.indicators.kernels import IndicatorSource
from trading_platform.indicators.spec import IndicatorSpec
from trading_platform.marketdata.enums import BarSettlementState, SessionKind
from trading_platform.marketdata.ingest import ingest_bars
from trading_platform.marketdata.parquet_store import HistoricalBarStore

TOOL = "get_indicator_values"


def tools(factory: Factory, root: Path) -> ToolRegistry:
    reg = ToolRegistry("assistant-indicator-test")
    register_indicator_tools(reg, factory, lambda session: _service(session, root))
    return reg


async def call(
    factory: Factory, root: Path, arguments: dict[str, Any], context: ToolContext | None = None
) -> Any:
    return await run_tool_call(
        tools(factory, root), ToolCall("c1", TOOL, json.dumps(arguments)), context or ctx()
    )


def ramp(index: int, **kw: Any) -> Any:
    """Bar ``index`` closes at 10 + index (so a simple average is easy to know)."""

    close = Decimal(10 + index)
    fields: dict[str, Any] = {
        "open": close,
        "high": close + 1,
        "low": close - 1,
        "close": close,
        "session_kind": SessionKind.REGULAR,
    }
    return make_bar(T0 + index * MIN, **{**fields, **kw})


async def seed(
    factory: Factory, root: Path, bars: list[Any] | None = None, count: int = 40
) -> None:
    await _seed_instruments(factory)
    await ingest_bars(
        factory,
        HistoricalBarStore(root),
        bars if bars is not None else [ramp(i) for i in range(count)],
        now=NOW,
    )


def request(*indicators: dict[str, Any], start: int = 0, end: int = 40, **extra: Any) -> dict:  # type: ignore[type-arg]
    return {
        "instrument_id": str(AAPL),
        "timeframe": 60,
        "from": z(at(start)),
        "to": z(at(end)),
        "indicators": list(indicators),
        **extra,
    }


SMA5 = {"indicator_id": "sma", "length": 5}


# ---- the registry -------------------------------------------------------------------------------


def test_the_tool_and_what_it_declares(factory: Factory, tmp_path: Path) -> None:
    reg = tools(factory, tmp_path)
    assert reg.names == (TOOL,)
    spec = reg.get(TOOL)
    assert spec.required_permissions == (permissions.MARKET_DATA_READ,)
    assert spec.honors_as_of is True and spec.read_only
    assert spec.max_result_bytes == indicator_tools.INDICATOR_BYTES == 60_000
    assert spec.timeout_ms == 10000
    assert spec.authorize is not None
    props = spec.parameters["properties"]
    assert set(props) == {
        "instrument_id",
        "timeframe",
        "from",
        "to",
        "indicators",
        "series",
        "max_points",
    }
    assert spec.parameters["required"] == ["instrument_id", "timeframe", "from", "to", "indicators"]
    item = props["indicators"]["items"]
    assert item["properties"]["indicator_id"]["enum"] == ["sma", "ema", "rsi", "macd", "bb", "atr"]
    assert item["required"] == ["indicator_id"]
    assert (props["indicators"]["minItems"], props["indicators"]["maxItems"]) == (1, 6)
    assert (props["max_points"]["minimum"], props["max_points"]["maximum"]) == (1, 200)
    assert (props["timeframe"]["minimum"], props["timeframe"]["maximum"]) == (1, 604800)


def test_a_replay_keeps_the_tool(factory: Factory, tmp_path: Path) -> None:
    reg = tools(factory, tmp_path)
    assert reg.available(as_of=NOW, allowed=None) == frozenset({TOOL})
    assert reg.available(as_of=None, allowed=None) == frozenset({TOOL})


# ---- the values ---------------------------------------------------------------------------------


async def test_the_newest_value_is_the_engines_own(factory: Factory, tmp_path: Path) -> None:
    await seed(factory, tmp_path)
    result = body(await call(factory, tmp_path, request(SMA5)))
    assert result["calculated"] is True
    [sma] = result["indicators"]
    assert sma["latest"] == {"time": z(at(39)), "state": "VALID", "values": {"value": 47.0}}
    assert (sma["indicator_id"], sma["algorithm_version"]) == ("sma", "sma/1")
    assert (sma["parameters"], sma["source"], sma["outputs"]) == (
        {"length": 5},
        "CLOSE",
        ["value"],
    )
    assert re.fullmatch(r"[0-9a-f]{64}", sma["spec_hash"])
    assert sma["error"] is None
    assert sma["warmup"] == {
        "first_valid_time": z(at(4)),
        "bars_required": 5,
        "bars_available": 40,
    }
    assert sma["quality"] == {
        "gap_quality": "CLEAN",
        "contains_provisional_bar": False,
        "contains_revised_bar": False,
    }


async def test_what_the_result_says_about_where_it_came_from(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path)
    result = body(await call(factory, tmp_path, request(SMA5)))
    assert result["instrument_id"] == str(AAPL) and result["timeframe_seconds"] == 60
    assert (result["from"], result["to"]) == (z(at(0)), z(at(40)))
    assert result["as_of"] == z(NOW)
    assert (result["session_policy"], result["adjustment_mode"]) == ("REGULAR_ONLY", "RAW")
    assert result["source"] == {
        "provider_id": "alpaca",
        "feed_id": "iex",
        "quality": "FREE_EXCHANGE_LIMITED",
    }
    assert result["unavailable_reason"] is None
    assert re.fullmatch(r"[0-9a-f]{32}", result["input_series_build_id"])
    assert (result["engine_version"], result["numeric_type"]) == ("1", "float64")
    assert (result["withheld_revised"], result["open_bars_left_out"]) == (0, 0)


async def test_settings_left_out_take_the_engines_defaults_and_are_returned_in_request_order(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path)
    result = body(
        await call(
            factory,
            tmp_path,
            request(
                {"indicator_id": "macd"},
                {"indicator_id": "rsi"},
                {"indicator_id": "bb"},
                {"indicator_id": "atr"},
                {"indicator_id": "ema", "length": 3, "source": "HL2"},
            ),
        )
    )
    macd, rsi, bb, atr, ema = result["indicators"]
    assert (macd["indicator_id"], macd["parameters"], macd["outputs"]) == (
        "macd",
        {"fast": 12, "slow": 26, "signal": 9},
        ["macd", "signal", "histogram"],
    )
    assert (rsi["indicator_id"], rsi["parameters"]) == ("rsi", {"length": 14})
    assert (bb["parameters"], bb["outputs"]) == (
        {"length": 20, "multiplier": 2.0, "basis": "SMA"},
        ["upper", "basis", "lower"],
    )
    assert (atr["parameters"], atr["source"]) == ({"length": 14}, None)
    assert (ema["parameters"], ema["source"]) == ({"length": 3}, "HL2")
    assert set(macd["latest"]["values"]) == {"macd", "signal", "histogram"}


async def test_the_start_of_a_series_is_warm_up_without_values(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path)
    [sma] = body(await call(factory, tmp_path, request(SMA5, series=True)))["indicators"]
    points = sma["points"]
    assert len(points) == sma["points_in_range"] == 40 and sma["points_omitted"] == 0
    assert [p["time"] for p in points] == [z(at(i)) for i in range(40)]
    assert [p["state"] for p in points[:4]] == ["WARMUP"] * 4
    assert [p["values"]["value"] for p in points[:4]] == [None] * 4
    assert points[4]["values"] == {"value": 12.0} and points[4]["state"] == "VALID"
    assert points[-1] == sma["latest"]


async def test_without_the_series_only_the_newest_value_comes_back(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path)
    [sma] = body(await call(factory, tmp_path, request(SMA5)))["indicators"]
    assert sma["points"] == [] and sma["points_in_range"] == 40 and sma["points_omitted"] == 40
    [explicit] = body(await call(factory, tmp_path, request(SMA5, series=False)))["indicators"]
    assert explicit["points"] == []


async def test_a_series_keeps_the_newest_points_and_counts_the_rest(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path)
    [sma] = body(await call(factory, tmp_path, request(SMA5, series=True, max_points=5)))[
        "indicators"
    ]
    assert [p["time"] for p in sma["points"]] == [z(at(i)) for i in range(35, 40)]
    assert sma["points_omitted"] == 35


async def test_a_series_is_fifty_points_unless_asked_for_more(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path, count=70)
    [sma] = body(await call(factory, tmp_path, request(SMA5, end=70, series=True)))["indicators"]
    assert len(sma["points"]) == 50 and sma["points_omitted"] == 20
    assert sma["points"][0]["time"] == z(at(20))
    [more] = body(await call(factory, tmp_path, request(SMA5, end=70, series=True, max_points=60)))[
        "indicators"
    ]
    assert len(more["points"]) == 60


async def test_only_the_requested_range_is_returned_and_earlier_bars_warm_it_up(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path)
    [sma] = body(await call(factory, tmp_path, request(SMA5, start=10, end=20, series=True)))[
        "indicators"
    ]
    assert sma["points_in_range"] == 10
    assert [p["time"] for p in sma["points"]][0] == z(at(10))
    assert sma["points"][0]["state"] == "VALID" and sma["points"][0]["values"] == {"value": 18.0}
    assert sma["latest"]["time"] == z(at(19)) and sma["latest"]["values"] == {"value": 27.0}


# ---- a request the engine refuses ---------------------------------------------------------------


async def test_a_setting_the_engine_refuses_is_reported_and_nothing_is_calculated(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path)
    result = body(await call(factory, tmp_path, request({"indicator_id": "rsi", "fast": 3})))
    assert result["calculated"] is False and "indicators" not in result
    [problem] = result["problems"]
    assert problem["message"].startswith("indicator 1 (rsi): ")
    assert "unknown parameter" in problem["message"] and "fast" in problem["message"]
    assert result["note"] == "Nothing was calculated. Correct the request and ask again."


async def test_every_refused_indicator_is_listed_in_order(factory: Factory, tmp_path: Path) -> None:
    await seed(factory, tmp_path)
    result = body(
        await call(
            factory,
            tmp_path,
            request(
                SMA5,
                {"indicator_id": "macd", "fast": 26, "slow": 26},
                {"indicator_id": "atr", "source": "CLOSE"},
            ),
        )
    )
    first, second = result["problems"]
    assert first["message"].startswith("indicator 2 (macd): ")
    assert second["message"] == "indicator 3 (atr): atr does not take a price source"
    assert result["calculated"] is False


async def test_a_range_that_does_not_run_forward_is_reported(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path)
    for start, end in ((10, 10), (20, 10)):
        result = body(await call(factory, tmp_path, request(SMA5, start=start, end=end)))
        assert result["problems"] == [{"message": "`from` must be before `to`."}]
        assert result["calculated"] is False


async def test_a_range_with_too_many_points_asks_for_a_narrower_one(
    factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed(factory, tmp_path)
    monkeypatch.setattr(indicator_service, "MAX_RESULT_POINTS", 39)
    refused = body(await call(factory, tmp_path, request(SMA5)))
    assert refused["calculated"] is False
    assert refused["problems"] == [
        {"message": "The range holds too many points. Ask for a narrower range."}
    ]
    monkeypatch.setattr(indicator_service, "MAX_RESULT_POINTS", 40)
    assert body(await call(factory, tmp_path, request(SMA5)))["calculated"] is True


# ---- what the model cannot do -------------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        {"as_of": "2020-01-01T00:00:00Z"},
        {"session_policy": "EXTENDED"},
        {"adjustment_mode": "SPLIT_ADJUSTED"},
        {"timeframe": 0},
        {"timeframe": 604801},
        {"indicators": []},
        {"indicators": [{"indicator_id": "vwap"}]},
        {"indicators": [{"indicator_id": "sma", "length": 0}]},
        {"indicators": [{"indicator_id": "sma", "length": 5001}]},
        {"indicators": [{"indicator_id": "sma", "length": "14"}]},
        {"indicators": [{"indicator_id": "sma", "length": True}]},
        {"indicators": [{"indicator_id": "bb", "basis": "HMA"}]},
        {"indicators": [{"indicator_id": "bb", "multiplier": 101}]},
        {"indicators": [{"indicator_id": "sma", "source": "VOLUME"}]},
        {"indicators": [{"indicator_id": "sma", "colour": "red"}]},
        {"indicators": [{"indicator_id": "sma"}] * 7},
        {"series": "yes"},
        {"max_points": 0},
        {"max_points": 201},
        {"from": "yesterday"},
        {"instrument_id": "AAPL"},
    ],
)
async def test_arguments_outside_the_menu_are_refused_before_anything_is_read(
    factory: Factory, tmp_path: Path, change: dict[str, Any]
) -> None:
    await seed(factory, tmp_path)
    outcome = await call(factory, tmp_path, {**request(SMA5), **change})
    assert not outcome.ok and outcome.reason is Reason.SCHEMA_VIOLATION


async def test_six_indicators_are_allowed(factory: Factory, tmp_path: Path) -> None:
    await seed(factory, tmp_path)
    result = body(await call(factory, tmp_path, request(*[SMA5] * 6)))
    assert len(result["indicators"]) == 6


async def test_an_unknown_instrument_and_a_missing_permission_are_refused(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path)
    unknown = await call(factory, tmp_path, {**request(SMA5), "instrument_id": str(uuid.uuid4())})
    assert unknown.reason is Reason.UNAUTHORIZED
    wrong = await call(
        factory, tmp_path, request(SMA5), ctx(perms=frozenset({permissions.INSTRUMENTS_READ}))
    )
    assert wrong.reason is Reason.UNAUTHORIZED
    right = await call(
        factory, tmp_path, request(SMA5), ctx(perms=frozenset({permissions.MARKET_DATA_READ}))
    )
    assert right.ok


# ---- the chart's session policy -----------------------------------------------------------------


async def test_the_session_policy_is_the_charts_not_the_models(
    factory: Factory, tmp_path: Path
) -> None:
    bars = [ramp(i, session_kind=SessionKind.PREMARKET) for i in range(20)]
    await seed(factory, tmp_path, bars)
    regular = body(await call(factory, tmp_path, request(SMA5, end=20)))
    assert regular["session_policy"] == "REGULAR_ONLY"
    assert regular["indicators"][0]["latest"] is None and regular["unavailable_reason"]
    extended = body(
        await call(
            factory, tmp_path, request(SMA5, end=20), ctx(chart=chart(session_mode="EXTENDED"))
        )
    )
    assert extended["session_policy"] == "EXTENDED"
    assert extended["indicators"][0]["latest"]["values"] == {"value": 27.0}


# ---- no bars ------------------------------------------------------------------------------------


async def test_a_range_with_no_bars_says_why_and_returns_no_values(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path)
    result = body(await call(factory, tmp_path, request(SMA5, start=500, end=600)))
    assert result["calculated"] is True and result["source"] is None
    assert result["unavailable_reason"]
    [sma] = result["indicators"]
    assert sma["latest"] is None and sma["points"] == [] and sma["points_in_range"] == 0
    assert sma["warmup"] == {"first_valid_time": None, "bars_required": 5, "bars_available": 0}


# ---- point in time ------------------------------------------------------------------------------


async def test_in_a_replay_the_values_stop_at_the_point_in_time(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path)
    result = body(await call(factory, tmp_path, request(SMA5), ctx(as_of=at(20))))
    [sma] = result["indicators"]
    assert sma["latest"] == {"time": z(at(19)), "state": "VALID", "values": {"value": 27.0}}
    assert (result["as_of"], result["to"]) == (z(at(20)), z(at(20)))
    assert (result["withheld_revised"], result["open_bars_left_out"]) == (0, 0)
    assert "Point-in-time view" in result["note"]


async def test_a_bar_still_open_at_the_point_in_time_is_left_out_and_counted(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path)
    moment = at(20) + timedelta(seconds=30)
    result = body(await call(factory, tmp_path, request(SMA5), ctx(as_of=moment)))
    assert result["indicators"][0]["latest"]["time"] == z(at(19))
    assert result["open_bars_left_out"] == 1 and result["withheld_revised"] == 0


async def test_outside_a_replay_the_forming_bar_is_part_of_the_values(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path)
    context = ToolContext(OWNER, at(20) + timedelta(seconds=30))
    result = body(await call(factory, tmp_path, request(SMA5), context))
    assert result["indicators"][0]["latest"]["time"] == z(at(20))
    assert result["open_bars_left_out"] == 0 and "Point-in-time" not in result["note"]


async def revised_world(factory: Factory, root: Path) -> None:
    bars = [ramp(i) for i in range(40)]
    bars[18] = ramp(
        18,
        revision=3,
        settlement_state=BarSettlementState.REVISED_AFTER_SETTLEMENT,
        close=Decimal(1000),
        high=Decimal(1001),
    )
    await seed(factory, root, bars)


async def test_a_revised_bar_is_withheld_in_a_replay_and_the_value_is_marked_tainted(
    factory: Factory, tmp_path: Path
) -> None:
    await revised_world(factory, tmp_path)
    result = body(await call(factory, tmp_path, request(SMA5, end=25), ctx(as_of=at(25))))
    [sma] = result["indicators"]
    assert result["withheld_revised"] == 1
    assert sma["quality"]["gap_quality"] == "TAINTED_INPUT_GAP"
    assert sma["quality"]["contains_revised_bar"] is False
    assert sma["latest"]["values"]["value"] < 100  # the corrected close of 1000 did not leak
    tainted = body(
        await call(factory, tmp_path, request(SMA5, end=20, series=True), ctx(as_of=at(20)))
    )["indicators"][0]["points"]
    assert [p["state"] for p in tainted if p["time"] == z(at(19))] == ["TAINTED_INPUT_GAP"]


async def test_outside_a_replay_a_revised_bar_is_used_and_says_so(
    factory: Factory, tmp_path: Path
) -> None:
    await revised_world(factory, tmp_path)
    result = body(await call(factory, tmp_path, request(SMA5, end=20)))
    [sma] = result["indicators"]
    assert sma["latest"]["values"] == {"value": 221.4}  # (25 + 26 + 27 + 1000 + 29) / 5
    assert sma["quality"]["contains_revised_bar"] is True
    assert sma["quality"]["gap_quality"] == "CLEAN"
    assert result["withheld_revised"] == 0


async def test_a_range_after_the_point_in_time_has_no_values(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path)
    result = body(await call(factory, tmp_path, request(SMA5, start=30, end=40), ctx(as_of=at(20))))
    [sma] = result["indicators"]
    assert sma["latest"] is None and sma["points"] == [] and sma["points_in_range"] == 0
    assert result["to"] == z(at(20))  # the pre-roll before `from` was read, nothing after as_of


async def test_a_range_so_late_that_even_its_pre_roll_is_after_the_point_in_time_reads_nothing(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path)
    result = body(
        await call(factory, tmp_path, request(SMA5, start=5000, end=5010), ctx(as_of=at(20)))
    )
    assert result["unavailable_reason"] == "the range is not before the point in time of the turn"
    assert result["source"] is None and result["indicators"][0]["latest"] is None


# ---- size ---------------------------------------------------------------------------------------


async def test_the_series_budget_is_inclusive_and_keeps_as_many_points_as_fit(
    factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed(factory, tmp_path)
    both = (SMA5, {"indicator_id": "macd"})
    whole = await call(factory, tmp_path, request(*both, series=True, max_points=30))
    assert whole.ok and all(len(i["points"]) == 30 for i in body(whole)["indicators"])
    monkeypatch.setattr(indicator_tools, "INDICATOR_BYTES", whole.result_bytes)
    assert body(await call(factory, tmp_path, request(*both, series=True, max_points=30)))
    seventeen = await call(factory, tmp_path, request(*both, series=True, max_points=17))
    monkeypatch.setattr(indicator_tools, "INDICATOR_BYTES", seventeen.result_bytes)
    fitted = body(await call(factory, tmp_path, request(*both, series=True, max_points=30)))
    assert [len(i["points"]) for i in fitted["indicators"]] == [17, 17]
    assert [i["points_omitted"] for i in fitted["indicators"]] == [23, 23]
    assert [i["latest"]["time"] for i in fitted["indicators"]] == [z(at(39)), z(at(39))]


async def test_a_result_that_cannot_fit_even_one_point_is_refused_not_emptied(
    factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed(factory, tmp_path)
    one = await call(factory, tmp_path, request(SMA5, series=True, max_points=1))
    monkeypatch.setattr(indicator_tools, "INDICATOR_BYTES", one.result_bytes - 1)
    refused = await call(factory, tmp_path, request(SMA5, series=True, max_points=30))
    assert not refused.ok and refused.reason is Reason.RESULT_TOO_LARGE


# ---- more of what the engine is asked ----------------------------------------------------------


def spec_hash(session_policy: str = "REGULAR_ONLY", timeframe: int = 60) -> str:
    spec = IndicatorSpec(
        "sma", "1", {"length": 5}, IndicatorSource.CLOSE, timeframe, session_policy, "RAW"
    )
    return spec.spec_hash


async def test_the_specification_hash_is_the_engines_for_this_series_and_session(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path)
    [sma] = body(await call(factory, tmp_path, request(SMA5)))["indicators"]
    assert sma["spec_hash"] == spec_hash()
    extended = ctx(chart=chart(session_mode="EXTENDED"))
    [wide] = body(await call(factory, tmp_path, request(SMA5), extended))["indicators"]
    assert wide["spec_hash"] == spec_hash("EXTENDED") != sma["spec_hash"]


async def test_the_price_a_value_is_taken_from_is_the_one_asked_for(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path)  # the newest bar closes at 49, its high is 50 and its low 48
    values = {}
    for source in ("CLOSE", "HIGH", "LOW"):
        item = {"indicator_id": "sma", "length": 1, "source": source}
        [sma] = body(await call(factory, tmp_path, request(item)))["indicators"]
        values[source] = sma["latest"]["values"]["value"]
    assert values == {"CLOSE": 49.0, "HIGH": 50.0, "LOW": 48.0}


async def test_a_five_minute_series_is_calculated_from_five_minute_bars(
    factory: Factory, tmp_path: Path
) -> None:
    five = 5 * MIN
    await _seed_instruments(factory)
    five_minute_bars = [
        make_bar(
            T0 + i * five,
            timeframe_seconds=300,
            bar_end_ns=T0 + i * five + five,
            received_at_ns=T0 + i * five + five,
            last_observed_at_ns=T0 + i * five + five,
            open=Decimal(10 + i),
            high=Decimal(11 + i),
            low=Decimal(9 + i),
            close=Decimal(10 + i),
            session_kind=SessionKind.REGULAR,
        )
        for i in range(40)
    ]
    await ingest_bars(factory, HistoricalBarStore(tmp_path), five_minute_bars, now=NOW)
    arguments = {**request(SMA5, end=200), "timeframe": 300}
    result = body(await call(factory, tmp_path, arguments))
    assert result["timeframe_seconds"] == 300
    [sma] = result["indicators"]
    assert sma["latest"] == {"time": z(at(195)), "state": "VALID", "values": {"value": 47.0}}


async def test_a_still_forming_bar_makes_the_series_provisional(
    factory: Factory, tmp_path: Path
) -> None:
    bars = [ramp(i) for i in range(10)]
    bars[9] = ramp(9, settlement_state=BarSettlementState.PROVISIONAL)
    await seed(factory, tmp_path, bars)
    [sma] = body(await call(factory, tmp_path, request(SMA5, end=10)))["indicators"]
    assert sma["quality"]["contains_provisional_bar"] is True
    assert sma["latest"]["state"] != "VALID"
    [settled] = body(await call(factory, tmp_path, request(SMA5, end=9)))["indicators"]
    assert settled["quality"]["contains_provisional_bar"] is False


async def test_values_are_shown_at_ten_significant_digits(factory: Factory, tmp_path: Path) -> None:
    bars = []
    for i in range(10):
        close = Decimal(10 + i * i)
        bars.append(ramp(i, open=close, high=close + 1, low=close - 1, close=close))
    await seed(factory, tmp_path, bars)
    item = {"indicator_id": "sma", "length": 3}
    # closes 14, 19 and 26 average 59 / 3 = 19.666666666666668
    [sma] = body(await call(factory, tmp_path, request(item, end=5)))["indicators"]
    assert sma["latest"] == {"time": z(at(4)), "state": "VALID", "values": {"value": 19.66666667}}


async def test_the_note_tells_the_model_to_use_the_values_as_given(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path)
    note = body(await call(factory, tmp_path, request(SMA5)))["note"]
    assert note.startswith(
        "Values calculated by the platform's indicator engine from stored bars; use them as given."
    )
    assert note.endswith("If points_omitted is above zero, only the newest points are shown.")


# ---- citing what the tool returns (M10.36-M10.37) -----------------------------------------------


async def test_each_indicator_series_is_citable_with_its_settings(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, tmp_path)
    outcome = await call(factory, tmp_path, request(SMA5, {"indicator_id": "rsi"}))
    result, book = tagged(TOOL, outcome)
    assert [s["cite"] for s in result["indicators"]] == ["E1", "E2"]
    first, second = book.get("E1"), book.get("E2")
    assert first is not None and second is not None
    assert (first.title, second.title) == ("SMA(length=5)", "RSI(length=14)")
    assert first.source_type == "indicator" and first.publisher == "platform indicator engine"
    assert (
        first.source_object_id
        == f"indicator:{result['indicators'][0]['spec_hash']}:{z(at(0))}:{z(at(40))}"
    )
    assert first.locator == f"{z(at(0))}/{z(at(40))}"


async def test_a_refused_request_has_nothing_to_cite(factory: Factory, tmp_path: Path) -> None:
    await seed(factory, tmp_path)
    result, book = tagged(
        TOOL, await call(factory, tmp_path, request({"indicator_id": "rsi", "fast": 3}))
    )
    assert result["calculated"] is False and book.entries == ()
