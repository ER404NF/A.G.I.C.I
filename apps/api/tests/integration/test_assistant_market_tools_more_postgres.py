"""More of the chart and instrument tools on real PostgreSQL: what the first file does not pin.

The chart fields, the live view, gaps, bars the session policy cannot classify, the size budget to
the byte, permissions that must not be interchangeable, and everything the instrument profile
carries."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.integration.conftest import Factory
from tests.integration.test_assistant_market_tools_postgres import (
    NOW,
    at,
    bars_args,
    body,
    call,
    chart,
    ctx,
    tools,
    with_bars,
    z,
)
from tests.integration.test_instrument_details_postgres import Seed
from tests.integration.test_instrument_details_postgres import _seed as seed_master
from tests.integration.test_marketdata_query_postgres import (
    BTC,
    _seed_instruments,
    series_key,
)
from tests.unit.marketdata.test_canonical_models import MIN, T0, make_bar
from trading_platform.assistant import permissions
from trading_platform.assistant.providers.base import ToolCall
from trading_platform.assistant.tools import market_tools
from trading_platform.assistant.tools.executor import Reason, run_tool_call
from trading_platform.instruments.models import Instrument, InstrumentIdentifier, Venue
from trading_platform.marketdata.enums import SessionKind
from trading_platform.marketdata.gaps import continuous_expected_starts
from trading_platform.marketdata.ingest import IngestRequest, ingest_bars
from trading_platform.marketdata.parquet_store import HistoricalBarStore

# ---- the chart ----------------------------------------------------------------------------------


async def test_the_snapshot_carries_the_charts_own_session_and_scale_modes(
    factory: Factory, tmp_path: Path
) -> None:
    shown = chart(session_mode="EXTENDED", scale_mode="LOG", timeframe_seconds=300)
    result = body(await call(factory, tmp_path, "get_chart_snapshot", {}, ctx(chart=shown)))
    snapshot = result["chart"]
    assert (snapshot["session_mode"], snapshot["scale_mode"]) == ("EXTENDED", "LOG")
    assert snapshot["timeframe_seconds"] == 300


@pytest.mark.parametrize("name", ["get_chart_snapshot", "get_active_workspace"])
async def test_a_chart_that_ends_exactly_at_the_point_in_time_is_fine(
    factory: Factory, tmp_path: Path, name: str
) -> None:
    exact = chart(visible_to=at(3), latest_bar_time=at(3))
    assert (await call(factory, tmp_path, name, {}, ctx(as_of=at(3), chart=exact))).ok


# ---- bars: the live view, revisions, gaps, unclassifiable sessions ------------------------------


async def test_outside_point_in_time_mode_a_revised_bar_shows_its_revision_and_a_forming_bar_counts(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed_instruments(factory)
    bars = [make_bar(T0 + i * MIN, session_kind=SessionKind.REGULAR) for i in range(6)]
    bars[2] = make_bar(T0 + 2 * MIN, session_kind=SessionKind.REGULAR, revision=3)
    await ingest_bars(factory, HistoricalBarStore(tmp_path), bars, now=NOW)
    live = ctx()
    live = type(live)(live.principal, at(5) + timedelta(seconds=30))  # the sixth bar is forming
    result = body(
        await run_tool_call(
            tools(factory, tmp_path),
            ToolCall("c", "get_visible_bars", json.dumps(bars_args(start=0, end=10))),
            live,
        )
    )
    assert [b["revision"] for b in result["bars"]] == [1, 1, 3, 1, 1, 1]
    assert [b["time"] for b in result["bars"]][-1] == z(at(5))  # the forming bar is there
    assert result["withheld_revised"] == 0 and result["open_bars_left_out"] == 0
    assert result["coverage"] is not None


async def test_many_gaps_are_capped_at_ten_and_the_rest_counted(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed_instruments(factory)
    present = list(range(1, 26, 2))  # every other minute is missing
    end = T0 + 26 * MIN
    bars = [make_bar(T0 + i * MIN, session_kind=SessionKind.REGULAR) for i in present]
    await ingest_bars(
        factory,
        HistoricalBarStore(tmp_path),
        bars,
        now=NOW,
        request=IngestRequest(
            window_start_ns=T0,
            window_end_ns=end,
            expected_starts={series_key(make_bar()): continuous_expected_starts(T0, end, 60)},
        ),
    )
    coverage = body(await call(factory, tmp_path, "get_visible_bars", bars_args(start=0, end=26)))[
        "coverage"
    ]
    assert coverage["complete"] is False
    assert len(coverage["gaps"]) == 10 and coverage["gaps_omitted"] >= 1
    assert all(set(g) == {"from", "to", "reason", "status"} for g in coverage["gaps"])


async def test_bars_the_session_policy_cannot_classify_are_left_out_and_counted(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed_instruments(factory)
    bars = [make_bar(T0, session_kind=SessionKind.REGULAR)]
    bars += [make_bar(T0 + MIN, session_kind=SessionKind.UNKNOWN)]
    bars += [make_bar(T0 + 2 * MIN, session_kind=SessionKind.UNKNOWN)]
    await ingest_bars(factory, HistoricalBarStore(tmp_path), bars, now=NOW)
    result = body(await call(factory, tmp_path, "get_visible_bars", bars_args()))
    assert result["bars_returned"] == 1 and result["excluded_unknown_session"] == 2


async def sized(factory: Factory, tmp_path: Path, max_bars: int | None = None) -> Any:
    extra = {} if max_bars is None else {"max_bars": max_bars}
    return await call(factory, tmp_path, "get_visible_bars", bars_args(end=30, **extra))


async def test_the_bars_budget_is_inclusive_and_keeps_as_many_bars_as_fit(
    factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await with_bars(factory, tmp_path, range(30))
    whole = await sized(factory, tmp_path)
    assert whole.ok and body(whole)["bars_returned"] == 30
    # exactly the size of the whole result: nothing is dropped
    monkeypatch.setattr(market_tools, "BARS_BYTES", whole.result_bytes)
    assert body(await sized(factory, tmp_path))["bars_returned"] == 30
    # exactly the size of a 17-bar result: 17 bars are kept, not 16 and not 18
    seventeen = await sized(factory, tmp_path, max_bars=17)
    monkeypatch.setattr(market_tools, "BARS_BYTES", seventeen.result_bytes)
    fitted = await sized(factory, tmp_path)
    assert fitted.ok and body(fitted)["bars_returned"] == 17


async def test_a_result_that_cannot_fit_even_one_bar_is_refused_not_emptied(
    factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await with_bars(factory, tmp_path, range(30))
    one = await sized(factory, tmp_path, max_bars=1)
    monkeypatch.setattr(market_tools, "BARS_BYTES", one.result_bytes - 1)
    refused = await sized(factory, tmp_path)
    assert not refused.ok and refused.reason is Reason.RESULT_TOO_LARGE


# ---- permissions --------------------------------------------------------------------------------


async def test_the_instruments_permission_does_not_open_the_bars(
    factory: Factory, tmp_path: Path
) -> None:
    await with_bars(factory, tmp_path, range(3))
    outcome = await call(
        factory,
        tmp_path,
        "get_visible_bars",
        bars_args(),
        ctx(perms=frozenset({permissions.INSTRUMENTS_READ})),
    )
    assert outcome.reason is Reason.UNAUTHORIZED
    allowed = await call(
        factory,
        tmp_path,
        "get_visible_bars",
        bars_args(),
        ctx(perms=frozenset({permissions.MARKET_DATA_READ})),
    )
    assert allowed.ok


# ---- the instrument profile ---------------------------------------------------------------------


async def profile(factory: Factory, tmp_path: Path, instrument: uuid.UUID) -> dict[str, Any]:
    return body(
        await call(factory, tmp_path, "get_instrument_profile", {"instrument_id": str(instrument)})
    )


async def test_a_crypto_pair_has_its_own_type_and_no_market(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed_instruments(factory)
    result = await profile(factory, tmp_path, BTC)
    assert result["instrument_type"] == "CRYPTO_SPOT_PAIR" and result["venue"] is None
    assert result["symbol"] == "BTC-USD"


async def test_the_currency_is_shown_and_a_hostile_one_is_fenced(
    factory: Factory, tmp_path: Path
) -> None:
    seed: Seed = await seed_master(factory)
    async with factory() as session:
        row = await session.get(Instrument, seed.aapl)
        assert row is not None
        row.currency = "USD"
        await session.commit()
    result = await profile(factory, tmp_path, seed.aapl)
    assert result["currency"] == "USD" and result["untrusted"]["currency"] is None
    async with factory() as session:
        row = await session.get(Instrument, seed.aapl)
        assert row is not None
        row.currency = "<b>not a code"
        await session.commit()
    hostile = await profile(factory, tmp_path, seed.aapl)
    assert hostile["currency"] is None
    assert hostile["untrusted"]["currency"]["text"] == "<b>not a code"


async def test_identifiers_are_capped_and_each_names_its_source(
    factory: Factory, tmp_path: Path
) -> None:
    seed = await seed_master(factory)
    result = await profile(factory, tmp_path, seed.aapl)
    assert result["identifiers"][0]["source_id"] == "t"
    async with factory() as session:
        for n in range(25):
            session.add(
                InstrumentIdentifier(
                    instrument_id=seed.aapl, id_type="FIGI", id_value=f"BBG{n:09d}", source_id="t"
                )
            )
        await session.commit()
    many = await profile(factory, tmp_path, seed.aapl)
    assert len(many["identifiers"]) == 20 and many["identifiers_omitted"] == 6  # 26 in all


async def test_a_delisted_instrument_carries_the_systems_own_warning(
    factory: Factory, tmp_path: Path
) -> None:
    seed = await seed_master(factory)
    result = await profile(factory, tmp_path, seed.oldco)
    texts = [w["text"] for w in result["untrusted"]["warnings"]]
    assert "LIFECYCLE_DELISTED" in texts


async def test_a_market_code_that_is_not_shaped_like_one_is_not_shown_plainly(
    factory: Factory, tmp_path: Path
) -> None:
    seed = await seed_master(factory)
    async with factory() as session:
        row = await session.get(Instrument, seed.aapl)
        assert row is not None
        venue = await session.get(Venue, row.primary_venue_id)
        assert venue is not None
        venue.mic = "<b>"
        venue.lifecycle_status = "DELISTED"
        await session.commit()
    result = await profile(factory, tmp_path, seed.aapl)
    assert result["venue"]["mic"] is None
    assert result["venue"]["lifecycle_status"] == "DELISTED"


async def test_an_instrument_that_vanishes_between_the_check_and_the_read_fails_closed(
    factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await seed_master(factory)
    real = market_tools.get_instrument_details
    calls = {"n": 0}

    async def vanishing(session: Any, instrument_id: uuid.UUID) -> Any:
        calls["n"] += 1
        return await real(session, instrument_id) if calls["n"] == 1 else None

    monkeypatch.setattr(market_tools, "get_instrument_details", vanishing)
    outcome = await call(
        factory, tmp_path, "get_instrument_profile", {"instrument_id": str(seed.aapl)}
    )
    assert outcome.reason is Reason.EXECUTION_ERROR and outcome.details == ("LookupError",)
