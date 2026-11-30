"""The Rust backfill job against the Python one, on a mock Coinbase and a database (ADR-0097).

The same payload runs through ``backfill.run_backfill`` (Python, with the real Coinbase adapter)
against one throwaway schema, and through the Rust job (via ``agici_native.backfill_job_run``)
against another, each talking to its own copy of a scripted local server. What must agree: the
result the job reports, the error it fails with, the rows in every table it writes (file names and
hashes aside, which depend on the Parquet writer), the bars read back from each tree, the raw
artifacts and the rate-budget draws. Skipped without the extension or a database.
"""

from __future__ import annotations

import asyncio
import json
import threading
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import trading_platform.db.models  # noqa: F401  (registers every table)
from trading_platform.core.config import Settings
from trading_platform.db.base import Base
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import Instrument
from trading_platform.marketdata.backfill import BackfillRequest, run_backfill
from trading_platform.marketdata.backfill_job import BackfillJobError, execute_backfill_job
from trading_platform.marketdata.disk import backfill_pause_reason
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.providers.coinbase_exchange import CoinbaseExchangeProvider
from trading_platform.marketdata.providers.errors import ProviderError
from trading_platform.marketdata.ratelimit import RequestPriority
from trading_platform.marketdata.raw_artifacts import make_raw_sink
from trading_platform.marketdata.shared_ratelimit import SharedRateBudget

native = pytest.importorskip("agici_native")
Factory = async_sessionmaker[AsyncSession]

T0 = 1_767_225_600
NS = 10**9
INSTRUMENT = uuid.UUID(int=0xC01DBA5E)
NOW = datetime.fromtimestamp(T0 + 700 * 60 + 30, UTC)
CLOCK_NS = int(NOW.timestamp()) * NS + 123
PER_MINUTE = 540


# -- a scripted Coinbase ----------------------------------------------------------------------
@dataclass
class Script:
    """What the server does: by request number (from 1), a reply other than the candles."""

    replies: dict[int, tuple[int, dict[str, str], str]] = field(default_factory=dict)
    empty_after: int | None = None  # candles at or after this second are not served


def candles(granularity: int, start: int, end: int, script: Script) -> list[list[Any]]:
    rows: list[list[Any]] = []
    t = start - start % granularity
    while t <= end:
        if t >= start and (script.empty_after is None or t < script.empty_after):
            n = (t - T0) // granularity
            low = Decimal(100 + n % 37) + Decimal(n % 11) / Decimal(10)
            rows.append(
                [
                    t,
                    float(low),
                    float(low + 2),
                    float(low + 1),
                    float(low + Decimal("0.5")),
                    1.25 + n % 7,
                ]
            )
        t += granularity
    return rows[::-1]  # newest first, as Coinbase answers


def serve(script: Script) -> tuple[ThreadingHTTPServer, str, list[str]]:
    seen: list[str] = []
    counter = {"n": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            counter["n"] += 1
            seen.append(self.path)
            query = parse_qs(urlparse(self.path).query)
            status, headers, body = script.replies.get(counter["n"], (200, {}, ""))
            if not body:
                from datetime import datetime as dt

                def seconds(value: str) -> int:
                    return int(dt.fromisoformat(value.replace("Z", "+00:00")).timestamp())

                rows = candles(
                    int(query["granularity"][0]),
                    seconds(query["start"][0]),
                    seconds(query["end"][0]),
                    script,
                )
                body = json.dumps(rows)
            payload = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}", seen


# -- two schemas ------------------------------------------------------------------------------
async def _schema(name: str) -> tuple[Factory, Any]:
    settings = Settings()
    admin = create_async_engine(settings.database.dsn)
    async with asyncio.timeout(5):
        async with admin.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{name}"'))
    engine = create_async_engine(
        settings.database.dsn, connect_args={"options": f"-c search_path={name},public"}
    )
    async with engine.begin() as connection:
        await connection.run_sync(lambda c: Base.metadata.create_all(c, checkfirst=False))
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with factory() as session:
        session.add(
            Instrument(
                instrument_id=INSTRUMENT,
                instrument_type=InstrumentType.CRYPTO_SPOT_PAIR.value,
                display_symbol="BTC-USD",
                display_name="Bitcoin",
                lifecycle_status=LifecycleStatus.ACTIVE.value,
                classification_source="test",
                classification_confidence=Decimal("1"),
            )
        )
        await session.commit()
    return factory, (admin, engine)


async def _drop(created: list[tuple[str, Any]]) -> None:
    for name, (admin, engine) in created:
        await engine.dispose()
        async with admin.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{name}" CASCADE'))
        await admin.dispose()


@pytest.fixture
async def world(tmp_path: Path) -> AsyncIterator[tuple[Factory, Factory, str, Path]]:
    try:
        Settings()
    except Exception:
        pytest.skip("no usable settings/secrets for a real PostgreSQL")
    names = [f"t_{uuid.uuid4().hex[:12]}" for _ in range(2)]
    created: list[tuple[str, Any]] = []
    try:
        python_factory, engines = await _schema(names[0])
        created.append((names[0], engines))
        rust_factory, engines = await _schema(names[1])
        created.append((names[1], engines))
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        await _drop(created)
        pytest.skip(f"PostgreSQL not reachable/usable: {type(exc).__name__}")
    try:
        yield python_factory, rust_factory, names[1], tmp_path
    finally:
        await _drop(created)


async def seed(
    factory: Factory, *, covered: list[tuple[int, int]], gaps: list[tuple[int, int]]
) -> None:
    async with factory() as session:
        for start, end in covered:
            await session.execute(
                text(
                    "INSERT INTO market_data_coverage (instrument_id, provider_id, feed_id, "
                    "data_kind, timeframe_seconds, adjustment_mode, coverage_start_ns, "
                    "coverage_end_ns, quality, verified_at) VALUES (:i, 'coinbase_exchange', "
                    "'public_rest', 'bars', 60, 'RAW', :s, :e, 'EXCHANGE_PUBLIC_LIVE', :v)"
                ),
                {"i": INSTRUMENT, "s": start, "e": end, "v": NOW},
            )
        for n, (start, end) in enumerate(gaps):
            await session.execute(
                text(
                    "INSERT INTO market_data_gaps (gap_id, instrument_id, provider_id, feed_id, "
                    "data_kind, timeframe_seconds, start_ns, end_ns, reason, status, "
                    "detected_at, details) VALUES (:g, :i, 'coinbase_exchange', 'public_rest', "
                    "'bars', 60, :s, :e, 'UNKNOWN', 'OPEN', :d, '{}')"
                ),
                {"g": uuid.UUID(int=0xB000 + n), "i": INSTRUMENT, "s": start, "e": end, "d": NOW},
            )
        await session.commit()


def payload(start_min: int, end_min: int, **extra: Any) -> dict[str, Any]:
    return {
        "instrument_id": str(INSTRUMENT),
        "provider_id": "coinbase_exchange",
        "feed_id": "public_rest",
        "data_kind": "BAR",
        "timeframe_seconds": 60,
        "start_ns": (T0 + start_min * 60) * NS,
        "end_ns": (T0 + end_min * 60) * NS,
        "adjustment_mode": "RAW",
        "session_policy": "ALL_PROVIDER",
        **extra,
    }


# -- running both -----------------------------------------------------------------------------
async def run_python(
    factory: Factory, root: Path, body: dict[str, Any], base_url: str
) -> dict[str, Any]:
    async def no_sleep(_: float) -> None:
        return None

    client = httpx.AsyncClient(base_url=base_url, timeout=10)
    provider = CoinbaseExchangeProvider(client=client, clock_ns=lambda: CLOCK_NS)
    bars_root = root / "bars"
    try:
        result = await run_backfill(
            factory=factory,
            store=HistoricalBarStore(bars_root),
            provider=provider,
            request=BackfillRequest.from_payload(body),
            provider_symbol="BTC-USD",
            now=NOW,
            budget=SharedRateBudget(factory, "coinbase_exchange", PER_MINUTE),
            priority=RequestPriority.USER_BACKFILL,
            sleep=no_sleep,
            disk_guard=lambda: backfill_pause_reason(bars_root, 50),
            raw_sink=make_raw_sink(factory, root / "raw", now=NOW),
        )
        return {"ok": result.as_result()}
    except ProviderError as error:
        return {"error": {"kind": type(error).__name__, "message": str(error)}}
    finally:
        await client.aclose()


def run_rust(schema: str, root: Path, body: dict[str, Any], base_url: str) -> dict[str, Any]:
    answer: dict[str, Any] = json.loads(
        native.backfill_job_run(
            schema,
            str(root / "bars"),
            str(root / "raw"),
            json.dumps(body),
            base_url,
            NOW.isoformat(),
            CLOCK_NS,
            PER_MINUTE,
        )
    )
    return answer


TABLES: dict[str, tuple[str, str]] = {
    "market_data_files": (
        "file_id, created_at, file_path, content_sha256, build_id",
        "partition_path, min_event_ns",
    ),
    "market_data_coverage": ("", "coverage_start_ns"),
    "market_data_gaps": ("", "gap_id"),
    "market_data_raw_artifacts": ("artifact_id, stored_bytes", "relative_path"),
    "market_data_ingest_runs": ("ingest_run_id, completed_at", "requested_start_ns, started_at"),
    "provider_rate_events": ("event_id, at", "event_id"),
}


async def dump(factory: Factory) -> dict[str, list[dict[str, Any]]]:
    tables: dict[str, list[dict[str, Any]]] = {}
    async with factory() as session:
        for table, (excluded, order) in TABLES.items():
            result = await session.execute(text(f"SELECT * FROM {table} ORDER BY {order}"))  # noqa: S608
            drop = {c.strip() for c in excluded.split(",") if c.strip()}
            tables[table] = [
                {
                    k: (str(v) if isinstance(v, (uuid.UUID, datetime)) else v)
                    for k, v in row._mapping.items()
                    if k not in drop
                }
                for row in result
            ]
    return tables


def bars_in(root: Path, start_min: int, end_min: int) -> list[tuple[Any, ...]]:
    found = HistoricalBarStore(root / "bars").read_bars(
        provider_id="coinbase_exchange",
        feed_id="public_rest",
        timeframe_seconds=60,
        instrument_id=INSTRUMENT,
        start_ns=(T0 + start_min * 60) * NS,
        end_ns=(T0 + end_min * 60) * NS,
    )
    return [
        (
            b.bar_start_ns,
            b.bar_end_ns,
            b.open,
            b.high,
            b.low,
            b.close,
            b.volume,
            b.revision,
            b.settlement_state.value,
            b.received_at_ns,
            b.quality.value,
            b.session_kind.value,
        )
        for b in found
    ]


async def both(
    world: tuple[Factory, Factory, str, Path],
    body: dict[str, Any],
    script: Callable[[], Script],
    *,
    covered: list[tuple[int, int]] | None = None,
    gaps: list[tuple[int, int]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[str], list[str]]:
    python_factory, rust_factory, rust_schema, tmp = world
    for factory in (python_factory, rust_factory):
        await seed(factory, covered=covered or [], gaps=gaps or [])
    python_server, python_url, python_seen = serve(script())
    rust_server, rust_url, rust_seen = serve(script())
    try:
        python = await run_python(python_factory, tmp / "py", body, python_url)
        rust = await asyncio.to_thread(run_rust, rust_schema, tmp / "rs", body, rust_url)
    finally:
        python_server.shutdown()
        rust_server.shutdown()
    assert await dump(rust_factory) == await dump(python_factory), (python, rust)
    return python, rust, python_seen, rust_seen


def minutes(*pairs: tuple[int, int]) -> list[tuple[int, int]]:
    return [((T0 + s * 60) * NS, (T0 + e * 60) * NS) for s, e in pairs]


# -- the cases --------------------------------------------------------------------------------
async def test_a_plain_backfill_with_coverage_and_gaps(
    world: tuple[Factory, Factory, str, Path],
) -> None:
    # 700 minutes: windows of 300 candles at most; 200-300 is already covered; a gap inside
    # served time resolves, and a gap in time the server never serves is closed UNRESOLVABLE
    script = lambda: Script(empty_after=T0 + 650 * 60)  # noqa: E731
    python, rust, python_seen, rust_seen = await both(
        world,
        payload(0, 700),
        script,
        covered=minutes((200, 300)),
        gaps=minutes((400, 405), (660, 665)),
    )
    assert "ok" in python, python
    assert rust == python
    assert python["ok"]["bars_written"] > 500 and python["ok"]["new_files"] >= 1
    assert python["ok"]["gaps_resolved"] == 1
    assert python["ok"]["gaps_unresolvable"] == 1
    assert len(rust_seen) == len(python_seen)
    tmp = world[3]
    assert bars_in(tmp / "rs", 0, 700) == bars_in(tmp / "py", 0, 700)
    states = {row[8] for row in bars_in(tmp / "py", 0, 700)}
    assert states <= {"SETTLED_BY_POLICY", "PROVISIONAL"}


async def test_the_newest_bars_are_provisional_in_both(
    world: tuple[Factory, Factory, str, Path],
) -> None:
    python, rust, _, _ = await both(world, payload(600, 700), lambda: Script())
    assert rust == python
    tmp = world[3]
    rust_bars, python_bars = bars_in(tmp / "rs", 600, 700), bars_in(tmp / "py", 600, 700)
    assert rust_bars == python_bars
    assert [b[8] for b in python_bars].count("PROVISIONAL") >= 1


async def test_a_window_the_provider_has_nothing_for_is_still_coverage(
    world: tuple[Factory, Factory, str, Path],
) -> None:
    python, rust, _, _ = await both(world, payload(0, 100), lambda: Script(empty_after=T0 - 1))
    assert rust == python
    assert python["ok"]["bars_written"] == 0 and python["ok"]["chunks_fetched"] == 1


async def test_a_rate_limit_is_waited_out_and_retried(
    world: tuple[Factory, Factory, str, Path],
) -> None:
    script = lambda: Script(replies={1: (429, {"Retry-After": "1"}, "[]")})  # noqa: E731
    python, rust, python_seen, rust_seen = await both(world, payload(0, 100), script)
    assert rust == python and "ok" in python
    assert len(python_seen) == len(rust_seen) == 2  # the 429, then the answer


async def test_a_server_error_that_never_clears_fails_the_same_way(
    world: tuple[Factory, Factory, str, Path],
) -> None:
    script = lambda: Script(replies={n: (500, {}, "[]") for n in range(1, 9)})  # noqa: E731
    python, rust, python_seen, rust_seen = await both(world, payload(0, 100), script)
    assert "error" in python and rust == python
    assert len(python_seen) == len(rust_seen) == 4  # four attempts, then the error


async def test_an_unknown_product_fails_without_a_retry(
    world: tuple[Factory, Factory, str, Path],
) -> None:
    script = lambda: Script(replies={1: (404, {}, "{}")})  # noqa: E731
    python, rust, python_seen, rust_seen = await both(world, payload(0, 100), script)
    assert "error" in python and rust == python
    assert len(python_seen) == len(rust_seen) == 1


async def test_a_second_run_fetches_nothing(world: tuple[Factory, Factory, str, Path]) -> None:
    python_factory, rust_factory, rust_schema, tmp = world
    for factory in (python_factory, rust_factory):
        await seed(factory, covered=[], gaps=[])
    python_server, python_url, _ = serve(Script())
    rust_server, rust_url, rust_seen = serve(Script())
    try:
        body = payload(0, 120)
        await run_python(python_factory, tmp / "py", body, python_url)
        first = await asyncio.to_thread(run_rust, rust_schema, tmp / "rs", body, rust_url)
        count = len(rust_seen)
        second = await asyncio.to_thread(run_rust, rust_schema, tmp / "rs", body, rust_url)
        python_second = await run_python(python_factory, tmp / "py", body, python_url)
    finally:
        python_server.shutdown()
        rust_server.shutdown()
    assert len(rust_seen) == count  # nothing was fetched again
    assert second == python_second and second["ok"]["chunks_fetched"] == 0
    assert first["ok"]["bars_written"] == 120


async def test_jobs_that_cannot_run_fail_with_pythons_words(
    world: tuple[Factory, Factory, str, Path],
) -> None:
    python_factory, _, rust_schema, tmp = world
    for factory in world[:2]:
        await seed(factory, covered=[], gaps=[])
    server, url, _ = serve(Script())
    try:
        # another provider: Python with no adapter registered for it
        other = payload(0, 10, provider_id="alpaca")
        with pytest.raises(ProviderError) as no_adapter:
            await execute_backfill_job(
                other,
                factory=python_factory,
                store=HistoricalBarStore(tmp / "py"),
                provider=None,
                now=NOW,
            )
        mine = await asyncio.to_thread(run_rust, rust_schema, tmp / "rs", other, url)
        assert mine["error"] == {"kind": "ProviderError", "message": str(no_adapter.value)}

        # an instrument that does not exist
        ghost = payload(0, 10, instrument_id=str(uuid.UUID(int=77)))
        client = httpx.AsyncClient(base_url=url)
        provider = CoinbaseExchangeProvider(client=client, clock_ns=lambda: CLOCK_NS)
        with pytest.raises(BackfillJobError) as missing:
            await execute_backfill_job(
                ghost,
                factory=python_factory,
                store=HistoricalBarStore(tmp / "py"),
                provider=provider,
                now=NOW,
            )
        await client.aclose()
        mine = await asyncio.to_thread(run_rust, rust_schema, tmp / "rs", ghost, url)
        assert mine["error"] == {"kind": "BackfillJobError", "message": str(missing.value)}
    finally:
        server.shutdown()
