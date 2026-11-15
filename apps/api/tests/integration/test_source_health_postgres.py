"""M3.15 persisted source health + last-known-good (test 125)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from tests.integration.test_instrument_refresh_postgres import CONFIG, _fetcher, _listed
from trading_platform.instruments.master_service import refresh_sources
from trading_platform.instruments.models import Instrument, InstrumentSearchDocument
from trading_platform.instruments.source_health import list_source_health
from trading_platform.instruments.sources.base import SnapshotStore

T0 = datetime(2026, 9, 21, 8, 0, tzinfo=UTC)
SRC = "nasdaq_listed"


def _ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=_listed(), headers={"ETag": '"L1"'})


def _down(request: httpx.Request) -> httpx.Response:
    return httpx.Response(503)


def _html(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=b"<html><body>Access denied</body></html>")


def _at(value: str) -> datetime:
    return datetime.fromisoformat(value)


async def _health(factory: Factory, now: datetime) -> dict[str, dict]:  # type: ignore[type-arg]
    async with factory() as session:
        return {h["source_id"]: h for h in await list_source_health(session, CONFIG, now=now)}


async def _counts(factory: Factory) -> tuple[int, int]:
    async with factory() as session:
        return (
            (await session.execute(select(func.count()).select_from(Instrument))).scalar_one(),
            (
                await session.execute(select(func.count()).select_from(InstrumentSearchDocument))
            ).scalar_one(),
        )


async def test_a_source_never_refreshed_is_never_synced(factory: Factory) -> None:
    health = await _health(factory, T0)
    assert health[SRC]["health"] == "NEVER_SYNCED"
    assert "kap_bist_companies" in health and health["kap_bist_companies"]["mode"] == "manual"


async def test_success_is_healthy_with_snapshot_facts_then_goes_stale(
    factory: Factory, tmp_path: Path
) -> None:
    fetcher, _ = _fetcher(_ok)
    await refresh_sources(factory, SnapshotStore(tmp_path), fetcher, CONFIG, [SRC], now=T0)
    entry = (await _health(factory, T0 + timedelta(hours=1)))[SRC]
    assert entry["health"] == "HEALTHY" and entry["record_count"] == 30
    assert len(entry["content_sha256"]) == 64 and entry["parser_version"]
    assert (await _health(factory, T0 + timedelta(days=30)))[SRC]["health"] == "STALE"


async def test_failed_refresh_keeps_the_master_and_records_failed_then_recovers(
    factory: Factory, tmp_path: Path
) -> None:
    store = SnapshotStore(tmp_path)
    good, _ = _fetcher(_ok)
    await refresh_sources(factory, store, good, CONFIG, [SRC], now=T0)
    before = await _counts(factory)

    bad, _ = _fetcher(_down)
    day1 = T0 + timedelta(days=1)
    outcome = await refresh_sources(factory, store, bad, CONFIG, [SRC], now=day1)
    assert outcome[0].status == "FAILED"
    entry = (await _health(factory, day1))[SRC]
    assert entry["health"] == "FAILED" and entry["consecutive_failures"] == 1
    assert entry["last_error"] and _at(entry["last_success_at"]) == T0
    assert await _counts(factory) == before  # last-known-good: search keeps working

    await refresh_sources(factory, store, bad, CONFIG, [SRC], now=day1 + timedelta(hours=1))
    assert (await _health(factory, day1))[SRC]["consecutive_failures"] == 2

    day2 = T0 + timedelta(days=2)
    await refresh_sources(factory, store, good, CONFIG, [SRC], now=day2)
    entry = (await _health(factory, day2))[SRC]
    assert entry["health"] == "HEALTHY" and entry["consecutive_failures"] == 0
    assert entry["last_error"] is None


async def test_a_blocked_body_is_blocked_not_failed_and_changes_nothing(
    factory: Factory, tmp_path: Path
) -> None:
    store = SnapshotStore(tmp_path)
    good, _ = _fetcher(_ok)
    await refresh_sources(factory, store, good, CONFIG, [SRC], now=T0)
    before = await _counts(factory)
    html, _ = _fetcher(_html)
    day1 = T0 + timedelta(days=1)
    await refresh_sources(factory, store, html, CONFIG, [SRC], now=day1)
    entry = (await _health(factory, day1))[SRC]
    assert entry["health"] == "BLOCKED" and entry["last_error"]
    assert entry["record_count"] == 30  # still describes the last good snapshot
    assert await _counts(factory) == before


async def test_not_modified_counts_as_a_successful_check(factory: Factory, tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)

    def conditional(request: httpx.Request) -> httpx.Response:
        if request.headers.get("if-none-match") == '"L1"':
            return httpx.Response(304)
        return _ok(request)

    fetcher, _ = _fetcher(conditional)
    await refresh_sources(factory, store, fetcher, CONFIG, [SRC], now=T0)
    day1 = T0 + timedelta(days=1)
    await refresh_sources(factory, store, fetcher, CONFIG, [SRC], now=day1)
    entry = (await _health(factory, day1))[SRC]
    assert entry["health"] == "HEALTHY" and _at(entry["last_success_at"]) == day1
    assert entry["record_count"] == 30


async def test_a_missing_sec_identity_is_recorded_as_failed_without_contacting_sec(
    factory: Factory, tmp_path: Path
) -> None:
    fetcher, seen = _fetcher(_ok)
    sec = "sec_company_tickers_exchange"
    await refresh_sources(factory, SnapshotStore(tmp_path), fetcher, CONFIG, [sec], now=T0)
    assert seen == []
    entry = (await _health(factory, T0))[sec]
    assert entry["health"] == "FAILED" and "USER_AGENT" in entry["last_error"]
