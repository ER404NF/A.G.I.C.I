"""Raw provider artifacts end to end on real PostgreSQL and real files (CLOSEOUT 04-08; M4.54,
M4.62, M4.126; ADR-0086). The provider is a scripted local object; no network."""

from __future__ import annotations

import argparse
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from tests.unit.marketdata.test_canonical_models import MIN, T0, make_bar
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import Instrument
from trading_platform.marketdata import cli, gap_repair
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.backfill import BackfillRequest, run_backfill
from trading_platform.marketdata.db_models import MarketDataRawArtifact
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.providers.contracts import (
    BarFetchRequest,
    BarFetchResult,
    RawResponse,
)
from trading_platform.marketdata.raw_artifacts import (
    RawArtifactStore,
    RawKind,
    execute_prune,
    make_raw_sink,
    plan_prune,
    prune_candidates,
)

BTC = uuid.UUID(int=2)
NOW = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)
PROVIDER, FEED = "coinbase_exchange", "public_rest"


async def no_sleep(_: float) -> None:
    return None


class Fake:
    """Answers every fetch with bars for each minute and one raw answer; remembers requests."""

    provider_id = PROVIDER

    def __init__(self, *, empty: bool = False, body: bytes | None = None) -> None:
        self.empty, self.fixed_body = empty, body
        self.requests: list[BarFetchRequest] = []

    async def fetch_bars(self, request: BarFetchRequest) -> BarFetchResult:
        self.requests.append(request)
        bars = (
            []
            if self.empty
            else [
                make_bar(s, instrument_id=BTC, provider_id=PROVIDER, feed_id=FEED)
                for s in range(request.start_ns, request.end_ns, MIN)
            ]
        )
        body = self.fixed_body or f"[{request.start_ns},{request.end_ns}]".encode()
        raw = RawResponse(
            request={
                "method": "GET",
                "path": "/products/BTC-USD/candles",
                "start": str(request.start_ns),
            },
            status=200,
            body=body,
        )
        return BarFetchResult(bars=bars, raw=[raw])


async def seed(factory: Factory) -> None:
    async with factory() as session:
        session.add(
            Instrument(
                instrument_id=BTC,
                instrument_type=InstrumentType.CRYPTO_SPOT_PAIR.value,
                display_symbol="BTC-USD",
                display_name="BTC-USD",
                lifecycle_status=LifecycleStatus.ACTIVE.value,
                classification_source="t",
                classification_confidence=Decimal("1"),
            )
        )
        await session.commit()


def request(start_minute: int = 0, end_minute: int = 10) -> BackfillRequest:
    return BackfillRequest(BTC, PROVIDER, FEED, 60, T0 + start_minute * MIN, T0 + end_minute * MIN)


async def backfill(
    factory: Factory, tmp_path: Path, provider: Any, req: BackfillRequest, **kw: Any
):  # type: ignore[no-untyped-def]
    return await run_backfill(
        factory=factory,
        store=HistoricalBarStore(tmp_path / "bars"),
        provider=provider,
        request=req,
        provider_symbol="BTC-USD",
        now=NOW,
        sleep=no_sleep,
        **kw,
    )


async def manifest(factory: Factory, *, live_only: bool = False) -> list[MarketDataRawArtifact]:
    async with factory() as session:
        statement = select(MarketDataRawArtifact).order_by(MarketDataRawArtifact.relative_path)
        if live_only:
            statement = statement.where(MarketDataRawArtifact.pruned_at.is_(None))
        return list((await session.execute(statement)).scalars().all())


class TestStoringWhatABackfillFetched:
    async def test_each_answer_is_kept_with_a_manifest_row_that_says_what_was_asked(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        raw_root = tmp_path / "raw"
        sink = make_raw_sink(factory, raw_root, now=NOW)
        result = await backfill(factory, tmp_path, Fake(), request(), raw_sink=sink)
        assert result.chunks_fetched == 1 and result.notes == []
        (artifact,) = await manifest(factory)
        assert artifact.kind == "REST_BARS" and (artifact.provider_id, artifact.feed_id) == (
            PROVIDER,
            FEED,
        )
        assert (artifact.instrument_id, artifact.timeframe_seconds) == (BTC, 60)
        assert (artifact.window_start_ns, artifact.window_end_ns) == (T0, T0 + 10 * MIN)
        assert (
            artifact.http_status == 200
            and artifact.created_at == NOW
            and artifact.pruned_at is None
        )
        assert artifact.request["path"] == "/products/BTC-USD/candles"
        store = RawArtifactStore(raw_root)
        assert store.read(artifact.relative_path) == f"[{T0},{T0 + 10 * MIN}]".encode()
        assert store.matches(artifact.relative_path, artifact.content_sha256)
        assert (artifact.raw_bytes, artifact.stored_bytes) == (
            len(f"[{T0},{T0 + 10 * MIN}]"),
            (raw_root / artifact.relative_path).stat().st_size,
        )

    async def test_a_range_that_needs_several_requests_keeps_one_artifact_per_request(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        sink = make_raw_sink(factory, tmp_path / "raw", now=NOW)
        # the default window per request is wider than this; two disjoint ranges give two requests
        await backfill(factory, tmp_path, Fake(), request(0, 5), raw_sink=sink)
        await backfill(factory, tmp_path, Fake(), request(20, 25), raw_sink=sink)
        windows = sorted((a.window_start_ns, a.window_end_ns) for a in await manifest(factory))
        assert windows == [(T0, T0 + 5 * MIN), (T0 + 20 * MIN, T0 + 25 * MIN)]

    async def test_a_rerun_of_a_covered_range_fetches_and_keeps_nothing_more(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        sink = make_raw_sink(factory, tmp_path / "raw", now=NOW)
        await backfill(factory, tmp_path, Fake(), request(), raw_sink=sink)
        provider = Fake()
        await backfill(factory, tmp_path, provider, request(), raw_sink=sink)
        assert provider.requests == [] and len(await manifest(factory)) == 1

    async def test_the_same_answer_twice_is_one_file_and_one_row(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        sink = make_raw_sink(factory, tmp_path / "raw", now=NOW)
        same = Fake(body=b"[]")
        await backfill(factory, tmp_path, same, request(0, 5), raw_sink=sink)
        await backfill(factory, tmp_path, same, request(20, 25), raw_sink=sink)
        assert len(await manifest(factory)) == 1
        assert len([f for f in (tmp_path / "raw").rglob("*.json.gz")]) == 1

    async def test_an_answer_with_no_bars_is_kept_too(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        sink = make_raw_sink(factory, tmp_path / "raw", now=NOW)
        await backfill(factory, tmp_path, Fake(empty=True), request(), raw_sink=sink)
        assert len(await manifest(factory)) == 1

    async def test_without_a_sink_nothing_is_kept(self, factory: Factory, tmp_path: Path) -> None:
        await seed(factory)
        await backfill(factory, tmp_path, Fake(), request())
        assert await manifest(factory) == [] and not (tmp_path / "raw").exists()

    async def test_a_sink_that_fails_is_said_and_the_bars_are_stored_anyway(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)

        async def broken(answers: Any, req: Any, window: Any) -> None:
            raise OSError("raw disk is full")

        result = await backfill(factory, tmp_path, Fake(), request(), raw_sink=broken)
        assert result.bars_written == 10
        assert result.notes == ["raw provider answer not stored: OSError"]

    async def test_a_result_without_raw_answers_never_calls_the_sink(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        calls: list[Any] = []

        async def sink(answers: Any, req: Any, window: Any) -> None:
            calls.append(answers)

        class NoRaw(Fake):
            async def fetch_bars(self, req: BarFetchRequest) -> BarFetchResult:
                result = await super().fetch_bars(req)
                return BarFetchResult(bars=result.bars)

        await backfill(factory, tmp_path, NoRaw(), request(), raw_sink=sink)
        assert calls == []

    async def test_registering_the_same_path_twice_adds_no_row(self, factory: Factory) -> None:
        await seed(factory)
        store = RawArtifactStore(Path("."))  # only used for its write() result shape below
        del store

        class Written:
            relative_path = "rest_bars/x.json.gz"
            content_sha256 = "a" * 64
            raw_bytes = 5
            stored_bytes = 25

        values: dict[str, Any] = dict(
            kind="REST_BARS",
            provider_id=PROVIDER,
            feed_id=FEED,
            instrument_id=BTC,
            timeframe_seconds=60,
            window_start_ns=T0,
            window_end_ns=T0 + MIN,
            written=Written(),
            request={},
            http_status=200,
            created_at=NOW,
        )
        async with factory() as session:
            first = await repo.register_raw_artifact(session, **values)
            second = await repo.register_raw_artifact(session, **values)
            await session.commit()
            count = (
                await session.execute(select(func.count()).select_from(MarketDataRawArtifact))
            ).scalar_one()
        assert (first, second, count) == (True, False, 1)


class TestBoundedRetention:
    async def fill(self, factory: Factory, tmp_path: Path) -> RawArtifactStore:
        await seed(factory)
        sink = make_raw_sink(factory, tmp_path / "raw", now=NOW)
        for index in range(3):  # three artifacts, each created a day apart
            when = NOW - timedelta(days=3 - index)
            sink = make_raw_sink(factory, tmp_path / "raw", now=when)
            await backfill(
                factory, tmp_path, Fake(), request(index * 20, index * 20 + 5), raw_sink=sink
            )
        return RawArtifactStore(tmp_path / "raw")

    async def candidates(self, factory: Factory):  # type: ignore[no-untyped-def]
        async with factory() as session:
            return await prune_candidates(session)

    async def test_stored_artifacts_are_verified_by_the_canonical_coverage(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await self.fill(factory, tmp_path)
        found = await self.candidates(factory)
        assert len(found) == 3 and all(c.verified for c in found)
        assert [c.created_at for c in found] == sorted(c.created_at for c in found)  # oldest first

    async def test_an_artifact_with_no_canonical_bars_behind_it_is_not_verified(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await self.fill(factory, tmp_path)

        class Written:
            relative_path = "rest_bars/orphan.json.gz"
            content_sha256 = "b" * 64
            raw_bytes = 1
            stored_bytes = 1

        async with factory() as session:
            await repo.register_raw_artifact(
                session,
                kind="REST_BARS",
                provider_id=PROVIDER,
                feed_id=FEED,
                instrument_id=BTC,
                timeframe_seconds=60,
                window_start_ns=T0 + 500 * MIN,
                window_end_ns=T0 + 505 * MIN,
                written=Written(),
                request={},
                http_status=200,
                created_at=NOW - timedelta(days=9),
            )
            await repo.register_raw_artifact(
                session,
                kind="REST_BARS",
                provider_id=PROVIDER,
                feed_id=FEED,
                instrument_id=None,
                timeframe_seconds=None,
                window_start_ns=None,
                window_end_ns=None,
                written=type(
                    "W",
                    (),
                    {
                        "relative_path": "rest_bars/nowindow.json.gz",
                        "content_sha256": "c" * 64,
                        "raw_bytes": 1,
                        "stored_bytes": 1,
                    },
                ),
                request={},
                http_status=200,
                created_at=NOW - timedelta(days=8),
            )
            await session.commit()
        verdicts = {c.relative_path: c.verified for c in await self.candidates(factory)}
        assert verdicts["rest_bars/orphan.json.gz"] is False  # no bars cover its window
        assert verdicts["rest_bars/nowindow.json.gz"] is False  # nothing says what it covered
        assert sum(verdicts.values()) == 3

    async def test_a_window_only_partly_covered_is_not_verified(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await self.fill(factory, tmp_path)  # coverage: 0-5, 20-25, 40-45 minutes

        class Written:
            relative_path = "rest_bars/partly.json.gz"
            content_sha256 = "d" * 64
            raw_bytes = 1
            stored_bytes = 1

        async with factory() as session:
            await repo.register_raw_artifact(
                session,
                kind="REST_BARS",
                provider_id=PROVIDER,
                feed_id=FEED,
                instrument_id=BTC,
                timeframe_seconds=60,
                window_start_ns=T0 + 3 * MIN,
                window_end_ns=T0 + 8 * MIN,
                written=Written(),
                request={},
                http_status=200,
                created_at=NOW,
            )
            await session.commit()
        verdicts = {c.relative_path: c.verified for c in await self.candidates(factory)}
        assert verdicts["rest_bars/partly.json.gz"] is False

    async def test_pruning_deletes_the_oldest_verified_files_and_keeps_the_rows(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        store = await self.fill(factory, tmp_path)
        found = await self.candidates(factory)
        total = store.size_bytes()
        cap = total - found[0].stored_bytes  # one artifact over
        plan = plan_prune(found, total_bytes=total, cap_bytes=cap)
        assert [c.relative_path for c in plan.selected] == [found[0].relative_path]

        done = await execute_prune(factory, store, plan, now=NOW)
        assert (done.deleted, done.freed_bytes, done.skipped_mismatch) == (
            1,
            found[0].stored_bytes,
            [],
        )
        assert not (tmp_path / "raw" / found[0].relative_path).exists()
        rows = {a.relative_path: a for a in await manifest(factory)}
        assert rows[found[0].relative_path].pruned_at == NOW  # the record stays
        assert len(await manifest(factory, live_only=True)) == 2
        assert store.size_bytes() == total - found[0].stored_bytes

    async def test_a_file_that_no_longer_matches_its_manifest_is_neither_deleted_nor_marked(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        store = await self.fill(factory, tmp_path)
        found = await self.candidates(factory)
        (tmp_path / "raw" / found[0].relative_path).write_bytes(b"tampered")
        plan = plan_prune(found, total_bytes=10**9, cap_bytes=10**9 - found[0].stored_bytes)
        done = await execute_prune(factory, store, plan, now=NOW)
        assert done.deleted == 0 and done.skipped_mismatch == [found[0].relative_path]
        assert (tmp_path / "raw" / found[0].relative_path).exists()
        assert len(await manifest(factory, live_only=True)) == 3

    async def test_a_file_already_gone_is_skipped_not_marked_as_pruned_by_this_run(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        store = await self.fill(factory, tmp_path)
        found = await self.candidates(factory)
        (tmp_path / "raw" / found[0].relative_path).unlink()
        plan = plan_prune(found, total_bytes=10**9, cap_bytes=10**9 - found[0].stored_bytes)
        done = await execute_prune(factory, store, plan, now=NOW)
        assert done.deleted == 0 and len(done.skipped_mismatch) == 1

    async def test_within_the_cap_nothing_is_planned_at_all(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        store = await self.fill(factory, tmp_path)
        plan = plan_prune(
            await self.candidates(factory), total_bytes=store.size_bytes(), cap_bytes=10**9
        )
        assert plan.selected == []


# -- the commands and the handlers ---------------------------------------------------------------
class _Captured(Exception):
    def __init__(self, work: Any) -> None:
        self.work = work


def capture(monkeypatch: pytest.MonkeyPatch, command: Any, **arguments: Any) -> Any:
    def stop(work: Any) -> Any:
        raise _Captured(work)

    monkeypatch.setattr(cli, "_with_factory", stop)
    try:
        command(argparse.Namespace(json=True, **arguments))
    except _Captured as captured:
        return captured.work
    raise AssertionError("the command did not use _with_factory")


class TestTheCommand:
    async def setup_tree(
        self, factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cap: int
    ) -> RawArtifactStore:
        monkeypatch.setattr(cli, "_raw_root", lambda: tmp_path / "raw")
        monkeypatch.setattr(cli, "_raw_cap_bytes", lambda: cap)
        await seed(factory)
        for index in range(3):
            sink = make_raw_sink(factory, tmp_path / "raw", now=NOW - timedelta(days=3 - index))
            await backfill(
                factory, tmp_path, Fake(), request(index * 20, index * 20 + 5), raw_sink=sink
            )
        return RawArtifactStore(tmp_path / "raw")

    async def test_the_plain_report_counts_and_changes_nothing(
        self, factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = await self.setup_tree(factory, tmp_path, monkeypatch, cap=10**9)
        work = capture(monkeypatch, cli._cmd_raw_artifacts, prune=False, execute=False)
        report = await work(factory, tmp_path)
        assert report["live_artifacts"] == 3 and report["unverified_artifacts"] == 0
        assert report["tree_bytes"] == store.size_bytes() and report["over_cap_bytes"] == 0
        assert report["mutated"] is False and "would_delete" not in report

    async def test_prune_without_execute_plans_and_deletes_nothing(
        self, factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = await self.setup_tree(factory, tmp_path, monkeypatch, cap=1)
        before = store.size_bytes()
        work = capture(monkeypatch, cli._cmd_raw_artifacts, prune=True, execute=False)
        report = await work(factory, tmp_path)
        assert report["would_delete"] == 3 and report["would_free_bytes"] == before
        assert report["kept_unverified"] == 0 and report["mutated"] is False
        assert store.size_bytes() == before and len(await manifest(factory, live_only=True)) == 3

    async def test_prune_with_execute_deletes_only_what_brings_the_tree_to_the_cap(
        self, factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = await self.setup_tree(factory, tmp_path, monkeypatch, cap=10**9)
        total = store.size_bytes()
        oldest = min(await manifest(factory), key=lambda a: a.created_at)
        monkeypatch.setattr(cli, "_raw_cap_bytes", lambda: total - oldest.stored_bytes)
        work = capture(monkeypatch, cli._cmd_raw_artifacts, prune=True, execute=True)
        report = await work(factory, tmp_path)
        assert report["deleted"] == 1 and report["mutated"] is True
        assert store.size_bytes() == total - oldest.stored_bytes
        assert not (tmp_path / "raw" / oldest.relative_path).exists()
        assert len(await manifest(factory, live_only=True)) == 2

    def test_execute_alone_is_refused(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert cli._cmd_raw_artifacts(argparse.Namespace(json=True, prune=False, execute=True)) == 2
        assert "needs --prune" in capsys.readouterr().out

    def test_the_human_report_names_the_plan_and_the_result(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(cli, "_raw_root", lambda: tmp_path)
        monkeypatch.setattr(cli, "_raw_cap_bytes", lambda: 100)
        report = {
            "root": "R",
            "live_artifacts": 4,
            "unverified_artifacts": 1,
            "tree_bytes": 250,
            "cap_bytes": 100,
            "over_cap_bytes": 150,
            "mutated": True,
            "would_delete": 2,
            "would_free_bytes": 160,
            "kept_unverified": 1,
            "remaining_bytes": 90,
            "deleted": 2,
            "freed_bytes": 160,
            "skipped_mismatch": ["a.json.gz"],
        }
        monkeypatch.setattr(cli, "_with_factory", lambda work: report)
        assert cli._cmd_raw_artifacts(argparse.Namespace(json=False, prune=True, execute=True)) == 0
        assert capsys.readouterr().out.splitlines() == [
            "root            R",
            "artifacts       4 (1 unverified)",
            "tree            250 bytes of a 100 byte cap",
            "would delete    2 (160 bytes)",
            "kept unverified 1",
            "deleted         2 (160 bytes)",
            "mismatch        a.json.gz",
        ]
        dry = {**report}
        monkeypatch.setattr(cli, "_with_factory", lambda work: dry)
        cli._cmd_raw_artifacts(argparse.Namespace(json=False, prune=True, execute=False))
        assert (
            capsys.readouterr().out.splitlines()[-1]
            == "dry run: nothing was deleted (add --execute)"
        )
        cli._cmd_raw_artifacts(argparse.Namespace(json=False, prune=False, execute=False))
        assert len(capsys.readouterr().out.splitlines()) == 3

    def test_the_command_is_registered(self) -> None:
        parser = argparse.ArgumentParser()
        cli.register(parser.add_subparsers(dest="command"))
        args = parser.parse_args(["market-data", "raw-artifacts", "--prune"])
        assert (args.func, args.prune, args.execute) == (cli._cmd_raw_artifacts, True, False)
        assert parser.parse_args(["market-data", "raw-artifacts"]).prune is False


class TestTheDoctorLine:
    async def test_it_is_ok_well_inside_the_cap(
        self, factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(cli, "_raw_root", lambda: tmp_path / "raw")
        monkeypatch.setattr(cli, "_raw_cap_bytes", lambda: 1024**3)
        line = await cli._raw_artifact_check(factory)
        assert line == "ok: 0.00 GiB of 1 GiB cap (0.0%)"

    async def test_it_warns_at_85_percent_and_says_what_to_run(
        self, factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = RawArtifactStore(tmp_path / "raw")
        written = store.write(
            kind=RawKind.REST_BARS, provider_id="p", feed_id="f", day=NOW, body=b"x" * 2000
        )
        monkeypatch.setattr(cli, "_raw_root", lambda: tmp_path / "raw")
        monkeypatch.setattr(cli, "_raw_cap_bytes", lambda: written.stored_bytes)
        line = await cli._raw_artifact_check(factory)
        assert line.startswith("WARNING: ") and "raw-artifacts --prune" in line

    async def test_a_failure_is_a_failed_check_not_an_exception(
        self, factory: Factory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom() -> Path:
            raise RuntimeError("no settings")

        monkeypatch.setattr(cli, "_raw_root", boom)
        assert await cli._raw_artifact_check(factory) == "FAILED: RuntimeError"


class _Engine:
    disposed = 0

    async def dispose(self) -> None:
        type(self).disposed += 1


class TestTheHandlersKeepRawAnswers:
    async def test_the_backfill_job_writes_under_the_settings_data_root(
        self,
        factory: Factory,
        settings_factory,  # type: ignore[no-untyped-def]
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        no_alpaca_keys: None,
    ) -> None:
        from trading_platform.jobs.handlers import JobContext
        from trading_platform.marketdata import backfill_job

        monkeypatch.setattr(
            backfill_job, "get_settings", lambda: settings_factory(data_root=tmp_path)
        )
        monkeypatch.setattr(backfill_job, "create_database_engine", lambda s: _Engine())
        monkeypatch.setattr(backfill_job, "create_session_factory", lambda e: factory)
        monkeypatch.setattr(backfill_job.registry, "build_adapter", lambda *a, **k: Fake())
        await seed(factory)
        context = JobContext(
            job_id="j",
            job_type="market_data.backfill",
            payload=request().payload(),
            worker_id="w",
            attempt=1,
        )
        result = await backfill_job.handle(context)
        assert result["chunks_fetched"] == 1
        assert len(list((tmp_path / "raw" / "market_data").rglob("*.json.gz"))) == 1
        assert len(await manifest(factory)) == 1

    @pytest.mark.usefixtures("coinbase_on")
    async def test_the_gap_repair_job_keeps_what_it_fetched_too(
        self,
        factory: Factory,
        settings_factory,  # type: ignore[no-untyped-def]
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        no_alpaca_keys: None,
    ) -> None:
        from tests.integration.test_gap_repair_postgres import add_gap
        from trading_platform.jobs.handlers import JobContext
        from trading_platform.marketdata import gap_repair_job

        monkeypatch.setattr(
            gap_repair_job, "get_settings", lambda: settings_factory(data_root=tmp_path)
        )
        monkeypatch.setattr(gap_repair_job, "create_database_engine", lambda s: _Engine())
        monkeypatch.setattr(gap_repair_job, "create_session_factory", lambda e: factory)
        monkeypatch.setattr(gap_repair.registry, "build_adapter", lambda *a, **k: Fake())
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        context = JobContext(
            job_id="j",
            job_type="market_data.gap_repair",
            payload=gap_repair_job.make_payload(gap_id, demand=False),
            worker_id="w",
            attempt=1,
        )
        result = await gap_repair_job.handle(context)
        assert result["status"] == "RESOLVED"
        assert len(await manifest(factory)) == 1


def test_the_raw_cap_is_a_setting_with_a_documented_default(settings_factory) -> None:  # type: ignore[no-untyped-def]
    assert settings_factory().market_data_raw_max_local_gb == 10
    with pytest.raises(ValueError, match="market_data_raw_max_local_gb"):
        settings_factory(market_data_raw_max_local_gb=0)
