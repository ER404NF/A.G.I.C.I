"""Cases the break-check of the 04-06 modules showed the first test file did not pin (CLOSEOUT
04-06; ADR-0085). Same fixtures and helpers as ``test_corporate_actions_postgres``."""

from __future__ import annotations

import argparse
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from tests.integration.conftest import Factory
from tests.integration.test_corporate_actions_postgres import (
    AAPL,
    DIVIDEND,
    FORWARD,
    KEY_ID,
    NOW,
    SECRET,
    FakeSource,
    build,
    capture,
    page,
    put_raw,
    read,
    row,
    seed,
    store,
)
from trading_platform.marketdata import cli
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.corporate_action_fetch import refresh_corporate_actions
from trading_platform.marketdata.db_models import MarketDataIngestRun
from trading_platform.marketdata.enums import AdjustmentMode
from trading_platform.marketdata.models import NS_PER_SECOND


class TestRefreshAccumulatesAcrossPages:
    async def refresh(self, factory: Factory, source: FakeSource, **kwargs: Any):  # type: ignore[no-untyped-def]
        async with factory() as session:
            report = await refresh_corporate_actions(
                session,
                source,
                kwargs.pop("symbols", ["aapl"]),
                date(2020, 8, 1),
                date(2020, 9, 30),
                observed_at=NOW,
            )
            await session.commit()
        return report

    async def test_unreadable_items_are_summed_over_the_pages(self, factory: Factory) -> None:
        await seed(factory)
        source = FakeSource(
            page("t", forward_splits=[FORWARD, {"id": "bad1"}]),
            page(None, cash_dividends=[DIVIDEND, {"id": "bad2"}]),
        )
        report = await self.refresh(factory, source)
        assert report.unparsable == 2 and report.inserted == 2 and report.pages == 2

    async def test_unknown_types_are_summed_over_the_pages(self, factory: Factory) -> None:
        await seed(factory)
        source = FakeSource(
            page("t", tender_offers=[{"id": "a"}]),
            page(None, tender_offers=[{"id": "b"}, {"id": "c"}]),
        )
        report = await self.refresh(factory, source)
        assert report.unknown_types == {"tender_offers": 3}

    async def test_every_symbol_is_mapped_not_only_the_first(self, factory: Factory) -> None:
        ids = await seed(factory, "AAPL", "MSFT", "ZZZ")
        other = {**FORWARD, "id": "ms-1", "symbol": "MSFT"}
        third = {**FORWARD, "id": "zz-1", "symbol": "ZZZ"}
        report = await self.refresh(
            factory,
            FakeSource(page(forward_splits=[FORWARD, other, third])),
            symbols=["AAPL", "MSFT", "ZZZ"],
        )
        assert report.unmapped == 0
        assert (await row(factory, "ms-1")).instrument_id == ids["MSFT"]
        assert (await row(factory, "zz-1")).instrument_id == ids["ZZZ"]

    async def test_a_long_answer_is_read_in_full_within_the_page_guard(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        pages = [page(f"t{i}") for i in range(5)] + [page(None, forward_splits=[FORWARD])]
        source = FakeSource(*pages)
        report = await self.refresh(factory, source)
        assert report.error is None and report.pages == 6 and report.inserted == 1


class TestStoreEdgeCases:
    async def test_a_mapped_row_is_never_moved_to_another_instrument(
        self, factory: Factory
    ) -> None:
        ids = await seed(factory, "AAPL", "MSFT")
        await store(factory, page(forward_splits=[FORWARD]), ids=ids)
        elsewhere = {"AAPL": ids["MSFT"]}
        await store(
            factory, page(forward_splits=[FORWARD]), at=NOW + timedelta(hours=1), ids=elsewhere
        )
        assert (await row(factory, "fs-1")).instrument_id == AAPL

    async def test_the_same_effective_date_is_ordered_by_id(self, factory: Factory) -> None:
        await seed(factory)
        # the id that sorts first belongs to the LATER date: ordering must follow the date first
        early = {**DIVIDEND, "id": "z-early", "ex_date": "2020-01-02", "process_date": "2020-01-02"}
        late = {**DIVIDEND, "id": "a-late", "ex_date": "2020-06-01", "process_date": "2020-06-01"}
        tie_b = {**DIVIDEND, "id": "tie-b", "ex_date": "2020-03-01", "process_date": "2020-03-01"}
        tie_a = {**DIVIDEND, "id": "tie-a", "ex_date": "2020-03-01", "process_date": "2020-03-01"}
        await store(factory, page(cash_dividends=[late, tie_b, early, tie_a]))
        async with factory() as session:
            rows = await repo.corporate_actions_for(session, AAPL)
        assert [r.provider_action_id for r in rows] == ["z-early", "tie-a", "tie-b", "a-late"]


class TestAdjustedBuildDetails:
    async def test_two_dividends_are_counted_as_two(self, factory: Factory, tmp_path: Path) -> None:
        await seed(factory)
        await put_raw(factory, tmp_path)
        second = {**DIVIDEND, "id": "cd-2", "ex_date": "2020-08-14", "process_date": "2020-08-14"}
        await store(factory, page(cash_dividends=[DIVIDEND, second]))
        result = await build(factory, tmp_path)
        assert result.not_applied == {"CASH_DIVIDEND": 2}

    async def test_the_derived_bars_are_stamped_with_the_time_of_the_build(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await put_raw(factory, tmp_path)
        await store(factory, page(forward_splits=[FORWARD]))
        await build(factory, tmp_path)
        stamped = int(NOW.timestamp()) * NS_PER_SECOND
        assert {b.last_observed_at_ns for b in read(tmp_path, AdjustmentMode.DERIVED_CUSTOM)} == {
            stamped
        }
        assert {b.last_observed_at_ns for b in read(tmp_path, AdjustmentMode.RAW)} != {stamped}

    async def test_a_derivation_is_not_a_provider_request(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await put_raw(factory, tmp_path)
        await store(factory, page(forward_splits=[FORWARD]))
        await build(factory, tmp_path)
        async with factory() as session:
            counts = (
                (await session.execute(select(MarketDataIngestRun.request_count))).scalars().all()
            )
        assert sorted(counts) == [0, 1]  # the RAW fetch's one request, the derivation's none


class TestCommandEdgeCases:
    ARGS = {"symbols": "aapl, msft", "start": "2020-08-01", "end": "2020-09-30"}

    async def test_the_report_counts_only_the_symbols_and_dates_asked_about(
        self, factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        ids = await seed(factory, "AAPL", "GOOG")
        inside = FORWARD
        before = {**FORWARD, "id": "old", "process_date": "2019-01-01"}
        after = {**FORWARD, "id": "new", "process_date": "2021-01-01"}
        other = {**FORWARD, "id": "g", "symbol": "GOOG"}
        await store(factory, page(forward_splits=[inside, before, after, other]), ids=ids)
        work = capture(monkeypatch, cli._cmd_corporate_actions_refresh, execute=False, **self.ARGS)
        assert (await work(factory, tmp_path))["stored_actions_in_range"] == 1

    async def test_a_single_day_range_is_allowed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        report = {
            "symbols": ["AAPL"],
            "range": ["a", "b"],
            "stored_actions_in_range": 0,
            "would_request": "x",
            "mutated": False,
        }
        monkeypatch.setattr(cli, "_with_factory", lambda work: report)
        arguments = {
            "symbols": "AAPL",
            "start": "2020-08-01",
            "end": "2020-08-01",
            "execute": False,
            "json": True,
        }
        assert cli._cmd_corporate_actions_refresh(argparse.Namespace(**arguments)) == 0

    def test_the_source_puts_the_key_and_the_secret_in_their_own_headers(
        self, no_alpaca_keys: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)
        source = cli._corporate_action_source()
        assert source is not None
        assert source._headers["APCA-API-KEY-ID"] == KEY_ID
        assert source._headers["APCA-API-SECRET-KEY"] == SECRET

    def test_an_empty_adjusted_range_is_refused(self, capsys: pytest.CaptureFixture[str]) -> None:
        arguments = {
            "instrument": str(AAPL),
            "timeframe": 86400,
            "start": "2020-08-01",
            "end": "2020-08-01",
            "known_at": None,
            "execute": False,
            "json": True,
        }
        assert cli._cmd_adjusted_series(argparse.Namespace(**arguments)) == 2
        assert "before" in capsys.readouterr().out

    async def test_the_dry_run_lists_only_what_was_known_at_the_given_moment(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await seed(factory)
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)
        await store(factory, page(forward_splits=[FORWARD]), at=NOW)
        arguments: dict[str, Any] = {
            "instrument": str(AAPL),
            "timeframe": 86400,
            "start": "2020-08-25",
            "end": "2020-09-05",
            "execute": False,
        }
        early = capture(monkeypatch, cli._cmd_adjusted_series, known_at="2026-01-01", **arguments)
        assert (await early(factory, tmp_path))["splits_known"] == []
        late = capture(monkeypatch, cli._cmd_adjusted_series, known_at="2026-12-31", **arguments)
        assert len((await late(factory, tmp_path))["splits_known"]) == 1

    async def test_the_ratio_is_shown_without_trailing_zeros(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await seed(factory)
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)
        await store(factory, page(forward_splits=[{**FORWARD, "new_rate": 4.0}]))
        arguments = {
            "instrument": str(AAPL),
            "timeframe": 86400,
            "start": "2020-08-25",
            "end": "2020-09-05",
            "execute": False,
            "known_at": None,
        }
        work = capture(monkeypatch, cli._cmd_adjusted_series, **arguments)
        assert (await work(factory, tmp_path))["splits_known"][0]["ratio"] == "4"

    async def test_a_second_build_reports_that_it_changed_nothing(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await seed(factory)
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)
        await put_raw(factory, tmp_path)
        await store(factory, page(forward_splits=[FORWARD]))
        arguments = {
            "instrument": str(AAPL),
            "timeframe": 86400,
            "start": "2020-08-25",
            "end": "2020-09-05",
            "execute": True,
            "known_at": None,
        }
        work = capture(monkeypatch, cli._cmd_adjusted_series, **arguments)
        assert (await work(factory, tmp_path))["mutated"] is True
        again = capture(monkeypatch, cli._cmd_adjusted_series, **arguments)
        second = await again(factory, tmp_path)
        assert second["mutated"] is False and second["written"] == 0
