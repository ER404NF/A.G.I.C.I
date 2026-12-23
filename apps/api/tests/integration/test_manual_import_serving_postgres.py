"""An imported Borsa Istanbul file is served like any other series, labelled by what was declared,
and the command around it (CLOSEOUT 04-10; ADR-0087). Real PostgreSQL and Parquet."""

from __future__ import annotations

import argparse
import uuid
from pathlib import Path
from typing import Any

import pytest

from tests.integration import test_manual_import_postgres as base
from tests.integration.conftest import Factory
from tests.integration.test_manual_import_postgres import (
    CSV,
    NOW,
    THYAO,
    Files,
    run,
    seed,
    stored,
)
from trading_platform.instruments.enums import InstrumentType
from trading_platform.marketdata import cli
from trading_platform.marketdata.enums import MarketDataQuality
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.providers.policy import (
    DeploymentMode,
    MarketDataPurpose,
    SourcePolicy,
)
from trading_platform.marketdata.providers.resolver import (
    DataKind,
    InstrumentContext,
    MarketDataResolver,
    ResolverConfig,
)
from trading_platform.marketdata.query_service import MarketDataQueryService

START, END = 1_700_000_000 * NS_PER_SECOND, 1_900_000_000 * NS_PER_SECOND


def service(session: Any, root: Path) -> MarketDataQueryService:
    policy = SourcePolicy(enabled_overrides={"coinbase_exchange": True})
    resolver = MarketDataResolver(policy, ResolverConfig(alpaca_configured=False))
    return MarketDataQueryService(
        session,
        HistoricalBarStore(root),
        resolver,
        policy,
        deployment_mode=DeploymentMode.LOCAL_PERSONAL,
    )


async def served(factory: Factory, tmp_path: Path) -> Any:
    async with factory() as session:
        return await service(session, tmp_path / "bars").get_bars(
            THYAO, timeframe_seconds=86400, start_ns=START, end_ns=END
        )


class TestTheResolverOverride:
    BIST = InstrumentContext(InstrumentType.EQUITY_COMMON, "XIST", "TR")

    def resolve(self, coverage: bool | None, config: bool = False) -> Any:
        resolver = MarketDataResolver(SourcePolicy(), ResolverConfig(official_bist_coverage=config))
        return resolver.resolve(
            self.BIST,
            data_kind=DataKind.BARS,
            purpose=MarketDataPurpose.CHART,
            deployment_mode=DeploymentMode.LOCAL_PERSONAL,
            official_bist_coverage=coverage,
        )

    def test_imported_coverage_selects_the_import_provider(self) -> None:
        decision = self.resolve(True)
        assert decision.available and decision.provider_id == "borsa_istanbul_import"
        assert decision.feed_id is None  # the stored feed is found from coverage

    def test_no_imported_coverage_leaves_no_source_while_the_fallback_is_off(self) -> None:
        decision = self.resolve(False)
        assert decision.available is False and decision.provider_id is None

    def test_the_instruments_own_answer_beats_the_configured_default(self) -> None:
        assert self.resolve(False, config=True).available is False
        assert self.resolve(True, config=False).available is True

    def test_no_answer_keeps_the_configured_default(self) -> None:
        assert self.resolve(None, config=True).provider_id == "borsa_istanbul_import"
        assert self.resolve(None, config=False).available is False


class TestServingAnImport:
    async def test_before_an_import_a_bist_instrument_has_no_source(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        result = await served(factory, tmp_path)
        assert result.source is None and result.bars == []

    async def test_after_an_import_the_bars_are_served_with_the_declared_label(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await run(factory, Files(tmp_path / "imports").write(), tmp_path)
        result = await served(factory, tmp_path)
        assert result.source is not None
        assert (result.source.provider_id, result.source.feed_id) == (
            "borsa_istanbul_import",
            "manual_csv",
        )
        assert (
            result.source.quality is MarketDataQuality.MANUAL_IMPORTED
        )  # not the policy's best case
        assert [b.close for b in result.bars] == [b.close for b in stored(tmp_path)]
        assert len(result.bars) == 3

    async def test_an_import_declared_official_is_labelled_official_delayed(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await run(factory, Files(tmp_path / "imports").write(), tmp_path, official=True)
        result = await served(factory, tmp_path)
        assert result.source is not None
        assert result.source.quality is MarketDataQuality.OFFICIAL_DELAYED_MANUAL

    async def test_when_both_labels_are_stored_the_lower_claim_is_shown(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await run(factory, Files(tmp_path / "one").write(), tmp_path, official=True)
        manifest_move = Files(tmp_path / "two").write(
            "date,open,high,low,close,volume\n2026-03-05,1,2,1,2,3\n",
            first_row_date="2026-03-05",
            last_row_date="2026-03-05",
        )
        await run(factory, manifest_move, tmp_path)  # a second file, not declared official
        result = await served(factory, tmp_path)
        assert (
            result.source is not None and result.source.quality is MarketDataQuality.MANUAL_IMPORTED
        )

    async def test_an_instrument_elsewhere_is_unaffected(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        # a crypto pair keeps its own source whether or not Borsa Istanbul data exists
        from tests.integration.test_marketdata_query_postgres import BTC, _seed_instruments

        await _seed_instruments(factory)
        async with factory() as session:
            plan = await service(session, tmp_path / "bars").plan_backfill(
                BTC, timeframe_seconds=60, start_ns=START, end_ns=END, now_ns=END
            )
        assert plan.source is not None and plan.source.provider_id == "coinbase_exchange"

    async def test_an_import_cannot_be_refetched_and_the_plan_says_why(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await run(factory, Files(tmp_path / "imports").write(), tmp_path)
        async with factory() as session:
            plan = await service(session, tmp_path / "bars").plan_backfill(
                THYAO, timeframe_seconds=86400, start_ns=START, end_ns=END, now_ns=END
            )
        # an import cannot be re-fetched: there is no feed to ask, and the plan says so
        assert plan.request is None and "no feed" in (plan.unavailable_reason or "")


class TestDryRun:
    async def test_a_dry_run_checks_everything_and_changes_nothing(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        files = Files(tmp_path / "imports").write()
        report = await run(factory, files, tmp_path, dry_run=True)
        assert report.accepted is False and report.reasons == [] and report.rows == 3
        assert report.bars_written == 0 and report.stored_at is None
        assert files.csv.exists() and files.manifest.exists() and stored(tmp_path) == []
        assert not files.accepted.exists() and not files.rejected.exists()

    async def test_a_refused_file_stays_where_it_is_in_a_dry_run(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        files = Files(tmp_path / "imports").write(market="NYSE")
        report = await run(factory, files, tmp_path, dry_run=True)
        assert report.reasons and files.csv.exists() and not files.rejected.exists()


class _Captured(Exception):
    def __init__(self, work: Any) -> None:
        self.work = work


def capture(monkeypatch: pytest.MonkeyPatch, **arguments: Any) -> Any:
    def stop(work: Any) -> Any:
        raise _Captured(work)

    monkeypatch.setattr(cli, "_with_factory", stop)
    try:
        cli._cmd_import_bist_csv(argparse.Namespace(json=True, **arguments))
    except _Captured as captured:
        return captured.work
    raise AssertionError("the command did not use _with_factory")


@pytest.fixture
def host(settings_factory, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:  # type: ignore[no-untyped-def]
    from trading_platform.core import config

    monkeypatch.setattr(config, "get_settings", lambda: settings_factory(data_root=tmp_path))
    return tmp_path


class TestTheCommand:
    def args(self, files: Files, **overrides: Any) -> dict[str, Any]:
        return {
            "file": str(files.csv),
            "manifest": str(files.manifest),
            "instrument": str(THYAO),
            "official": False,
            "execute": False,
            **overrides,
        }

    async def test_without_execute_it_only_checks(
        self, factory: Factory, tmp_path: Path, host: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await seed(factory)
        files = Files(tmp_path / "imports" / "inbox_parent").write()
        report = await capture(monkeypatch, **self.args(files))(factory, tmp_path / "bars")
        assert report["executed"] is False and report["rows"] == 3 and report["reasons"] == []
        assert files.csv.exists() and stored(tmp_path) == []

    async def test_execute_stores_the_bars_and_moves_the_pair_under_the_data_root(
        self, factory: Factory, tmp_path: Path, host: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await seed(factory)
        files = Files(tmp_path / "somewhere").write()
        work = capture(monkeypatch, **self.args(files, execute=True))
        report = await work(factory, tmp_path / "bars")
        assert report["accepted"] is True and report["bars_written"] == 3
        assert report["stored_at"] == str(tmp_path / "imports" / "accepted" / "thyao.csv")
        assert len(stored(tmp_path)) == 3

    async def test_execute_of_a_bad_file_moves_it_to_rejected_under_the_data_root(
        self, factory: Factory, tmp_path: Path, host: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await seed(factory)
        files = Files(tmp_path / "somewhere").write(market="NYSE")
        work = capture(monkeypatch, **self.args(files, execute=True))
        report = await work(factory, tmp_path / "bars")
        assert report["accepted"] is False and report["reasons"]
        assert (tmp_path / "imports" / "rejected" / "thyao.csv").exists()

    async def test_official_reaches_the_label(
        self, factory: Factory, tmp_path: Path, host: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await seed(factory)
        files = Files(tmp_path / "somewhere").write()
        work = capture(monkeypatch, **self.args(files, execute=True, official=True))
        assert (await work(factory, tmp_path / "bars"))["quality"] == "OFFICIAL_DELAYED_MANUAL"

    def test_a_bad_instrument_id_is_refused_before_anything_runs(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        arguments = {
            "file": "a",
            "manifest": "b",
            "instrument": "nope",
            "official": False,
            "execute": False,
            "json": True,
        }
        assert cli._cmd_import_bist_csv(argparse.Namespace(**arguments)) == 2
        assert "not a UUID" in capsys.readouterr().out

    def test_the_human_report_and_exit_code(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, host: Path
    ) -> None:
        good = {
            "data_file": "t.csv",
            "symbol": "THYAO",
            "quality": "MANUAL_IMPORTED",
            "rows": 3,
            "first_date": "2026-03-02",
            "last_date": "2026-03-04",
            "reasons": [],
            "executed": False,
            "bars_written": 0,
            "stored_at": None,
            "accepted": False,
        }
        arguments = {
            "file": "t",
            "manifest": "m",
            "instrument": str(uuid.uuid4()),
            "official": False,
            "execute": False,
            "json": False,
        }
        monkeypatch.setattr(cli, "_with_factory", lambda work: good)
        assert cli._cmd_import_bist_csv(argparse.Namespace(**arguments)) == 0
        out = capsys.readouterr().out.splitlines()
        assert (
            out[0] == "file            t.csv"
            and out[2] == "rows            3 (2026-03-02 .. 2026-03-04)"
        )
        assert out[-1].startswith("dry run: every check passed")
        done = {**good, "executed": True, "accepted": True, "bars_written": 3, "stored_at": "A"}
        monkeypatch.setattr(cli, "_with_factory", lambda work: done)
        cli._cmd_import_bist_csv(argparse.Namespace(**{**arguments, "execute": True}))
        assert capsys.readouterr().out.splitlines()[-2:] == [
            "bars stored     3",
            "kept at         A",
        ]
        refused = {**good, "executed": True, "reasons": ["line 2: x"]}
        monkeypatch.setattr(cli, "_with_factory", lambda work: refused)
        assert cli._cmd_import_bist_csv(argparse.Namespace(**{**arguments, "execute": True})) == 1
        assert "refused         line 2: x" in capsys.readouterr().out

    def test_the_command_is_registered(self) -> None:
        parser = argparse.ArgumentParser()
        cli.register(parser.add_subparsers(dest="command"))
        args = parser.parse_args(
            [
                "market-data",
                "import-bist-csv",
                "--file",
                "a",
                "--manifest",
                "b",
                "--instrument",
                "c",
            ]
        )
        assert (args.func, args.official, args.execute) == (cli._cmd_import_bist_csv, False, False)


def test_the_fixture_csv_is_what_the_other_file_imports() -> None:
    assert base.CSV is CSV and "2026-03-02" in CSV and NOW.year == 2026
