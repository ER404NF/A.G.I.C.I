"""refresh / source-check over a mock HTTP transport + a real PostgreSQL schema (M3.7, M3.20).
No live network is ever used."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from trading_platform.data_sources.directory_fetch import HttpDirectoryFetcher
from trading_platform.instruments.config import load_instrument_master_config
from trading_platform.instruments.master_service import check_source, refresh_sources
from trading_platform.instruments.models import Instrument, SourceSnapshot
from trading_platform.instruments.sources.base import SnapshotStore

T0 = datetime(2026, 9, 21, 8, 0, tzinfo=UTC)
CONFIG = load_instrument_master_config(
    Path(__file__).resolve().parents[4] / "config" / "instrument_master.yaml"
)
_LISTED = ["Symbol", "Security Name", "Market Category", "Test Issue"]
_LISTED += ["Financial Status", "Round Lot Size", "ETF", "NextShares"]
_OTHER = ["ACT Symbol", "Security Name", "Exchange", "CQS Symbol"]
_OTHER += ["ETF", "Round Lot Size", "Test Issue", "NASDAQ Symbol"]


def _listed(n: int = 30) -> bytes:
    rows = "".join(f"A{i:03d}|Company A{i} - Common Stock|Q|N|N|100|N|N\n" for i in range(n))
    return ("|".join(_LISTED) + "\n" + rows + "File Creation Time: 0910202623:00|||||||\n").encode()


def _other(n: int = 10) -> bytes:
    rows = "".join(
        f"B{i:03d}|Company B{i} Common Stock|N|B{i:03d}|N|100|N|B{i:03d}\n" for i in range(n)
    )
    return ("|".join(_OTHER) + "\n" + rows + "File Creation Time: 0910202623:00|||||||\n").encode()


def _fetcher(handler) -> tuple[HttpDirectoryFetcher, list[httpx.Request]]:  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    fetcher = HttpDirectoryFetcher(
        allowed_hosts=CONFIG.allowed_hosts(),
        user_agent="t",
        transport=httpx.MockTransport(wrapped),
    )
    return fetcher, seen


def _routes(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path.endswith("nasdaqlisted.txt"):
        if request.headers.get("if-none-match") == '"L1"':
            return httpx.Response(304)
        return httpx.Response(200, content=_listed(), headers={"ETag": '"L1"'})
    if path.endswith("otherlisted.txt"):
        return httpx.Response(200, content=_other(), headers={"ETag": '"O1"'})
    return httpx.Response(200, content=b'{"fields":["cik","name","ticker","exchange"],"data":[]}')


async def test_refresh_all_processes_each_source_independently(
    factory: Factory, tmp_path: Path
) -> None:
    fetcher, seen = _fetcher(_routes)
    outcomes = await refresh_sources(
        factory,
        SnapshotStore(tmp_path),
        fetcher,
        CONFIG,
        ["nasdaq_listed", "nasdaq_other_listed"],
        now=T0,
    )
    assert [o.status for o in outcomes] == ["OK", "OK"]
    assert all(o.result and o.result.applied for o in outcomes)
    async with factory() as session:
        assert (
            await session.execute(select(func.count()).select_from(Instrument))
        ).scalar_one() == 40
        etags = {
            s.source_id: s.http_etag
            for s in (await session.execute(select(SourceSnapshot))).scalars()
        }
    assert etags == {"nasdaq_listed": '"L1"', "nasdaq_other_listed": '"O1"'}
    assert len(seen) == 2


async def test_second_refresh_sends_validators_and_records_not_modified(
    factory: Factory, tmp_path: Path
) -> None:
    store = SnapshotStore(tmp_path)
    fetcher, seen = _fetcher(_routes)
    await refresh_sources(factory, store, fetcher, CONFIG, ["nasdaq_listed"], now=T0)
    again = await refresh_sources(
        factory, store, fetcher, CONFIG, ["nasdaq_listed"], now=T0 + timedelta(days=1)
    )
    assert again[0].status == "NOT_MODIFIED"
    assert seen[-1].headers["if-none-match"] == '"L1"'
    async with factory() as session:
        count = (
            await session.execute(select(func.count()).select_from(SourceSnapshot))
        ).scalar_one()
    assert count == 1  # a 304 stores no duplicate raw snapshot


async def test_one_failing_source_does_not_block_or_roll_back_another(
    factory: Factory, tmp_path: Path
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("nasdaqlisted.txt"):
            return httpx.Response(503)
        return _routes(request)

    fetcher, _ = _fetcher(handler)
    outcomes = await refresh_sources(
        factory,
        SnapshotStore(tmp_path),
        fetcher,
        CONFIG,
        ["nasdaq_listed", "nasdaq_other_listed"],
        now=T0,
    )
    assert [(o.source_id, o.status) for o in outcomes] == [
        ("nasdaq_listed", "FAILED"),
        ("nasdaq_other_listed", "OK"),
    ]
    assert "503" in (outcomes[0].detail or "")
    async with factory() as session:
        assert (
            await session.execute(select(func.count()).select_from(Instrument))
        ).scalar_one() == 10


async def test_html_challenge_page_is_recorded_as_rejected_and_reconciles_nothing(
    factory: Factory, tmp_path: Path
) -> None:
    fetcher, _ = _fetcher(
        lambda r: httpx.Response(200, content=b"<html><body>Access denied</body></html>")
    )
    outcomes = await refresh_sources(
        factory, SnapshotStore(tmp_path), fetcher, CONFIG, ["nasdaq_listed"], now=T0
    )
    assert outcomes[0].status == "FAILED"
    assert outcomes[0].result is not None and outcomes[0].result.outcome == "REJECTED"
    async with factory() as session:
        assert (
            await session.execute(select(func.count()).select_from(Instrument))
        ).scalar_one() == 0
        row = (await session.execute(select(SourceSnapshot))).scalar_one()
    assert row.ingest_status == "REJECTED" and "NOT_A_DATA_FILE" in (row.error_summary or "")


async def test_sec_is_never_contacted_without_a_declared_user_agent(
    factory: Factory, tmp_path: Path
) -> None:
    fetcher, seen = _fetcher(_routes)
    without = await refresh_sources(
        factory, SnapshotStore(tmp_path), fetcher, CONFIG, ["sec_company_tickers_exchange"], now=T0
    )
    assert without[0].status == "FAILED" and "USER_AGENT" in (without[0].detail or "")
    assert seen == []

    with_agent = await refresh_sources(
        factory,
        SnapshotStore(tmp_path),
        fetcher,
        CONFIG,
        ["sec_company_tickers_exchange"],
        now=T0,
        user_agents={"sec_company_tickers_exchange": "App contact@example.com"},
    )
    assert seen[0].headers["user-agent"] == "App contact@example.com"
    # an empty (0-record) SEC file is rejected by the empty-snapshot gate, never trusted
    assert with_agent[0].result is not None and with_agent[0].result.outcome == "REJECTED"


async def test_unknown_source_is_reported_not_raised(factory: Factory, tmp_path: Path) -> None:
    fetcher, _ = _fetcher(_routes)
    outcomes = await refresh_sources(
        factory, SnapshotStore(tmp_path), fetcher, CONFIG, ["nope"], now=T0
    )
    assert outcomes[0].status == "FAILED"


async def test_source_check_validates_without_storing_anything(
    factory: Factory, tmp_path: Path
) -> None:
    fetcher, _ = _fetcher(_routes)
    report = await check_source(fetcher, CONFIG, "nasdaq_listed", now=T0)
    assert report["ok"] is True and report["records"] == 30 and report["etag"] == '"L1"'
    bad_fetcher, _ = _fetcher(lambda r: httpx.Response(200, content=b"<html></html>"))
    bad = await check_source(bad_fetcher, CONFIG, "nasdaq_listed", now=T0)
    assert bad["ok"] is False and "NOT_A_DATA_FILE" in bad["anomalies"]
    down, _ = _fetcher(lambda r: httpx.Response(500))
    assert (await check_source(down, CONFIG, "nasdaq_listed", now=T0))["ok"] is False
    async with factory() as session:
        assert (
            await session.execute(select(func.count()).select_from(SourceSnapshot))
        ).scalar_one() == 0


async def test_a_source_not_allowed_in_the_deployment_mode_is_refused_without_a_request(
    factory: Factory, tmp_path: Path
) -> None:
    """M3 test 027: Nasdaq Fund Network data is for internal non-commercial use only."""

    fetcher, seen = _fetcher(_routes)
    outcomes = await refresh_sources(
        factory,
        SnapshotStore(tmp_path),
        fetcher,
        CONFIG,
        ["nasdaq_mfunds", "nasdaq_listed"],
        now=T0,
        deployment_mode="PUBLIC",
    )
    by_source = {o.source_id: o for o in outcomes}
    assert by_source["nasdaq_mfunds"].status == "DISABLED_IN_MODE"
    assert "PUBLIC" in (by_source["nasdaq_mfunds"].detail or "")
    assert "non-commercial" in (by_source["nasdaq_mfunds"].detail or "")
    assert (
        by_source["nasdaq_listed"].status == "OK"
    )  # a source with no restriction runs in any mode
    assert [str(r.url) for r in seen] == [CONFIG.sources["nasdaq_listed"].default_url]
    assert not any("mfundslist" in str(r.url) for r in seen)


async def test_a_source_with_no_parser_is_a_recorded_failure_and_downloads_nothing(
    factory: Factory, tmp_path: Path
) -> None:
    """
    The file Nasdaq documents for this source is not published (checked 2026-11-03), so there is no
    parser: the allowed mode answers with a recorded failure that says why, and makes no request.
    """

    fetcher, seen = _fetcher(lambda request: httpx.Response(404))
    outcomes = await refresh_sources(
        factory,
        SnapshotStore(tmp_path),
        fetcher,
        CONFIG,
        ["nasdaq_mfunds"],
        now=T0,
        deployment_mode="LOCAL_PERSONAL",
    )
    assert [o.status for o in outcomes] == ["FAILED"]
    assert "no parser exists" in (outcomes[0].detail or "")
    assert "NOT PUBLISHED" in (outcomes[0].detail or "")
    assert seen == []
