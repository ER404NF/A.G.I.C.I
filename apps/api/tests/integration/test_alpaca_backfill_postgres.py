"""The Alpaca adapter inside the real backfill job: the stored exchange calendar gives each intraday
bar its session, and the bars land in Parquet + PostgreSQL coverage (M4.11, M4.82-M4.86;
CLOSEOUT 04-01). Alpaca itself is a mock transport: nothing here contacts the service."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from tests.integration.test_marketdata_backfill_postgres import _instrument
from tests.unit.marketdata.test_canonical_models import INSTRUMENT
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.backfill import BackfillRequest
from trading_platform.marketdata.backfill_job import execute_backfill_job, load_session_classifier
from trading_platform.marketdata.calendar import US_EQUITY_GROUP, parse_alpaca_calendar
from trading_platform.marketdata.db_models import ProviderRateEvent
from trading_platform.marketdata.enums import SessionKind
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.providers.alpaca_rest import AlpacaMarketDataProvider

NOW = datetime(2026, 3, 9, 12, 0, tzinfo=UTC)
KEY_ID, SECRET = "PKTESTKEYID0001", "test-secret-value-0002-not-real"


def ns(year: int, month: int, day: int, hour: int, minute: int = 0) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=UTC).timestamp()) * NS_PER_SECOND


# Friday 2026-03-06, New York on standard time (the US spring-forward is Sunday 2026-03-08):
# pre-market 09:00-14:30 UTC, regular 14:30-21:00 UTC, after-market 21:00-01:00 UTC
FRIDAY = json.dumps(
    [
        {
            "date": "2026-03-06",
            "open": "09:30",
            "close": "16:00",
            "session_open": "0400",
            "session_close": "2000",
        }
    ]
).encode()
START, END = ns(2026, 3, 6, 9), ns(2026, 3, 6, 23)


async def _store_friday(factory: Factory) -> None:
    async with factory() as session:
        await repo.store_sessions(
            session,
            parse_alpaca_calendar(FRIDAY).records,
            source_id="alpaca_calendar",
            observed_at=NOW,
        )
        await session.commit()


def _request(provider: str = "alpaca", timeframe: int = 60) -> BackfillRequest:
    return BackfillRequest(INSTRUMENT, provider, "iex", timeframe, START, END)


class TestLoadSessionClassifier:
    async def test_it_labels_each_minute_with_the_stored_session(self, factory: Factory) -> None:
        await _store_friday(factory)
        classify = await load_session_classifier(factory, _request())
        assert classify is not None
        assert classify(ns(2026, 3, 6, 9, 30)) is SessionKind.PREMARKET
        assert classify(ns(2026, 3, 6, 14, 29)) is SessionKind.PREMARKET
        assert classify(ns(2026, 3, 6, 14, 30)) is SessionKind.REGULAR  # 09:30 in New York
        assert classify(ns(2026, 3, 6, 20, 59)) is SessionKind.REGULAR
        assert classify(ns(2026, 3, 6, 21, 0)) is SessionKind.AFTERMARKET  # 16:00 in New York
        assert classify(ns(2026, 3, 6, 23, 0)) is SessionKind.AFTERMARKET

    async def test_the_previous_local_days_after_market_covers_the_start_of_the_next_utc_day(
        self, factory: Factory
    ) -> None:
        # Thursday's after-market (16:00-20:00 New York) runs to 01:00 UTC on Friday: a request that
        # starts at 00:30 UTC on Friday needs THURSDAY's row, which is stored under Thursday's date
        thursday = json.dumps(
            [
                {
                    "date": "2026-03-05",
                    "open": "09:30",
                    "close": "16:00",
                    "session_open": "0400",
                    "session_close": "2000",
                }
            ]
        ).encode()
        async with factory() as session:
            await repo.store_sessions(
                session,
                parse_alpaca_calendar(thursday).records,
                source_id="alpaca_calendar",
                observed_at=NOW,
            )
            await session.commit()
        early = BackfillRequest(
            INSTRUMENT, "alpaca", "iex", 60, ns(2026, 3, 6, 0, 30), ns(2026, 3, 6, 0, 59)
        )
        classify = await load_session_classifier(factory, early)
        assert classify is not None
        assert classify(ns(2026, 3, 6, 0, 30)) is SessionKind.AFTERMARKET

    async def test_a_day_with_no_stored_session_is_unknown_not_closed_or_regular(
        self, factory: Factory
    ) -> None:
        await _store_friday(factory)
        classify = await load_session_classifier(factory, _request())
        assert classify is not None
        assert classify(ns(2026, 3, 7, 15)) is SessionKind.UNKNOWN  # Saturday: no row

    async def test_no_stored_calendar_means_no_classifier_so_bars_say_unknown(
        self, factory: Factory
    ) -> None:
        assert await load_session_classifier(factory, _request()) is None

    async def test_daily_bars_need_no_calendar(self, factory: Factory) -> None:
        await _store_friday(factory)
        assert await load_session_classifier(factory, _request(timeframe=86_400)) is None

    async def test_crypto_needs_no_calendar(self, factory: Factory) -> None:
        await _store_friday(factory)
        assert await load_session_classifier(factory, _request("coinbase_exchange")) is None

    async def test_another_venue_groups_rows_are_not_used(self, factory: Factory) -> None:
        rows = parse_alpaca_calendar(FRIDAY, venue_group="BIST").records
        async with factory() as session:
            await repo.store_sessions(session, rows, source_id="x", observed_at=NOW)
            await session.commit()
        assert await load_session_classifier(factory, _request()) is None
        assert US_EQUITY_GROUP == "US_EQUITY"


def _bars_handler(request: httpx.Request) -> httpx.Response:
    def row(hour: int, minute: int) -> dict[str, object]:
        stamp = datetime(2026, 3, 6, hour, minute, tzinfo=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {"t": stamp, "o": 10, "h": 12, "l": 9, "c": 11, "v": 100, "n": 5, "vw": 10.5}

    body = {"bars": {"AAPL": [row(9, 30), row(15, 0), row(22, 0)]}, "next_page_token": None}
    return httpx.Response(200, json=body)


async def test_a_backfill_through_the_adapter_stores_bars_with_their_sessions(
    factory: Factory, tmp_path: Path
) -> None:
    await _instrument(factory)
    await _store_friday(factory)
    request = _request()
    classify = await load_session_classifier(factory, request)
    provider = AlpacaMarketDataProvider(
        KEY_ID,
        SECRET,
        client=httpx.AsyncClient(
            base_url="https://data.alpaca.markets", transport=httpx.MockTransport(_bars_handler)
        ),
        clock_ns=lambda: int(NOW.timestamp()) * NS_PER_SECOND,
        session_classifier=classify,
    )
    store = HistoricalBarStore(tmp_path)
    result = await execute_backfill_job(
        request.payload(), factory=factory, store=store, provider=provider, now=NOW
    )
    assert result["bars_written"] == 3 and result["chunks_fetched"] == 1
    stored = store.read_bars(
        provider_id="alpaca",
        feed_id="iex",
        timeframe_seconds=60,
        instrument_id=INSTRUMENT,
        start_ns=START,
        end_ns=END,
    )
    assert [b.session_kind for b in stored] == [
        SessionKind.PREMARKET,
        SessionKind.REGULAR,
        SessionKind.AFTERMARKET,
    ]
    assert {b.provider_id for b in stored} == {"alpaca"} and {b.feed_id for b in stored} == {"iex"}
    assert KEY_ID not in json.dumps(result) and SECRET not in json.dumps(result)


async def test_without_a_stored_calendar_the_bars_are_stored_unknown_not_guessed(
    factory: Factory, tmp_path: Path
) -> None:
    await _instrument(factory)
    request = _request()
    assert await load_session_classifier(factory, request) is None
    provider = AlpacaMarketDataProvider(
        KEY_ID,
        SECRET,
        client=httpx.AsyncClient(
            base_url="https://data.alpaca.markets", transport=httpx.MockTransport(_bars_handler)
        ),
        clock_ns=lambda: int(NOW.timestamp()) * NS_PER_SECOND,
    )
    store = HistoricalBarStore(tmp_path)
    await execute_backfill_job(
        request.payload(), factory=factory, store=store, provider=provider, now=NOW
    )
    stored = store.read_bars(
        provider_id="alpaca",
        feed_id="iex",
        timeframe_seconds=60,
        instrument_id=INSTRUMENT,
        start_ns=START,
        end_ns=END,
    )
    assert {b.session_kind for b in stored} == {SessionKind.UNKNOWN}
    assert date(2026, 3, 6).isoformat() == "2026-03-06"


class RecordingAlpaca(AlpacaMarketDataProvider):
    """The real adapter on a mock transport that remembers whether the worker closed it."""

    aclose_calls = 0

    async def aclose(self) -> None:
        type(self).aclose_calls += 1
        await super().aclose()


class _Engine:
    disposed = 0

    async def dispose(self) -> None:
        type(self).disposed += 1


class TestTheWorkerEntryPoint:
    """``handle`` is what the job queue calls: it builds its own engine, calendar and adapter."""

    @staticmethod
    def wire(monkeypatch, factory, settings_factory, tmp_path):  # type: ignore[no-untyped-def]
        from trading_platform.marketdata import backfill_job

        RecordingAlpaca.aclose_calls = 0
        _Engine.disposed = 0
        monkeypatch.setattr(
            backfill_job, "get_settings", lambda: settings_factory(data_root=tmp_path)
        )
        monkeypatch.setattr(backfill_job, "create_database_engine", lambda settings: _Engine())
        monkeypatch.setattr(backfill_job, "create_session_factory", lambda engine: factory)
        return backfill_job

    @staticmethod
    def context(request: BackfillRequest):  # type: ignore[no-untyped-def]
        from trading_platform.jobs.handlers import JobContext

        return JobContext(
            job_id=str(uuid.uuid4()),
            job_type="market_data.backfill",
            payload=request.payload(),
            worker_id="w1",
            attempt=1,
        )

    async def test_the_stored_calendar_reaches_the_adapter_and_everything_is_closed(
        self,
        factory: Factory,
        settings_factory,
        monkeypatch,
        tmp_path: Path,  # type: ignore[no-untyped-def]
    ) -> None:
        job = self.wire(monkeypatch, factory, settings_factory, tmp_path)
        await _instrument(factory)
        await _store_friday(factory)
        seen: dict[str, object] = {}

        def build(provider_id: str, *, session_classifier=None):  # type: ignore[no-untyped-def]
            seen["provider_id"], seen["classifier"] = provider_id, session_classifier
            return RecordingAlpaca(
                KEY_ID,
                SECRET,
                client=httpx.AsyncClient(
                    base_url="https://data.alpaca.markets",
                    transport=httpx.MockTransport(_bars_handler),
                ),
                clock_ns=lambda: int(NOW.timestamp()) * NS_PER_SECOND,
                session_classifier=session_classifier,
            )

        monkeypatch.setattr(job.registry, "build_adapter", build)
        result = await job.handle(self.context(_request()))
        assert seen["provider_id"] == "alpaca" and seen["classifier"] is not None
        assert result["bars_written"] == 3
        stored = HistoricalBarStore(tmp_path.joinpath(*job.BARS_SUBPATH)).read_bars(
            provider_id="alpaca",
            feed_id="iex",
            timeframe_seconds=60,
            instrument_id=INSTRUMENT,
            start_ns=START,
            end_ns=END,
        )
        assert [b.session_kind for b in stored] == [
            SessionKind.PREMARKET,
            SessionKind.REGULAR,
            SessionKind.AFTERMARKET,
        ]
        assert RecordingAlpaca.aclose_calls == 1 and _Engine.disposed == 1
        # the worker drew its one request from the budget EVERY process shares (ADR-0083)
        async with factory() as session:
            drawn = (
                await session.execute(
                    select(func.count())
                    .select_from(ProviderRateEvent)
                    .where(ProviderRateEvent.provider_id == "alpaca")
                )
            ).scalar_one()
        assert drawn == 1

    async def test_without_keys_the_job_fails_plainly_and_still_releases_the_engine(
        self,
        factory: Factory,
        settings_factory,
        monkeypatch,
        tmp_path: Path,
        no_alpaca_keys: None,  # type: ignore[no-untyped-def]
    ) -> None:
        from trading_platform.marketdata.providers.errors import (
            ProviderError,
            ProviderErrorCategory,
        )

        job = self.wire(monkeypatch, factory, settings_factory, tmp_path)
        await _instrument(factory)
        with pytest.raises(ProviderError) as excinfo:
            await job.handle(self.context(_request()))
        assert excinfo.value.category is ProviderErrorCategory.INVALID_REQUEST
        assert _Engine.disposed == 1
