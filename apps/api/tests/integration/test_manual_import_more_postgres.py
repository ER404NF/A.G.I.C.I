"""Cases the break-check of the 04-10 modules showed the first test files did not pin, and the
mixed-label rule they led to (CLOSEOUT 04-10; ADR-0087)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from tests.integration.conftest import Factory
from tests.integration.test_manual_import_postgres import THYAO, Files, run, seed
from tests.integration.test_manual_import_serving_postgres import END, START, served, service
from tests.unit.marketdata.test_canonical_models import make_bar
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.db_models import MarketDataIngestRun
from trading_platform.marketdata.ingest import IngestRequest, ingest_bars
from trading_platform.marketdata.manual_import import (
    FEED_ID,
    MAX_REASONS,
    PROVIDER_ID,
)
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.parquet_store import HistoricalBarStore

NEXT_DAY = "date,open,high,low,close,volume\n2026-03-05,1,2,1,2,3\n"
DAY = 86400


async def import_two(
    factory: Factory, tmp_path: Path, first_official: bool, second_official: bool
) -> list[Any]:
    reports = [
        await run(factory, Files(tmp_path / "one").write(), tmp_path, official=first_official)
    ]
    second = Files(tmp_path / "two").write(
        NEXT_DAY, first_row_date="2026-03-05", last_row_date="2026-03-05"
    )
    reports.append(await run(factory, second, tmp_path, official=second_official))
    return reports


class TestTheLowerClaimWins:
    @pytest.mark.parametrize(
        ("first", "second", "expected"),
        [
            (False, False, "MANUAL_IMPORTED"),
            (True, True, "OFFICIAL_DELAYED_MANUAL"),
            (False, True, "MANUAL_IMPORTED"),  # official data added to a manual series
            (True, False, "MANUAL_IMPORTED"),
        ],
    )
    async def test_a_series_is_labelled_by_the_lowest_claim_it_holds(
        self, factory: Factory, tmp_path: Path, first: bool, second: bool, expected: str
    ) -> None:
        await seed(factory)
        reports = await import_two(factory, tmp_path, first, second)
        assert reports[1].series_quality == expected
        result = await served(factory, tmp_path)
        assert result.source is not None and result.source.quality.value == expected
        async with factory() as session:
            stored = await repo.coverage_quality(
                session,
                instrument_id=THYAO,
                provider_id=PROVIDER_ID,
                feed_id=FEED_ID,
                timeframe_seconds=DAY,
                adjustment_mode="RAW",
            )
        assert stored == expected

    async def test_each_bar_keeps_the_label_of_its_own_file(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await import_two(factory, tmp_path, False, True)
        bars = HistoricalBarStore(tmp_path / "bars").read_bars(
            provider_id=PROVIDER_ID,
            feed_id=FEED_ID,
            timeframe_seconds=DAY,
            instrument_id=THYAO,
            start_ns=0,
            end_ns=2**62,
        )
        assert [b.quality.value for b in bars] == ["MANUAL_IMPORTED"] * 3 + [
            "OFFICIAL_DELAYED_MANUAL"
        ]

    async def test_the_first_import_reports_its_own_label_as_the_series_label(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        report = await run(factory, Files(tmp_path / "one").write(), tmp_path, official=True)
        assert report.series_quality == "OFFICIAL_DELAYED_MANUAL"


class TestWhatCountsAsImportedCoverage:
    async def test_only_the_import_provider_counts(self, factory: Factory, tmp_path: Path) -> None:
        await seed(factory)
        start = 1_800_000_000 * NS_PER_SECOND
        other = make_bar(
            start,
            instrument_id=THYAO,
            provider_id="yahoo_yfinance",
            feed_id="x",
            timeframe_seconds=DAY,
            bar_end_ns=start + DAY * NS_PER_SECOND,
        )
        await ingest_bars(
            factory,
            HistoricalBarStore(tmp_path / "bars"),
            [other],
            now=datetime(2026, 11, 6, tzinfo=UTC),
            request=IngestRequest(),
        )
        result = await served(factory, tmp_path)
        assert result.source is None  # another provider's data is not an import

    async def test_only_raw_coverage_counts(self, factory: Factory, tmp_path: Path) -> None:
        await seed(factory)
        await run(factory, Files(tmp_path / "one").write(adjustment="SPLIT_ADJUSTED"), tmp_path)
        result = await served(factory, tmp_path)
        assert result.source is None and result.bars == []  # nothing RAW is stored to serve

    async def test_a_plan_says_why_an_import_cannot_be_fetched_and_why_none_exists(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        async with factory() as session:
            before = await service(session, tmp_path / "bars").plan_backfill(
                THYAO, timeframe_seconds=DAY, start_ns=START, end_ns=END, now_ns=END
            )
        assert before.request is None and "no official BIST coverage" in (
            before.unavailable_reason or ""
        )
        await run(factory, Files(tmp_path / "one").write(), tmp_path)
        async with factory() as session:
            after = await service(session, tmp_path / "bars").plan_backfill(
                THYAO, timeframe_seconds=DAY, start_ns=START, end_ns=END, now_ns=END
            )
        assert after.request is None and "no feed" in (after.unavailable_reason or "")


class TestRefusalsMore:
    def test_the_reason_limit_is_twenty(self) -> None:
        assert MAX_REASONS == 20

    @pytest.mark.parametrize("zone", ["../escape", "/abs/path", "a" * 300])
    async def test_a_time_zone_that_is_not_even_a_zone_name_is_refused(
        self, factory: Factory, tmp_path: Path, zone: str
    ) -> None:
        await seed(factory)
        report = await run(factory, Files(tmp_path / "one").write(timezone=zone), tmp_path)
        assert report.accepted is False and "not a known zone" in report.reasons[0]

    @pytest.mark.parametrize("stamp", ["2026-03-02 09:30", "2026-03-02T00:00:00", "2026-03-02Z"])
    async def test_a_date_with_a_time_is_not_a_date(
        self, factory: Factory, tmp_path: Path, stamp: str
    ) -> None:
        await seed(factory)
        csv = f"date,open,high,low,close,volume\n{stamp},1,2,1,2,3\n"
        files = Files(tmp_path / "one").write(
            csv, first_row_date="2026-03-02", last_row_date="2026-03-02"
        )
        report = await run(factory, files, tmp_path)
        assert report.reasons == ["line 2: date is not YYYY-MM-DD"]

    async def test_a_field_too_large_for_csv_is_a_reason_not_a_crash(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        csv = "date,open,high,low,close,volume\n2026-03-02," + "9" * 200_000 + ",2,1,2,3\n"
        report = await run(factory, Files(tmp_path / "one").write(csv), tmp_path)
        assert report.accepted is False and "not readable CSV" in report.reasons[0]

    async def test_an_import_is_not_a_provider_request(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await run(factory, Files(tmp_path / "one").write(), tmp_path)
        async with factory() as session:
            counts = (
                (await session.execute(select(MarketDataIngestRun.request_count))).scalars().all()
            )
        assert counts == [0]


def test_a_refused_executed_run_says_where_the_pair_went(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    settings_factory,  # type: ignore[no-untyped-def]
    tmp_path: Path,
) -> None:
    import argparse
    import uuid

    from trading_platform.core import config
    from trading_platform.marketdata import cli

    monkeypatch.setattr(config, "get_settings", lambda: settings_factory(data_root=tmp_path))
    refused = {
        "data_file": "t.csv",
        "symbol": "THYAO",
        "quality": "MANUAL_IMPORTED",
        "rows": 0,
        "first_date": None,
        "last_date": None,
        "reasons": ["line 2: x"],
        "executed": True,
        "bars_written": 0,
        "stored_at": None,
        "accepted": False,
    }
    monkeypatch.setattr(cli, "_with_factory", lambda work: refused)
    arguments = {
        "file": "t",
        "manifest": "m",
        "instrument": str(uuid.uuid4()),
        "official": False,
        "execute": True,
        "json": False,
    }
    assert cli._cmd_import_bist_csv(argparse.Namespace(**arguments)) == 1
    assert f"moved to        {tmp_path / 'imports' / 'rejected'}" in capsys.readouterr().out


class TestSeriesAreKeptApart:
    async def test_a_declaration_on_one_adjustment_does_not_relabel_another(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await run(
            factory, Files(tmp_path / "one").write(), tmp_path, official=True
        )  # RAW, official
        split = Files(tmp_path / "two").write(adjustment="SPLIT_ADJUSTED")
        await run(factory, split, tmp_path)  # a manual SPLIT_ADJUSTED file for the same days
        result = await served(factory, tmp_path)
        assert result.source is not None
        assert (
            result.source.quality.value == "OFFICIAL_DELAYED_MANUAL"
        )  # the RAW series is untouched
        async with factory() as session:
            split_quality = await repo.coverage_quality(
                session,
                instrument_id=THYAO,
                provider_id=PROVIDER_ID,
                feed_id=FEED_ID,
                timeframe_seconds=DAY,
                adjustment_mode="SPLIT_ADJUSTED",
            )
        assert split_quality == "MANUAL_IMPORTED"


class TestCoverageReasonsMore:
    async def test_other_providers_and_other_adjustments_do_not_make_an_import(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        start = 1_800_000_000 * NS_PER_SECOND
        other = make_bar(
            start,
            instrument_id=THYAO,
            provider_id="yahoo_yfinance",
            feed_id="x",
            timeframe_seconds=DAY,
            bar_end_ns=start + DAY * NS_PER_SECOND,
        )
        await ingest_bars(
            factory,
            HistoricalBarStore(tmp_path / "bars"),
            [other],
            now=datetime(2026, 11, 6, tzinfo=UTC),
            request=IngestRequest(),
        )
        async with factory() as session:
            plan = await service(session, tmp_path / "bars").plan_backfill(
                THYAO, timeframe_seconds=DAY, start_ns=START, end_ns=END, now_ns=END
            )
        assert "no official BIST coverage" in (plan.unavailable_reason or "")
        await run(factory, Files(tmp_path / "one").write(adjustment="SPLIT_ADJUSTED"), tmp_path)
        async with factory() as session:
            plan = await service(session, tmp_path / "bars").plan_backfill(
                THYAO, timeframe_seconds=DAY, start_ns=START, end_ns=END, now_ns=END
            )
        assert "no official BIST coverage" in (plan.unavailable_reason or "")

    async def test_the_instruments_own_answer_beats_a_configured_default_of_coverage(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        from trading_platform.marketdata.providers.policy import DeploymentMode, SourcePolicy
        from trading_platform.marketdata.providers.resolver import (
            MarketDataResolver,
            ResolverConfig,
        )
        from trading_platform.marketdata.query_service import MarketDataQueryService

        await seed(factory)
        policy = SourcePolicy()
        resolver = MarketDataResolver(policy, ResolverConfig(official_bist_coverage=True))
        async with factory() as session:
            svc = MarketDataQueryService(
                session,
                HistoricalBarStore(tmp_path / "bars"),
                resolver,
                policy,
                deployment_mode=DeploymentMode.LOCAL_PERSONAL,
            )
            plan = await svc.plan_backfill(
                THYAO, timeframe_seconds=DAY, start_ns=START, end_ns=END, now_ns=END
            )
        # no import is stored, so the configured default of "covered" is overridden
        assert "no official BIST coverage" in (plan.unavailable_reason or "")
