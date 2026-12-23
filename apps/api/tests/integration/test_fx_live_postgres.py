"""ADR-0102 end to end: a local websocket speaks Tiingo's documented messages; the real runtime,
bus and sink give the chart its quote and candle, and nothing of it is ever written down: Tiingo's
terms do not allow keeping its data (docs/release/data-source-terms.md)."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
import websockets
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.conftest import Factory
from tests.integration.test_live_runtime_postgres import FAST, eventually, request
from tests.unit.marketdata.test_canonical_models import make_bar
from trading_platform.core.config import get_settings
from trading_platform.data_sources.providers.tiingo.fx_history import TiingoFxHistory
from trading_platform.db.base import Base
from trading_platform.execution.engine import DemoEngine
from trading_platform.instruments.fx_pairs import ensure_fx_pairs, pair_id
from trading_platform.marketdata.bus import Channel, MarketDataBus, Resolution
from trading_platform.marketdata.enums import MarketDataQuality
from trading_platform.marketdata.fx_history import FxHistory
from trading_platform.marketdata.lease import LiveManagerLease
from trading_platform.marketdata.live_runtime import LiveMarketRuntime
from trading_platform.marketdata.live_wiring import tiingo_definition
from trading_platform.marketdata.memory_only_purge import purge_memory_only
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.providers.policy import SourcePolicy
from trading_platform.marketdata.providers.resolver import MarketDataResolver, ResolverConfig
from trading_platform.marketdata.query_service import MarketDataQueryService
from trading_platform.marketdata.session_memory import (
    CHART_ONLY,
    SESSION_MEMORY,
)

EURUSD = pair_id("EUR/USD")


class _Route:
    def resolve(self, instrument_id: uuid.UUID, channel: Channel) -> Resolution:
        return Resolution("tiingo", "fx", MarketDataQuality.FREE_EXCHANGE_LIMITED)


@pytest.fixture(autouse=True)
def _empty_memory() -> Any:
    SESSION_MEMORY.clear()
    yield
    SESSION_MEMORY.clear()


async def _everything_stored(factory: Factory) -> str:
    """Every row of every table, as text."""

    out = []
    async with factory() as session:
        for table in Base.metadata.sorted_tables:
            query = f'SELECT t::text FROM "{table.name}" t'  # noqa: S608 - our own table names
            rows = await session.execute(text(query))
            out += [str(row[0]) for row in rows]
    return "\n".join(out)


async def test_a_forex_quote_becomes_a_candle_and_nothing_of_it_is_kept(
    factory: Factory, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)  # the most talkative setting there is
    logging.getLogger("websockets").setLevel(logging.DEBUG)
    async with factory() as session, session.begin():
        await ensure_fx_pairs(session, now=datetime.now(tz=UTC))
    received: list[dict[str, Any]] = []

    async def tiingo(socket: Any) -> None:
        received.append(json.loads(await socket.recv()))
        await socket.send(json.dumps({"messageType": "I", "data": {"subscriptionId": 1}}))
        at = datetime.now(tz=UTC).isoformat()
        data = ["Q", "eurusd", at, 1000000, 1.234567, 1.234568, 1000000, 1.234569]
        await socket.send(json.dumps({"service": "fx", "messageType": "A", "data": data}))
        await socket.close()  # a dropped connection must not write a gap or a price either

    quiet = logging.getLogger("test-server")
    quiet.setLevel(logging.CRITICAL)  # the pretend Tiingo's own log is not the app's
    async with websockets.serve(tiingo, "127.0.0.1", 0, logger=quiet) as server:
        port = next(iter(server.sockets)).getsockname()[1]
        engine = create_async_engine(get_settings().database.dsn)
        bus = MarketDataBus(_Route())
        runtime = LiveMarketRuntime(
            definitions=[tiingo_definition("test-token", 10, url=f"ws://127.0.0.1:{port}")],
            bus=bus,
            lease=LiveManagerLease(engine, f"fx_{uuid.uuid4().hex}"),
            session_factory=factory,
            store=HistoricalBarStore(tmp_path),
            timings=FAST,
        )
        runtime.attach()
        task = asyncio.create_task(runtime.run())
        try:
            bus.connect("viewer")
            bus.subscribe("viewer", request((EURUSD, ["quote", "bar_1m"])))

            async def shown() -> bool:
                return SESSION_MEMORY.last_bar(EURUSD) is not None and len(received) > 1

            await eventually(shown, what="the chart has its candle, and the line dropped once")
            quote, bar = SESSION_MEMORY.quote(EURUSD), SESSION_MEMORY.last_bar(EURUSD)
        finally:
            runtime.stop()
            await asyncio.wait_for(task, 10)  # the last flush happens here
            await engine.dispose()

    assert received[0]["eventData"]["tickers"] == ["eurusd"]
    assert quote is not None and bar is not None
    assert (quote.bid_price, quote.ask_price) == (Decimal("1.234567"), Decimal("1.234569"))
    assert bar.close == Decimal("1.234568")

    stored = await _everything_stored(factory)
    assert "EUR/USD" in stored  # the check does read the tables
    assert "1.23456" not in stored and "tiingo" not in stored.lower()
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []
    assert "1.23456" not in caplog.text and "test-token" not in caplog.text
    assert SESSION_MEMORY.quote(EURUSD) is None and SESSION_MEMORY.last_bar(EURUSD) is None


async def test_only_the_chart_is_given_the_prices_in_memory(
    factory: Factory, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    minute = 60 * 10**9
    now = datetime(2026, 12, 16, 12, 0, 30, tzinfo=UTC)
    now_ns = int(now.timestamp()) // 60 * minute
    asked: list[httpx.Request] = []

    def tiingo(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        row = {"date": "2026-12-16T11:59:00.000Z", "ticker": "eurusd"}
        prices = {"open": 1.234567, "high": 1.234567, "low": 1.234567, "close": 1.234567}
        return httpx.Response(200, json=[row | prices])

    chart_history = FxHistory(
        SESSION_MEMORY,
        source=TiingoFxHistory(transport=httpx.MockTransport(tiingo)),
        token=lambda: "test-token",
        clock=lambda: now,
    )
    caplog.set_level(logging.DEBUG)
    async with factory() as session, session.begin():
        await ensure_fx_pairs(session, now=datetime.now(tz=UTC))
    SESSION_MEMORY.put_bar(
        replace(
            make_bar(now_ns),
            instrument_id=EURUSD,
            provider_id="tiingo",
            feed_id="fx",
        )
    )
    policy = SourcePolicy(enabled_overrides={"tiingo": True})
    resolver = MarketDataResolver(policy, ResolverConfig(tiingo_configured=True))

    async with factory() as session:

        def service(fx: FxHistory | None) -> MarketDataQueryService:
            return MarketDataQueryService(
                session, HistoricalBarStore(tmp_path), resolver, policy, fx=fx
            )

        window = {"start_ns": now_ns - 5 * minute, "end_ns": now_ns + minute}
        # the assistant's service has no memory: it is told why, gets no price, and asks for none
        model = await service(None).get_bars(EURUSD, timeframe_seconds=60, **window)
        assert model.bars == [] and model.unavailable_reason == CHART_ONLY and asked == []

        chart = await service(chart_history).get_bars(EURUSD, timeframe_seconds=60, **window)
        starts = [bar.bar_start_ns for bar in chart.bars]
        assert starts == [now_ns - minute, now_ns]  # Tiingo's candle, then the live one
        assert chart.source is not None and len(asked) == 1
        assert not chart.complete  # it begins later than was asked for
        odd = await service(chart_history).get_bars(EURUSD, timeframe_seconds=120, **window)
        assert odd.bars == [] and "candle size" in str(odd.unavailable_reason)
        latest = (await service(chart_history).get_latest([EURUSD]))[0]
        assert latest.bar is not None

        # with the candles in memory, it still gets none
        model = await service(None).get_bars(EURUSD, timeframe_seconds=60, **window)
        assert model.bars == [] and model.unavailable_reason == CHART_ONLY
        told = (await service(None).get_latest([EURUSD]))[0]
        assert (told.quote, told.bar, told.unavailable_reason) == (None, None, CHART_ONLY)
        assert not session.new and not session.dirty

    stored = await _everything_stored(factory)
    assert "1.23456" not in stored and "tiingo" not in stored.lower()
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []
    assert "1.23456" not in caplog.text and "test-token" not in caplog.text


async def test_wallets_never_ask_for_a_forex_price(factory: Factory) -> None:
    async with factory() as session, session.begin():
        await ensure_fx_pairs(session, now=datetime.now(tz=UTC))
    bus = MarketDataBus(_Route())
    engine = DemoEngine(factory, bus, lambda _snapshots: _Route())
    engine.watch(EURUSD)
    await engine.run_once()
    assert bus.refcount(EURUSD, Channel.QUOTE) == 0


async def test_what_an_earlier_build_stored_is_removed_and_nothing_else(
    factory: Factory, tmp_path: Path
) -> None:
    async with factory() as session, session.begin():
        await ensure_fx_pairs(session, now=datetime.now(tz=UTC))
        for provider in ("tiingo", "alpaca"):
            await session.execute(
                text(
                    "INSERT INTO latest_market_quotes (instrument_id, provider_id, feed_id, "
                    "bid_price, ask_price, event_time_ns, received_at_ns, quality) VALUES "
                    "(:i, :p, 'f', 1, 2, 1, 1, 'FREE_EXCHANGE_LIMITED')"
                ),
                {"i": EURUSD, "p": provider},
            )
            await session.execute(
                text(
                    "INSERT INTO market_data_files (file_id, data_kind, provider_id, feed_id, "
                    "timeframe_seconds, partition_path, file_path, content_sha256, row_count, "
                    "min_event_ns, max_event_ns, schema_version, created_at, build_id) "
                    "VALUES (:f, 'bars', "
                    ":p, 'f', 60, :p, :path, :sha, 1, 1, 1, 1, now(), 'b')"
                ),
                {
                    "f": uuid.uuid4(),
                    "p": provider,
                    "path": f"{provider}/a.parquet",
                    "sha": ("a" if provider == "tiingo" else "b") * 64,
                },
            )
            (tmp_path / provider).mkdir()
            (tmp_path / provider / "a.parquet").write_bytes(b"x")

    assert await purge_memory_only(factory, HistoricalBarStore(tmp_path)) == 1
    stored = await _everything_stored(factory)
    assert "tiingo" not in stored and stored.count("alpaca") >= 2
    assert not (tmp_path / "tiingo" / "a.parquet").exists()
    assert (tmp_path / "alpaca" / "a.parquet").exists()
    assert await purge_memory_only(factory, HistoricalBarStore(tmp_path)) == 0
