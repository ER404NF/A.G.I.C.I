"""Refreshing the stored U.S. session calendar from Alpaca's answer (CLOSEOUT 04-12; ADR-0081)
against real PostgreSQL. The source is a local object that returns the documented shape: nothing
contacts Alpaca."""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from tests.integration.conftest import Factory
from trading_platform.marketdata import cli
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.calendar import (
    US_EQUITY_GROUP,
    parse_alpaca_calendar,
)
from trading_platform.marketdata.calendar_fetch import refresh_us_equity_calendar
from trading_platform.marketdata.db_models import MarketSession
from trading_platform.marketdata.enums import SessionKind
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory

NOW = datetime(2026, 3, 9, 12, 0, tzinfo=UTC)
THU, FRI = date(2026, 3, 5), date(2026, 3, 6)


def day(
    when: date,
    *,
    close: str = "16:00",
    session_open: str | None = "0400",
    session_close: str | None = "2000",
) -> dict[str, str]:
    row = {
        "date": when.isoformat(),
        "open": "09:30",
        "close": close,
        "settlement_date": when.isoformat(),
    }
    if session_open:
        row["session_open"] = session_open
    if session_close:
        row["session_close"] = session_close
    return row


class Source:
    """What the client would return: a scripted body, or an error."""

    def __init__(self, body: object = None, *, error: ProviderError | None = None) -> None:
        self.body = body
        self.error = error
        self.calls: list[tuple[date, date]] = []
        self.closed = False

    async def fetch(self, start: date, end: date) -> bytes:
        self.calls.append((start, end))
        if self.error is not None:
            raise self.error
        if isinstance(self.body, bytes):
            return self.body
        return json.dumps(self.body).encode()

    async def aclose(self) -> None:
        self.closed = True


async def refresh(factory: Factory, source: Source, start: date, end: date) -> Any:
    async with factory() as session:
        report = await refresh_us_equity_calendar(session, source, start, end, observed_at=NOW)
        await session.commit()
    return report


async def stored(factory: Factory, group: str = US_EQUITY_GROUP) -> set[tuple[date, str]]:
    async with factory() as session:
        rows = (
            (await session.execute(select(MarketSession).where(MarketSession.venue_group == group)))
            .scalars()
            .all()
        )
    return {(row.session_date, row.session_kind) for row in rows}


def ordinary(*days: date) -> set[tuple[date, str]]:
    return {(d, kind) for d in days for kind in ("PREMARKET", "REGULAR", "AFTERMARKET")}


class TestStoring:
    async def test_each_ordinary_day_becomes_three_sessions_and_the_report_counts_them(
        self, factory: Factory
    ) -> None:
        source = Source([day(THU), day(FRI)])
        report = await refresh(factory, source, THU, FRI)
        assert source.calls == [(THU, FRI)]
        assert report.error is None and report.days_returned == 2
        assert report.rows_stored == 6 and report.rows_removed == 0
        assert report.unparsable == 0 and report.outside_range == 0 and report.warnings == []
        assert await stored(factory) == ordinary(THU, FRI)

    async def test_the_stored_rows_label_a_minute_with_its_session(self, factory: Factory) -> None:
        await refresh(factory, Source([day(FRI)]), FRI, FRI)
        async with factory() as session:
            calendar = await repo.load_calendar(session, US_EQUITY_GROUP, FRI, FRI)

        def at(hour: int, minute: int) -> int:
            return int(datetime(2026, 3, 6, hour, minute, tzinfo=UTC).timestamp()) * NS_PER_SECOND

        assert calendar.kind_at(at(9, 30)) is SessionKind.PREMARKET  # 04:30 New York
        assert calendar.kind_at(at(14, 30)) is SessionKind.REGULAR  # 09:30 New York
        assert calendar.kind_at(at(21, 0)) is SessionKind.AFTERMARKET  # 16:00 New York

    async def test_a_second_refresh_changes_nothing(self, factory: Factory) -> None:
        body = [day(THU), day(FRI)]
        await refresh(factory, Source(body), THU, FRI)
        again = await refresh(factory, Source(body), THU, FRI)
        assert again.rows_stored == 6 and again.rows_removed == 0
        assert await stored(factory) == ordinary(THU, FRI)

    async def test_an_early_close_correction_overwrites_the_days_times(
        self, factory: Factory
    ) -> None:
        await refresh(factory, Source([day(FRI)]), FRI, FRI)
        await refresh(factory, Source([day(FRI, close="13:00")]), FRI, FRI)
        async with factory() as session:
            regular = await session.get(MarketSession, (US_EQUITY_GROUP, FRI, "REGULAR"))
        assert regular is not None
        assert regular.close_at == datetime(2026, 3, 6, 18, 0, tzinfo=UTC)  # 13:00 New York (EST)

    async def test_the_source_is_recorded_on_every_row(self, factory: Factory) -> None:
        await refresh(factory, Source([day(FRI)]), FRI, FRI)
        async with factory() as session:
            rows = (await session.execute(select(MarketSession))).scalars().all()
        assert {row.source_id for row in rows} == {"alpaca_calendar"}
        assert {row.source_observed_at for row in rows} == {NOW}


class TestRemoval:
    async def test_a_day_the_answer_no_longer_lists_is_removed(self, factory: Factory) -> None:
        await refresh(factory, Source([day(THU), day(FRI)]), THU, FRI)
        report = await refresh(factory, Source([day(FRI)]), THU, FRI)  # Thursday became a closure
        assert report.rows_removed == 3 and report.error is None
        assert await stored(factory) == ordinary(FRI)

    async def test_a_closure_on_the_last_day_of_the_range_is_removed_too(
        self, factory: Factory
    ) -> None:
        await refresh(factory, Source([day(THU), day(FRI)]), THU, FRI)
        report = await refresh(factory, Source([day(THU)]), THU, FRI)  # Friday became a closure
        assert report.rows_removed == 3
        assert await stored(factory) == ordinary(THU)

    async def test_a_session_kind_the_day_no_longer_has_is_removed(self, factory: Factory) -> None:
        await refresh(factory, Source([day(FRI)]), FRI, FRI)
        report = await refresh(factory, Source([day(FRI, session_close=None)]), FRI, FRI)
        assert report.rows_removed == 1
        assert await stored(factory) == {(FRI, "PREMARKET"), (FRI, "REGULAR")}

    async def test_only_the_range_asked_for_is_touched(self, factory: Factory) -> None:
        await refresh(factory, Source([day(THU), day(FRI)]), THU, FRI)
        report = await refresh(factory, Source([day(FRI)]), FRI, FRI)  # Thursday is out of range
        assert report.rows_removed == 0
        assert await stored(factory) == ordinary(THU, FRI)

    async def test_another_venue_groups_rows_are_never_removed(self, factory: Factory) -> None:
        other = parse_alpaca_calendar(json.dumps([day(FRI)]).encode(), venue_group="BIST").records
        async with factory() as session:
            await repo.store_sessions(session, other, source_id="manual", observed_at=NOW)
            await session.commit()
        await refresh(factory, Source([day(THU), day(FRI)]), THU, FRI)
        report = await refresh(factory, Source([day(THU)]), THU, FRI)  # US Friday became a closure
        assert report.rows_removed == 3
        assert await stored(factory) == ordinary(THU)  # the U.S. Friday is gone ...
        assert await stored(factory, "BIST") == ordinary(FRI)  # ... the other venue's is not

    async def test_the_range_edges_are_inclusive(self, factory: Factory) -> None:
        await refresh(factory, Source([day(THU), day(FRI)]), THU, FRI)
        async with factory() as session:
            assert (
                await repo.delete_sessions_not_listed(session, US_EQUITY_GROUP, THU, FRI, set())
                == 6
            )
            await session.commit()
        assert await stored(factory) == set()

    async def test_nothing_is_removed_when_the_answer_looks_wrong(self, factory: Factory) -> None:
        await refresh(factory, Source([day(THU), day(FRI)]), THU, FRI)
        broken = {"date": "not a date", "open": "09:30", "close": "16:00"}
        report = await refresh(factory, Source([day(FRI), broken]), THU, FRI)
        assert report.unparsable == 1 and report.rows_removed == 0
        assert any("NOT removed" in w for w in report.warnings)
        assert any(w.startswith("INVALID_ROW") for w in report.warnings)  # the parser's own words
        assert await stored(factory) == ordinary(THU, FRI)

    async def test_rows_outside_the_range_are_ignored_and_remove_nothing(
        self, factory: Factory
    ) -> None:
        await refresh(factory, Source([day(THU), day(FRI)]), THU, FRI)
        elsewhere = day(date(2026, 4, 1))
        report = await refresh(factory, Source([day(FRI), elsewhere]), THU, FRI)
        assert report.outside_range == 3 and report.rows_removed == 0
        assert any("fell outside" in w for w in report.warnings)
        assert await stored(factory) == ordinary(THU, FRI)  # April was never stored

    async def test_an_empty_answer_never_deletes_what_is_stored(self, factory: Factory) -> None:
        await refresh(factory, Source([day(THU), day(FRI)]), THU, FRI)
        report = await refresh(factory, Source([]), THU, FRI)
        assert report.days_returned == 0 and report.rows_removed == 0
        assert any("lists no market days" in w and "6 stored" in w for w in report.warnings)
        assert await stored(factory) == ordinary(THU, FRI)

    async def test_an_empty_answer_for_an_empty_range_is_not_a_warning(
        self, factory: Factory
    ) -> None:
        report = await refresh(factory, Source([]), date(2026, 3, 7), date(2026, 3, 8))  # weekend
        assert report.error is None and report.warnings == [] and report.rows_stored == 0


class TestFailures:
    async def test_a_failed_fetch_reports_the_error_and_changes_nothing(
        self, factory: Factory
    ) -> None:
        await refresh(factory, Source([day(FRI)]), FRI, FRI)
        failing = Source(
            error=ProviderError("alpaca", ProviderErrorCategory.RATE_LIMIT, "HTTP 429")
        )
        report = await refresh(factory, failing, FRI, FRI)
        assert report.error is not None and "RATE_LIMIT" in report.error
        assert report.rows_stored == 0 and report.rows_removed == 0
        assert await stored(factory) == ordinary(FRI)

    @pytest.mark.parametrize("body", [b"<html>maintenance</html>", b'{"not": "a list"}', b"  "])
    async def test_an_unreadable_answer_reports_the_error_and_changes_nothing(
        self, factory: Factory, body: bytes
    ) -> None:
        await refresh(factory, Source([day(FRI)]), FRI, FRI)
        report = await refresh(factory, Source(body), FRI, FRI)
        assert report.error is not None and "could not be read" in report.error
        assert report.rows_stored == 0 and report.rows_removed == 0
        assert await stored(factory) == ordinary(FRI)


class TestSummary:
    async def test_the_summary_counts_rows_and_dates_in_a_range(self, factory: Factory) -> None:
        await refresh(factory, Source([day(THU), day(FRI)]), THU, FRI)
        async with factory() as session:
            assert await repo.calendar_summary(session, US_EQUITY_GROUP) == (6, THU, FRI)
            assert await repo.calendar_summary(session, US_EQUITY_GROUP, FRI, FRI) == (3, FRI, FRI)
            assert await repo.calendar_summary(session, US_EQUITY_GROUP, None, THU) == (3, THU, THU)
            assert await repo.calendar_summary(session, "BIST") == (0, None, None)


# -- the command and the doctor line --------------------------------------------------------------
async def run_command(
    monkeypatch: pytest.MonkeyPatch, factory: Factory, tmp_path: Path, **arguments: Any
) -> int:
    """Run the synchronous CLI function in a thread, handing its database work to this loop."""

    loop = asyncio.get_running_loop()

    def with_factory(work: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(work(factory, tmp_path), loop).result(30)

    monkeypatch.setattr(cli, "_with_factory", with_factory)
    return await asyncio.to_thread(
        cli._cmd_calendar_refresh, argparse.Namespace(json=True, execute=False, **arguments)
    )


class TestCommand:
    async def test_without_execute_nothing_is_contacted_or_changed(
        self,
        factory: Factory,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        await refresh(factory, Source([day(FRI)]), FRI, FRI)
        april = date(2026, 4, 2)  # stored, but outside the range asked about below
        await refresh(factory, Source([day(april)]), april, april)

        def forbidden() -> None:
            raise AssertionError("a dry run must not build a client")

        monkeypatch.setattr(cli, "_calendar_source", forbidden)
        code = await run_command(
            monkeypatch, factory, tmp_path, start="2026-03-01", end="2026-03-31"
        )
        report = json.loads(capsys.readouterr().out)
        assert code == 0 and report["mutated"] is False
        assert report["stored_rows_in_range"] == 3
        assert report["stored_first"] == "2026-03-06" and report["stored_last"] == "2026-03-06"
        assert "GET /v2/calendar start=2026-03-01 end=2026-03-31" in report["would_request"]
        assert await stored(factory) == ordinary(FRI) | ordinary(april)

    @pytest.mark.parametrize(
        ("start", "end"), [("2026-13-01", "2026-03-01"), ("2026-03-01", "soon"), ("", "")]
    )
    def test_a_bad_date_is_refused_before_anything_else(
        self, start: str, end: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = cli._cmd_calendar_refresh(
            argparse.Namespace(json=False, execute=True, start=start, end=end)
        )
        assert code == 2 and "YYYY-MM-DD" in capsys.readouterr().out

    def test_a_reversed_range_is_refused(self, capsys: pytest.CaptureFixture[str]) -> None:
        code = cli._cmd_calendar_refresh(
            argparse.Namespace(json=False, execute=True, start="2026-03-06", end="2026-03-01")
        )
        assert code == 2 and "after" in capsys.readouterr().out

    def test_execute_without_keys_says_which_are_missing_and_contacts_nothing(
        self,
        no_alpaca_keys: None,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        def forbidden(*args: Any) -> None:
            raise AssertionError("no database or network without keys")

        monkeypatch.setattr(cli, "_with_factory", forbidden)
        code = cli._cmd_calendar_refresh(
            argparse.Namespace(json=False, execute=True, start="2026-03-01", end="2026-03-06")
        )
        out = capsys.readouterr().out
        assert code == 2 and "Alpaca keys are not configured" in out
        assert "ALPACA_API_KEY_ID" in out and "ALPACA_API_SECRET_KEY" in out

    async def test_execute_stores_the_sessions_commits_and_closes_the_client(
        self,
        factory: Factory,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setenv("ALPACA_API_KEY_ID", "test-key-id")
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", "test-secret")
        source = Source([day(THU), day(FRI)])
        monkeypatch.setattr(cli, "_calendar_source", lambda: source)
        loop = asyncio.get_running_loop()

        def with_factory(work: Any) -> Any:
            return asyncio.run_coroutine_threadsafe(work(factory, tmp_path), loop).result(30)

        monkeypatch.setattr(cli, "_with_factory", with_factory)
        code = await asyncio.to_thread(
            cli._cmd_calendar_refresh,
            argparse.Namespace(json=True, execute=True, start="2026-03-05", end="2026-03-06"),
        )
        report = json.loads(capsys.readouterr().out)
        assert code == 0 and report["mutated"] is True and report["rows_stored"] == 6
        assert source.calls == [(THU, FRI)] and source.closed
        assert await stored(factory) == ordinary(THU, FRI)  # committed, visible to a new session
        assert "test-secret" not in json.dumps(report)

    async def test_a_failed_fetch_exits_1_stores_nothing_and_still_closes_the_client(
        self,
        factory: Factory,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setenv("ALPACA_API_KEY_ID", "test-key-id")
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", "test-secret")
        source = Source(error=ProviderError("alpaca", ProviderErrorCategory.AUTH, "HTTP 401"))
        monkeypatch.setattr(cli, "_calendar_source", lambda: source)
        loop = asyncio.get_running_loop()
        monkeypatch.setattr(
            cli,
            "_with_factory",
            lambda work: asyncio.run_coroutine_threadsafe(work(factory, tmp_path), loop).result(30),
        )
        code = await asyncio.to_thread(
            cli._cmd_calendar_refresh,
            argparse.Namespace(json=True, execute=True, start="2026-03-05", end="2026-03-06"),
        )
        report = json.loads(capsys.readouterr().out)
        assert code == 1 and report["mutated"] is False and "AUTH" in report["error"]
        assert source.closed and await stored(factory) == set()

    def test_the_source_helper_is_none_without_keys_and_a_client_with_them(
        self, no_alpaca_keys: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert cli._calendar_source() is None
        monkeypatch.setenv("ALPACA_API_KEY_ID", "test-key-id")
        assert cli._calendar_source() is None  # one key is not enough
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", "test-secret")
        source = cli._calendar_source()
        assert source is not None and "test-secret" not in repr(source)


class TestDoctorLine:
    async def test_an_empty_table_says_what_it_means_and_is_not_a_failure(
        self, factory: Factory
    ) -> None:
        line = await cli._calendar_check(factory)
        assert line.startswith("none stored") and "UNKNOWN" in line and "calendar-refresh" in line
        assert not line.startswith("FAILED")

    async def test_stored_rows_are_counted_with_their_date_range(self, factory: Factory) -> None:
        await refresh(factory, Source([day(THU), day(FRI)]), THU, FRI)
        assert await cli._calendar_check(factory) == "6 session rows, 2026-03-05 .. 2026-03-06"

    async def test_a_broken_database_is_a_failed_check(self) -> None:
        def broken() -> Any:
            raise RuntimeError("no database")

        assert (await cli._calendar_check(broken)).startswith("FAILED: RuntimeError")  # type: ignore[arg-type]
