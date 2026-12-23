"""The operator's ``market-data repair-gaps`` command, the doctor line about live gaps, and the
job handler the worker calls (CLOSEOUT 04-04; ADR-0084). Real PostgreSQL and Parquet; the provider
is the scripted local object of ``test_gap_repair_postgres``; no network."""

from __future__ import annotations

import argparse
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from tests.integration.test_gap_repair_postgres import (
    BTC,
    COINBASE,
    REST_FEED,
    FakeProvider,
    RecordingBudget,
    add_gap,
    coinbase,
    no_sleep,
    row,
    seed,
    stored,
)
from tests.unit.marketdata.test_canonical_models import T0
from trading_platform.marketdata import cli, gap_repair
from trading_platform.marketdata.db_models import ProviderRateEvent
from trading_platform.marketdata.enums import GapReason, GapStatus
from trading_platform.marketdata.gap_repair import GAP_REPAIR_JOB_TYPE, MAX_AUTOMATIC_ATTEMPTS
from trading_platform.marketdata.providers import retry
from trading_platform.marketdata.providers.contracts import BarFetchRequest, BarFetchResult
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory

# the repair logic is shown with the adapters of a checkout that has Coinbase switched on
pytestmark = pytest.mark.usefixtures("coinbase_on")


class _Captured(Exception):
    def __init__(self, work: Any) -> None:
        self.work = work


def capture(monkeypatch: pytest.MonkeyPatch, command: Any, **arguments: Any) -> Any:
    """The command's ``work`` coroutine, taken from ``_with_factory`` and run on the test's factory
    (the real helper owns its own event loop and engine)."""

    def stop(work: Any) -> Any:
        raise _Captured(work)

    monkeypatch.setattr(cli, "_with_factory", stop)
    try:
        command(argparse.Namespace(json=True, **arguments))
    except _Captured as captured:
        return captured.work
    raise AssertionError("the command did not use _with_factory")


@pytest.fixture
def host_settings(
    settings_factory: Callable[..., Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from trading_platform.core import config

    monkeypatch.setattr(config, "get_settings", lambda: settings_factory(data_root=tmp_path))


@pytest.fixture
def fast_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    """The adapter call's retry waits (0.5 s, 1 s, 2 s) are skipped: the code under test passes no
    ``sleep`` of its own here, so the default of the retry helper is the seam."""

    defaults = retry.retry_provider_call.__kwdefaults__
    assert defaults is not None and "sleep" in defaults
    monkeypatch.setitem(defaults, "sleep", no_sleep)


async def shared_budget_events(factory: Factory) -> int:
    async with factory() as session:
        return (
            await session.execute(
                select(func.count())
                .select_from(ProviderRateEvent)
                .where(ProviderRateEvent.provider_id == COINBASE)
            )
        ).scalar_one()


class TestTheCommand:
    async def test_without_execute_it_lists_what_is_due_and_contacts_nothing(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        host_settings: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await seed(factory)
        due = await add_gap(factory, BTC)
        monkeypatch.setattr(
            gap_repair.registry,
            "build_adapter",
            lambda *a, **k: pytest.fail("a dry run must not build a provider"),
        )
        work = capture(monkeypatch, cli._cmd_repair_gaps, gap=None, limit=10, execute=False)
        report = await work(factory, tmp_path)
        assert report["executed"] is False and report["mutated"] is False
        assert [g["gap_id"] for g in report["gaps"]] == [str(due)]
        listed = report["gaps"][0]
        assert (listed["due"], listed["exhausted"], listed["repair_attempts"]) == (True, False, 0)
        assert (await row(factory, due)).status == "OPEN"  # untouched

    async def test_it_lists_only_what_the_scanner_would_queue(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        host_settings: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await seed(factory)
        due = await add_gap(
            factory,
            BTC,
            details={"repair_attempts": 3, "provider_attempts": 1},
            last_attempt_at=datetime.now(UTC) - timedelta(days=1),
        )
        await add_gap(  # tried a minute ago: inside the backoff
            factory,
            BTC,
            start_minute=20,
            end_minute=30,
            last_attempt_at=datetime.now(UTC) - timedelta(minutes=1),
        )
        used_up = await add_gap(
            factory,
            BTC,
            start_minute=40,
            end_minute=50,
            details={"provider_attempts": MAX_AUTOMATIC_ATTEMPTS},
            last_attempt_at=datetime.now(UTC) - timedelta(days=1),
        )
        work = capture(monkeypatch, cli._cmd_repair_gaps, gap=None, limit=10, execute=False)
        listed = (await work(factory, tmp_path))["gaps"]
        assert [g["gap_id"] for g in listed] == [str(due)]
        assert (listed[0]["repair_attempts"], listed[0]["provider_attempts"]) == (3, 1)
        # the operator can still name the exhausted one, and the report says so
        named = capture(
            monkeypatch, cli._cmd_repair_gaps, gap=str(used_up), limit=10, execute=False
        )
        assert [
            (g["gap_id"], g["exhausted"], g["due"])
            for g in (await named(factory, tmp_path))["gaps"]
        ] == [(str(used_up), True, False)]

    async def test_a_gap_inside_its_longer_backoff_is_not_listed_though_the_query_finds_it(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        host_settings: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await seed(factory)
        # two attempts so far: the next wait is twenty minutes, and six have passed
        await add_gap(
            factory,
            BTC,
            details={"repair_attempts": 2},
            last_attempt_at=datetime.now(UTC) - timedelta(minutes=6),
        )
        work = capture(monkeypatch, cli._cmd_repair_gaps, gap=None, limit=10, execute=False)
        assert (await work(factory, tmp_path))["gaps"] == []

    async def test_the_operators_repair_has_the_priority_of_a_user_backfill(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        host_settings: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from trading_platform.marketdata import shared_ratelimit
        from trading_platform.marketdata.ratelimit import RequestPriority

        await seed(factory)
        await add_gap(factory, BTC)
        budget, asked = RecordingBudget(), []

        def shared_budget_for(provider_id: str, session_factory: Any) -> RecordingBudget:
            asked.append(provider_id)
            return budget

        monkeypatch.setattr(shared_ratelimit, "shared_budget_for", shared_budget_for)
        monkeypatch.setattr(gap_repair.registry, "build_adapter", lambda *a, **k: coinbase())
        work = capture(monkeypatch, cli._cmd_repair_gaps, gap=None, limit=10, execute=True)
        await work(factory, tmp_path)
        assert asked == [COINBASE]
        assert budget.acquired == [(1, RequestPriority.USER_BACKFILL)]

    async def test_the_limit_bounds_one_run(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        host_settings: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await seed(factory)
        for index in range(3):
            await add_gap(factory, BTC, start_minute=index * 20, end_minute=index * 20 + 10)
        work = capture(monkeypatch, cli._cmd_repair_gaps, gap=None, limit=2, execute=False)
        assert len((await work(factory, tmp_path))["gaps"]) == 2

    async def test_execute_repairs_through_the_adapter_and_draws_from_the_shared_budget(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        host_settings: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        provider, built = coinbase(), []

        def build(provider_id: str, *, session_classifier: Any = None) -> FakeProvider:
            built.append(provider_id)
            return provider

        monkeypatch.setattr(gap_repair.registry, "build_adapter", build)
        work = capture(monkeypatch, cli._cmd_repair_gaps, gap=None, limit=10, execute=True)
        report = await work(factory, tmp_path)
        assert built == [COINBASE] and provider.closed == 1
        assert [(r["gap_id"], r["status"]) for r in report["results"]] == [
            (str(gap_id), "RESOLVED")
        ]
        assert (await row(factory, gap_id)).status == "RESOLVED"
        assert await shared_budget_events(factory) == 1  # counted against the provider's budget

    async def test_a_gap_that_fails_is_reported_and_the_next_one_still_runs(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        host_settings: None,
        fast_retries: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await seed(factory)
        failing = await add_gap(factory, BTC)  # minutes 0..10
        fine = await add_gap(factory, BTC, start_minute=20, end_minute=30)

        class FailsFirstWindow(FakeProvider):
            async def fetch_bars(self, request: BarFetchRequest) -> BarFetchResult:
                if request.start_ns == T0:
                    self.requests.append(request)
                    raise ProviderError(
                        COINBASE, ProviderErrorCategory.TRANSIENT, "connection reset"
                    )
                return await super().fetch_bars(request)

        provider = FailsFirstWindow(COINBASE, REST_FEED, BTC)
        monkeypatch.setattr(gap_repair.registry, "build_adapter", lambda *a, **k: provider)
        work = capture(monkeypatch, cli._cmd_repair_gaps, gap=None, limit=10, execute=True)
        report = await work(factory, tmp_path)
        by_gap = {r["gap_id"]: r for r in report["results"]}
        assert by_gap[str(failing)]["status"] == "ERROR"
        assert "TRANSIENT" in by_gap[str(failing)]["detail"]
        assert by_gap[str(fine)]["status"] == "RESOLVED"
        assert (await row(factory, failing)).status == "OPEN"

    async def test_an_unknown_gap_is_an_error_not_a_crash(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        host_settings: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        work = capture(
            monkeypatch, cli._cmd_repair_gaps, gap=str(uuid.uuid4()), limit=10, execute=True
        )
        assert await work(factory, tmp_path) == {"error": "gap not found"}

    async def test_the_disk_guard_stops_the_operators_repair_too(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        host_settings: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from trading_platform.marketdata import disk

        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        provider = coinbase()
        monkeypatch.setattr(disk, "backfill_pause_reason", lambda root, gb: "local quota reached")
        monkeypatch.setattr(gap_repair.registry, "build_adapter", lambda *a, **k: provider)
        work = capture(monkeypatch, cli._cmd_repair_gaps, gap=None, limit=10, execute=True)
        report = await work(factory, tmp_path)
        assert [(r["status"], r["detail"]) for r in report["results"]] == [
            ("STILL_OPEN", "local quota reached")
        ]
        assert provider.requests == [] and (await row(factory, gap_id)).status == "OPEN"

    def test_the_human_report_names_each_gap_and_what_the_run_did(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def gap(gap_id: str, *, exhausted: bool) -> dict[str, Any]:
            return {
                "gap_id": gap_id,
                "instrument_id": "inst-1",
                "provider_id": "coinbase_exchange",
                "feed_id": "ws",
                "reason": "WS_DISCONNECT",
                "status": "OPEN",
                "start_ns": "100",
                "end_ns": "200",
                "repair_attempts": 3,
                "provider_attempts": 2,
                "due": not exhausted,
                "exhausted": exhausted,
            }

        report = {
            "gaps": [gap("g1", exhausted=False), gap("g2", exhausted=True)],
            "executed": True,
            "results": [
                {"gap_id": "g1", "status": "RESOLVED", "detail": "10 bars from the provider"},
                {"gap_id": "g2", "status": "BLOCKED"},
            ],
        }
        monkeypatch.setattr(cli, "_with_factory", lambda work: report)
        arguments = {"json": False, "gap": None, "limit": 10, "execute": True}
        assert cli._cmd_repair_gaps(argparse.Namespace(**arguments)) == 0
        lines = capsys.readouterr().out.splitlines()
        listed = (
            "OPEN" + " " * 21 + "WS_DISCONNECT  coinbase_exchange/ws inst-1 [100, 200) attempts 3/2"
        )
        assert lines == [
            listed,
            listed + " EXHAUSTED",
            "  -> g1: RESOLVED 10 bars from the provider",
            "  -> g2: BLOCKED",
        ]

    def test_a_report_only_run_says_nothing_was_contacted_and_names_an_empty_list(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        report = {"gaps": [], "executed": False, "mutated": False}
        monkeypatch.setattr(cli, "_with_factory", lambda work: report)
        arguments = {"json": False, "gap": None, "limit": 10, "execute": False}
        assert cli._cmd_repair_gaps(argparse.Namespace(**arguments)) == 0
        assert capsys.readouterr().out.splitlines() == [
            "no live gap is due for repair",
            "dry run: nothing was contacted or changed (add --execute to repair)",
        ]

    def test_an_error_from_the_run_is_printed_and_exits_with_two(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(cli, "_with_factory", lambda work: {"error": "gap not found"})
        arguments = {"json": False, "gap": str(uuid.uuid4()), "limit": 10, "execute": False}
        assert cli._cmd_repair_gaps(argparse.Namespace(**arguments)) == 2
        assert capsys.readouterr().out.strip() == "error: gap not found"

    def test_json_output_is_the_report_itself(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import json

        report = {"gaps": [], "executed": False, "mutated": False}
        monkeypatch.setattr(cli, "_with_factory", lambda work: report)
        arguments = {"json": True, "gap": None, "limit": 10, "execute": False}
        assert cli._cmd_repair_gaps(argparse.Namespace(**arguments)) == 0
        assert json.loads(capsys.readouterr().out) == report

    def test_bad_arguments_are_refused_before_anything_runs(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        bad_id = argparse.Namespace(json=True, gap="not-a-uuid", limit=10, execute=False)
        assert cli._cmd_repair_gaps(bad_id) == 2
        assert "not a UUID" in capsys.readouterr().out
        bad_limit = argparse.Namespace(json=True, gap=None, limit=0, execute=False)
        assert cli._cmd_repair_gaps(bad_limit) == 2
        assert "at least 1" in capsys.readouterr().out

    def test_the_command_is_registered_and_defaults_to_a_report_only_run(self) -> None:
        parser = argparse.ArgumentParser()
        cli.register(parser.add_subparsers(dest="command"))
        args = parser.parse_args(["market-data", "repair-gaps", "--limit", "3", "--execute"])
        assert (args.func, args.limit, args.execute, args.gap) == (
            cli._cmd_repair_gaps,
            3,
            True,
            None,
        )
        default = parser.parse_args(["market-data", "repair-gaps"])
        assert (default.execute, default.limit) == (False, 10)  # the safe default: report only


class TestTheDoctorLine:
    async def test_it_says_when_nothing_is_unrepaired(self, factory: Factory) -> None:
        assert await cli._gap_repair_check(factory) == "ok: no unrepaired live gaps"

    async def test_it_counts_what_is_unrepaired_by_status(self, factory: Factory) -> None:
        await seed(factory)
        await add_gap(factory, BTC)
        await add_gap(factory, BTC, start_minute=20, end_minute=30)
        await add_gap(
            factory, BTC, start_minute=40, end_minute=50, status=GapStatus.WAITING_PROVIDER_WINDOW
        )
        await add_gap(factory, BTC, start_minute=60, end_minute=70, status=GapStatus.RESOLVED)
        await add_gap(
            factory, BTC, start_minute=80, end_minute=90, reason=GapReason.REST_MISSING_BUCKET
        )
        await add_gap(factory, BTC, start_minute=100, end_minute=110, status=GapStatus.REPAIRING)
        line = await cli._gap_repair_check(factory)
        assert line == (
            "ok: 2 OPEN, 1 REPAIRING, 1 WAITING_PROVIDER_WINDOW "
            "(the live runtime queues their repair)"
        )

    async def test_it_asks_for_attention_when_attempts_are_used_up(self, factory: Factory) -> None:
        await seed(factory)
        await add_gap(factory, BTC, details={"provider_attempts": MAX_AUTOMATIC_ATTEMPTS})
        await add_gap(factory, BTC, start_minute=20, end_minute=30)
        line = await cli._gap_repair_check(factory)
        assert line.startswith("ATTENTION: 2 OPEN; 1 used up the automatic attempts")
        assert "repair-gaps --gap <id> --execute" in line

    async def test_a_database_failure_is_a_failed_check_not_an_exception(self) -> None:
        def broken() -> Any:
            raise RuntimeError("down")

        assert await cli._gap_repair_check(broken) == "FAILED: RuntimeError"  # type: ignore[arg-type]


class _Engine:
    disposed = 0

    async def dispose(self) -> None:
        type(self).disposed += 1


class TestTheWorkerEntryPoint:
    """``handle`` is what the job queue calls: it builds its own engine, budget and adapter."""

    @staticmethod
    def wire(monkeypatch, factory, settings_factory, tmp_path):  # type: ignore[no-untyped-def]
        from trading_platform.marketdata import gap_repair_job

        _Engine.disposed = 0
        monkeypatch.setattr(
            gap_repair_job, "get_settings", lambda: settings_factory(data_root=tmp_path)
        )
        monkeypatch.setattr(gap_repair_job, "create_database_engine", lambda settings: _Engine())
        monkeypatch.setattr(gap_repair_job, "create_session_factory", lambda engine: factory)
        return gap_repair_job

    @staticmethod
    def context(payload: dict[str, Any]):  # type: ignore[no-untyped-def]
        from trading_platform.jobs.handlers import JobContext

        return JobContext(
            job_id=str(uuid.uuid4()),
            job_type=GAP_REPAIR_JOB_TYPE,
            payload=payload,
            worker_id="w1",
            attempt=1,
        )

    async def test_the_job_repairs_the_gap_and_closes_everything(
        self,
        factory: Factory,
        settings_factory,  # type: ignore[no-untyped-def]
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        no_alpaca_keys: None,
    ) -> None:
        from trading_platform.marketdata.gap_repair_job import make_payload
        from trading_platform.marketdata.parquet_store import BARS_SUBPATH

        job = self.wire(monkeypatch, factory, settings_factory, tmp_path)
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        provider, built = coinbase(), []

        def build(provider_id: str, *, session_classifier: Any = None) -> FakeProvider:
            built.append(provider_id)
            return provider

        monkeypatch.setattr(gap_repair.registry, "build_adapter", build)
        result = await job.handle(self.context(make_payload(gap_id, demand=True)))

        assert built == [COINBASE] and provider.closed == 1 and _Engine.disposed == 1
        assert (result["gap_id"], result["status"], result["bars_found"]) == (
            str(gap_id),
            "RESOLVED",
            10,
        )
        assert (await row(factory, gap_id)).status == "RESOLVED"
        # the bars are in the data root the settings name
        assert stored(tmp_path.joinpath(*BARS_SUBPATH), COINBASE, REST_FEED, BTC) == 10
        assert await shared_budget_events(factory) == 1  # the shared budget, not a private one

    @pytest.mark.parametrize(
        ("demand", "expected"),
        [(True, "ACTIVE_CHART_REPAIR"), (False, "BACKGROUND_COMPLETENESS")],
    )
    async def test_a_watched_instrument_is_repaired_at_the_top_budget_priority(
        self,
        factory: Factory,
        settings_factory,  # type: ignore[no-untyped-def]
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        no_alpaca_keys: None,
        demand: bool,
        expected: str,
    ) -> None:
        from trading_platform.marketdata.gap_repair_job import make_payload

        job = self.wire(monkeypatch, factory, settings_factory, tmp_path)
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        budget = RecordingBudget()
        monkeypatch.setattr(job, "shared_budget_for", lambda provider_id, f: budget)
        monkeypatch.setattr(gap_repair.registry, "build_adapter", lambda *a, **k: coinbase())
        await job.handle(self.context(make_payload(gap_id, demand=demand)))
        assert [(cost, priority.name) for cost, priority in budget.acquired] == [(1, expected)]

    async def test_the_disk_guard_stops_the_job_before_the_provider_is_asked(
        self,
        factory: Factory,
        settings_factory,  # type: ignore[no-untyped-def]
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        no_alpaca_keys: None,
    ) -> None:
        from trading_platform.marketdata.gap_repair_job import make_payload

        job = self.wire(monkeypatch, factory, settings_factory, tmp_path)
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        provider = coinbase()
        monkeypatch.setattr(job, "backfill_pause_reason", lambda root, gb: "local quota reached")
        monkeypatch.setattr(gap_repair.registry, "build_adapter", lambda *a, **k: provider)
        result = await job.handle(self.context(make_payload(gap_id, demand=False)))
        assert (result["status"], result["detail"]) == ("STILL_OPEN", "local quota reached")
        assert provider.requests == []

    async def test_a_bad_payload_fails_before_an_engine_is_built(
        self,
        factory: Factory,
        settings_factory,  # type: ignore[no-untyped-def]
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        from trading_platform.marketdata.gap_repair_job import GapRepairJobError

        job = self.wire(monkeypatch, factory, settings_factory, tmp_path)
        with pytest.raises(GapRepairJobError):
            await job.handle(self.context({"gap_id": "nope"}))
        assert _Engine.disposed == 0

    async def test_a_blocked_repair_ends_the_job_with_its_result(
        self,
        factory: Factory,
        settings_factory,  # type: ignore[no-untyped-def]
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        no_alpaca_keys: None,
    ) -> None:
        from trading_platform.marketdata.gap_repair_job import make_payload

        job = self.wire(monkeypatch, factory, settings_factory, tmp_path)
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        rejected = ProviderError(COINBASE, ProviderErrorCategory.AUTH, "rejected by the provider")
        monkeypatch.setattr(
            gap_repair.registry, "build_adapter", lambda *a, **k: coinbase(error=rejected)
        )
        result = await job.handle(self.context(make_payload(gap_id, demand=False)))
        assert result["status"] == "BLOCKED" and _Engine.disposed == 1

    async def test_a_retryable_failure_reaches_the_queue_and_the_engine_is_still_disposed(
        self,
        factory: Factory,
        settings_factory,  # type: ignore[no-untyped-def]
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        no_alpaca_keys: None,
        fast_retries: None,
    ) -> None:
        from trading_platform.marketdata.gap_repair_job import make_payload

        job = self.wire(monkeypatch, factory, settings_factory, tmp_path)
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        down = ProviderError(COINBASE, ProviderErrorCategory.TRANSIENT, "connection refused")
        monkeypatch.setattr(
            gap_repair.registry, "build_adapter", lambda *a, **k: coinbase(error=down)
        )
        with pytest.raises(ProviderError):
            await job.handle(self.context(make_payload(gap_id, demand=False)))
        assert _Engine.disposed == 1  # the queue retries; nothing leaks meanwhile
        assert (await row(factory, gap_id)).details["repair"]["outcome"] == "ERROR"
