"""``market-data coverage / gaps / backfill --dry-run / doctor`` report logic against real
PostgreSQL. The commands run their ``work`` coroutine through ``_with_factory`` (which owns its
own event loop), so the tests capture that coroutine and run it on the test's factory."""

from __future__ import annotations

import argparse
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.integration.conftest import Factory
from tests.unit.marketdata.test_canonical_models import INSTRUMENT, MIN, T0, make_bar
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import Instrument, Venue
from trading_platform.marketdata import cli
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.enums import GapReason
from trading_platform.marketdata.gaps import DetectedGap
from trading_platform.marketdata.ingest import IngestRequest, ingest_bars
from trading_platform.marketdata.parquet_store import HistoricalBarStore

NOW = datetime(2026, 9, 21, 12, 0, tzinfo=UTC)


class _Captured(Exception):
    def __init__(self, work: Any) -> None:
        self.work = work


def _capture(monkeypatch: pytest.MonkeyPatch, command: Any, **arguments: Any) -> Any:
    def stop(work: Any) -> Any:
        raise _Captured(work)

    monkeypatch.setattr(cli, "_with_factory", stop)
    try:
        command(argparse.Namespace(json=True, **arguments))
    except _Captured as captured:
        return captured.work
    raise AssertionError("the command did not use _with_factory")


async def _seed(factory: Factory) -> None:
    async with factory() as session:
        venue = Venue(
            mic="XNAS",
            name="NASDAQ",
            country_code="US",
            lifecycle_status="ACTIVE",
            source_id="t",
            source_observed_at=NOW,
        )
        session.add(venue)
        await session.flush()
        session.add(
            Instrument(
                instrument_id=INSTRUMENT,
                instrument_type=InstrumentType.EQUITY_COMMON.value,
                display_symbol="AAPL",
                display_name="Apple",
                primary_venue_id=venue.venue_id,
                lifecycle_status=LifecycleStatus.ACTIVE.value,
                classification_source="t",
                classification_confidence=Decimal("1"),
            )
        )
        await session.commit()


async def test_coverage_reports_stored_intervals_and_open_gaps_as_strings(
    factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _seed(factory)
    await ingest_bars(
        factory,
        HistoricalBarStore(tmp_path),
        [make_bar(T0 + i * MIN) for i in range(5)],
        now=NOW,
        request=IngestRequest(window_start_ns=T0, window_end_ns=T0 + 5 * MIN),
    )
    work = _capture(monkeypatch, cli._cmd_coverage, instrument=str(INSTRUMENT))
    report = await work(factory, tmp_path)
    (series,) = report["series"]
    assert (series["start_ns"], series["end_ns"]) == (str(T0), str(T0 + 5 * MIN))
    assert report["open_gaps"] == []

    unknown = _capture(monkeypatch, cli._cmd_coverage, instrument=str(uuid.uuid4()))
    assert await unknown(factory, tmp_path) == {"error": "instrument not found"}


async def test_gaps_lists_and_filters_by_status(
    factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _seed(factory)
    async with factory() as session:
        await repo.record_gaps(
            session,
            [DetectedGap(T0, T0 + 3 * MIN, 3, GapReason.WS_DISCONNECT)],
            instrument_id=INSTRUMENT,
            provider_id="alpaca",
            feed_id="iex",
            data_kind="bars",
            timeframe_seconds=60,
            detected_at=NOW,
        )
        await session.commit()
    everything = await _capture(monkeypatch, cli._cmd_gaps, instrument=None, status=None, limit=10)(
        factory, tmp_path
    )
    assert [(g["status"], g["reason"]) for g in everything["gaps"]] == [("OPEN", "WS_DISCONNECT")]
    resolved = await _capture(
        monkeypatch, cli._cmd_gaps, instrument=str(INSTRUMENT), status="resolved", limit=10
    )(factory, tmp_path)
    assert resolved["gaps"] == []


async def test_backfill_dry_run_reports_the_plan_and_changes_nothing(
    factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.marketdata.providers import registry

    monkeypatch.setenv("ALPACA_API_KEY_ID", "test-key-id")  # a boolean is reported, not the value
    monkeypatch.setenv("ALPACA_API_SECRET_KEY", "test-secret")
    await _seed(factory)
    await ingest_bars(
        factory,
        HistoricalBarStore(tmp_path),
        [make_bar(T0 + i * MIN) for i in range(5)],
        now=NOW,
        request=IngestRequest(window_start_ns=T0, window_end_ns=T0 + 5 * MIN),
    )
    start = datetime.fromtimestamp(T0 / 1e9, tz=UTC).isoformat()
    end = datetime.fromtimestamp((T0 + 20 * MIN) / 1e9, tz=UTC).isoformat()
    work = _capture(
        monkeypatch,
        cli._cmd_backfill,
        instrument=str(INSTRUMENT),
        timeframe=60,
        start=start,
        end=end,
        dry_run=True,
    )
    report = await work(factory, tmp_path)
    assert report["instrument"]["symbol"] == "AAPL" and report["mutated"] is False
    assert report["source"]["provider_id"] == "alpaca"
    assert report["missing"] == [[str(T0 + 5 * MIN), str(T0 + 20 * MIN)]]
    assert report["existing_coverage"] == [[str(T0), str(T0 + 5 * MIN)]]
    assert report["estimated_provider_requests"] == 1 and report["rough_rows_upper_bound"] == 15
    assert report["provider_limits"]["max_live_symbols"] == 30
    # both keys are set, so the built-in Alpaca adapter CAN be built: nothing to warn about
    assert registry.has_adapter("alpaca") and not registry.ADAPTER_FACTORIES
    assert not any("adapter" in w or "keys" in w for w in report["warnings"])
    assert "test-secret" not in repr(report) and "test-key-id" not in repr(report)


async def test_backfill_dry_run_without_keys_reports_no_source_and_says_why(
    factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_alpaca_keys: None
) -> None:
    await _seed(factory)
    start = datetime.fromtimestamp(T0 / 1e9, tz=UTC).isoformat()
    end = datetime.fromtimestamp((T0 + 20 * MIN) / 1e9, tz=UTC).isoformat()
    work = _capture(
        monkeypatch,
        cli._cmd_backfill,
        instrument=str(INSTRUMENT),
        timeframe=60,
        start=start,
        end=end,
        dry_run=True,
    )
    report = await work(factory, tmp_path)
    # the resolver already refuses a source whose keys are missing, before any adapter is asked
    assert report["mutated"] is False and report["source"] is None
    assert report["warnings"] == ["Alpaca is not configured"]


def test_backfill_without_dry_run_refuses_and_a_bad_range_is_rejected(
    capsys: pytest.CaptureFixture[str],
) -> None:
    base = {
        "json": False,
        "instrument": str(INSTRUMENT),
        "timeframe": 60,
        "start": "2026-01-01",
        "end": "2026-01-02",
    }
    assert cli._cmd_backfill(argparse.Namespace(**base, dry_run=False)) == 2
    assert "only --dry-run" in capsys.readouterr().out
    both = argparse.Namespace(**base, dry_run=True, execute=True)
    assert cli._cmd_backfill(both) == 2
    assert "not both" in capsys.readouterr().out
    reversed_range = {**base, "start": "2026-01-02", "end": "2026-01-01"}
    assert cli._cmd_backfill(argparse.Namespace(**reversed_range, dry_run=True)) == 2
    assert "before" in capsys.readouterr().out


async def test_doctor_checks_run_locally(
    factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "_raw_root", lambda: tmp_path / "raw")  # not the host's data root
    monkeypatch.setattr(cli, "_raw_cap_bytes", lambda: 1024**3)
    checks = await _capture(monkeypatch, cli._cmd_doctor)(factory, tmp_path / "data")
    # an empty session table is information, not a failure: it names what follows from it
    calendar = checks.pop("calendar_us_equity")
    assert calendar.startswith("none stored") and "UNKNOWN" in calendar
    assert checks == {
        "database": "ok",
        "live_gap_repair": "ok: no unrepaired live gaps",
        "raw_artifacts": "ok: 0.00 GiB of 1 GiB cap (0.0%)",
        "data_root_writable": "ok",
        "disk_cap": "ok",
        "parquet_duckdb": "ok",
    }


def test_the_doctor_disk_check_warns_at_85_percent_and_fails_at_the_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.marketdata import disk

    gib = 1024**3
    monkeypatch.setattr(disk, "directory_size_bytes", lambda root: int(0.5 * gib))
    assert cli._disk_cap_check(tmp_path, 1) == "ok"
    monkeypatch.setattr(disk, "directory_size_bytes", lambda root: int(0.9 * gib))
    warning = cli._disk_cap_check(tmp_path, 1)
    assert warning.startswith("WARNING") and "90.0%" in warning
    monkeypatch.setattr(disk, "directory_size_bytes", lambda root: 2 * gib)
    assert cli._disk_cap_check(tmp_path, 1).startswith("FAILED")


class _ScriptedCoinbaseTransport:
    """Stands in for the real socket (M4.124's ``stream-test``): three real-shaped messages,
    then silence until the manager is stopped — same ``never resolves`` trick
    ``tests/fakes/fake_market_ws.py``'s ``Silence`` step uses, so the test needs no real time."""

    async def connect(self) -> None:
        pass

    async def subscribe(self, symbols: frozenset[str]) -> None:
        pass

    async def unsubscribe(self, symbols: frozenset[str]) -> None:
        pass

    async def messages(self) -> Any:
        import asyncio

        yield {
            "type": "match",
            "trade_id": 1,
            "sequence": 100,
            "price": "100.00",
            "size": "1",
            "side": "buy",
            "product_id": "AAPL",
            "time": "2026-01-01T00:00:00Z",
        }
        yield {
            "type": "heartbeat",
            "sequence": 101,
            "last_trade_id": 1,
            "product_id": "AAPL",
            "time": "2026-01-01T00:00:01Z",
        }
        yield {  # trade_id jumps 2-3: a gap (matches are tracked by trade_id, not sequence)
            "type": "match",
            "trade_id": 4,
            "sequence": 105,
            "price": "101.00",
            "size": "2",
            "side": "sell",
            "product_id": "AAPL",
            "time": "2026-01-01T00:00:02Z",
        }
        await asyncio.Event().wait()  # never set: stop() cancels the pump, not a real timeout

    async def close(self) -> None:
        pass


async def test_stream_test_refuses_an_instrument_that_does_not_exist(
    factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = _capture(
        monkeypatch,
        cli._cmd_stream_test,
        provider="coinbase_exchange",
        instrument=str(uuid.uuid4()),
        seconds=0.1,
    )
    assert await work(factory, tmp_path) == {"error": "instrument not found"}


async def test_stream_test_refuses_a_provider_with_no_live_adapter_in_this_build(
    factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _seed(factory)
    work = _capture(
        monkeypatch,
        cli._cmd_stream_test,
        provider="alpaca",
        instrument=str(INSTRUMENT),
        seconds=0.1,
    )
    report = await work(factory, tmp_path)
    assert report == {"error": "no live adapter for 'alpaca' in this build"}


async def test_reference_refresh_with_all_calls_both_sources_and_reports_them(
    factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.marketdata.reference import ReferenceWrite
    from trading_platform.marketdata.reference_fetch import ReferenceFetchReport

    calls: list[str] = []

    async def fake_ecb(
        session: Any, fetcher: Any, registry: Any, *, now: Any, lookback_days: int
    ) -> Any:
        calls.append(f"ecb:{lookback_days}")
        return ReferenceFetchReport(
            source="ecb",
            url="https://data-api.ecb.europa.eu/service/...",
            fetched=True,
            total_rows=3,
            unparsable=0,
            write=ReferenceWrite(new=3, revised=0, unchanged=0),
            warning_count=0,
        )

    async def fake_treasury(
        session: Any, fetcher: Any, registry: Any, *, now: Any, year: int | None
    ) -> Any:
        calls.append(f"treasury:{year}")
        return ReferenceFetchReport(
            source="us_treasury",
            url="https://home.treasury.gov/...",
            fetched=False,
            error="HTTP 503",
        )

    monkeypatch.setattr("trading_platform.marketdata.reference_fetch.refresh_ecb", fake_ecb)
    monkeypatch.setattr(
        "trading_platform.marketdata.reference_fetch.refresh_treasury", fake_treasury
    )
    work = _capture(
        monkeypatch, cli._cmd_reference_refresh, all=True, source=None, days=None, year=2026
    )
    reports = await work(factory, tmp_path)
    assert calls == ["ecb:10", "treasury:2026"]
    assert [r.source for r in reports] == ["ecb", "us_treasury"]
    assert reports[0].write.new == 3 and reports[1].error == "HTTP 503"


async def test_reference_refresh_with_one_source_calls_only_that_one(
    factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.marketdata.reference_fetch import ReferenceFetchReport

    calls: list[str] = []

    async def fake_ecb(
        session: Any, fetcher: Any, registry: Any, *, now: Any, lookback_days: int
    ) -> Any:
        calls.append("ecb")
        return ReferenceFetchReport(source="ecb", url="x", fetched=False)

    async def fail_if_called(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("treasury should not be fetched for --source ecb")

    monkeypatch.setattr("trading_platform.marketdata.reference_fetch.refresh_ecb", fake_ecb)
    monkeypatch.setattr(
        "trading_platform.marketdata.reference_fetch.refresh_treasury", fail_if_called
    )
    work = _capture(
        monkeypatch, cli._cmd_reference_refresh, all=False, source="ecb", days=5, year=None
    )
    reports = await work(factory, tmp_path)
    assert calls == ["ecb"] and len(reports) == 1


@pytest.mark.usefixtures("coinbase_on")
async def test_stream_test_against_coinbase_reports_events_gaps_and_connection_state(
    factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _seed(factory)
    monkeypatch.setattr(
        "trading_platform.marketdata.providers.coinbase_ws_transport.CoinbaseWsTransport",
        _ScriptedCoinbaseTransport,
    )
    work = _capture(
        monkeypatch,
        cli._cmd_stream_test,
        provider="coinbase_exchange",
        instrument=str(INSTRUMENT),
        seconds=0.2,
    )
    report = await work(factory, tmp_path)
    assert report["mapping"] == f"{INSTRUMENT} -> coinbase_exchange:AAPL"
    assert report["provider_feed"] == "coinbase_exchange/ws"
    assert report["connection_state"] == "CONNECTED"
    assert report["events_by_type"] == {"trade": 2, "quote": 0, "bar": 0}
    assert report["heartbeat_count"] == 1
    assert report["last_sequence"] == 105
    assert report["last_trade_id"] == "4"
    assert report["gaps"] == 1
    assert report["parser_errors"] == 0
    assert report["disconnects"] == 0
    assert report["first_event_at_ns"] is not None and report["last_event_at_ns"] is not None
    assert report["first_event_at_ns"] < report["last_event_at_ns"]
    assert report["observed_event_age_seconds"] is not None
