"""The Rust market-data metadata writes against the Python repository, on one database (ADR-0096).

One scripted sequence of operations runs through ``marketdata/repository.py`` in one throwaway
schema and through the Rust crate (via ``agici_native.marketdb_run``) in another. The answers of
every call and the rows that result must be identical (ids and server timestamps excluded), errors
included. Skipped without the extension or without a reachable PostgreSQL.
"""

from __future__ import annotations

import asyncio
import json
import random
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import trading_platform.db.models  # noqa: F401  (registers every table)
from trading_platform.core.config import Settings
from trading_platform.db.base import Base
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import Instrument
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.enums import (
    AdjustmentMode,
    GapReason,
    GapStatus,
    MarketDataQuality,
)
from trading_platform.marketdata.parquet_store import FileManifestEntry, market_data_build_id

native = pytest.importorskip("agici_native")

Factory = async_sessionmaker[AsyncSession]
T0 = datetime(2026, 9, 21, 12, 0, tzinfo=UTC)
INSTRUMENTS = [uuid.UUID(int=n * 7919 + 4242) for n in range(1, 4)]
TABLES = {
    "market_data_files": (
        "file_id, created_at",
        "file_path",
    ),
    "market_data_coverage": (
        "",
        "instrument_id, provider_id, feed_id, data_kind, timeframe_seconds, "
        "adjustment_mode, coverage_start_ns",
    ),
    "market_data_gaps": ("", "gap_id"),
    "market_data_raw_artifacts": ("artifact_id", "relative_path"),
    "market_data_ingest_runs": ("ingest_run_id", "started_at, requested_start_ns, provider_id"),
}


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
        for instrument_id in INSTRUMENTS:
            session.add(
                Instrument(
                    instrument_id=instrument_id,
                    instrument_type=InstrumentType.EQUITY_COMMON.value,
                    display_symbol=f"S{instrument_id.int % 1000}",
                    display_name="Test",
                    lifecycle_status=LifecycleStatus.ACTIVE.value,
                    classification_source="test",
                    classification_confidence=Decimal("1"),
                )
            )
        await session.commit()
    return factory, (admin, engine)


@pytest.fixture
async def schemas() -> AsyncIterator[tuple[Factory, Factory, str]]:
    try:
        Settings()
    except Exception:
        pytest.skip("no usable settings/secrets for a real PostgreSQL")
    python_name = f"t_{uuid.uuid4().hex[:12]}"
    rust_name = f"t_{uuid.uuid4().hex[:12]}"
    created: list[Any] = []
    try:
        python_factory, python_engines = await _schema(python_name)
        created.append((python_name, python_engines))
        rust_factory, rust_engines = await _schema(rust_name)
        created.append((rust_name, rust_engines))
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        for name, (admin, engine) in created:
            await engine.dispose()
            async with admin.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA "{name}" CASCADE'))
            await admin.dispose()
        pytest.skip(f"PostgreSQL not reachable/usable: {type(exc).__name__}")
    try:
        yield python_factory, rust_factory, rust_name
    finally:
        for name, (admin, engine) in created:
            await engine.dispose()
            async with admin.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA "{name}" CASCADE'))
            await admin.dispose()


def iso(moment: datetime) -> str:
    return moment.isoformat()


def script(seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    ops: list[dict[str, Any]] = []
    runs: list[int] = []
    gap_ids = [uuid.UUID(int=0xA000 + n) for n in range(6)]
    files = [
        {
            "data_kind": "bars",
            "provider_id": "coinbase_exchange",
            "feed_id": "public_rest",
            "timeframe_seconds": rng.choice([60, 300]),
            "partition_path": f"provider=p/year=2026/month=0{n % 9 + 1}",
            "file_path": f"provider=p/year=2026/part-{n:04d}.parquet",
            "content_sha256": f"{n:064x}",
            "row_count": rng.randint(1, 5000),
            "min_event_ns": 10 + n,
            "max_event_ns": 10 + n + rng.randint(0, 1000),
            "schema_version": 1,
        }
        for n in range(8)
    ]
    for step in range(220):
        kind = rng.choice(
            [
                "register_files",
                "extend_coverage",
                "extend_coverage",
                "extend_coverage",
                "coverage_intervals",
                "open_gaps",
                "set_gap_status",
                "register_raw_artifact",
                "run",
            ]
        )
        series = {
            "instrument_id": str(rng.choice(INSTRUMENTS)),
            "provider_id": rng.choice(["coinbase_exchange", "alpaca"]),
            "feed_id": rng.choice(["public_rest", "iex"]),
            "data_kind": "bars",
            "timeframe_seconds": rng.choice([60, 300, None]),
            "adjustment_mode": rng.choice(["RAW", "SPLIT_ADJUSTED", None]),
        }
        now = T0 + timedelta(seconds=step)
        if kind == "register_files":
            picked = rng.sample(files, rng.randint(1, 3))
            if rng.random() < 0.15:  # the same path with a different hash is a conflict
                picked = [
                    dict(picked[0], content_sha256=f"{rng.randint(1, 10**9):064x}"),
                    *picked[1:],
                ]
            ops.append(
                {"op": "register_files", "entries": picked, "build_id": f"mdb_{rng.randint(1, 3)}"}
            )
        elif kind == "extend_coverage":
            start = rng.randint(0, 40) * 60 * 10**9
            length = rng.choice([0, 1, 5, 30, 90]) * 60 * 10**9  # 0 is an empty range: an error
            ops.append(
                {
                    "op": "extend_coverage",
                    **series,
                    "start_ns": start,
                    "end_ns": start + length,
                    "quality": rng.choice(list(MarketDataQuality)).value,
                    "verified_at": iso(now),
                }
            )
        elif kind == "coverage_intervals":
            ops.append({"op": "coverage_intervals", **series})
        elif kind == "open_gaps":
            ops.append(
                {
                    "op": "open_gaps",
                    **{
                        k: series[k]
                        for k in ("instrument_id", "provider_id", "feed_id", "data_kind")
                    },
                }
            )
        elif kind == "set_gap_status":
            gap = rng.choice(gap_ids + [uuid.UUID(int=0xDEAD)])  # the last one does not exist
            ops.append(
                {
                    "op": "set_gap_status",
                    "gap_id": str(gap),
                    "status": rng.choice([s.value for s in GapStatus]),
                    "now": iso(now),
                    "reason": rng.choice(
                        [None, GapReason.SOURCE_MISSING.value, GapReason.UNKNOWN.value]
                    ),
                }
            )
        elif kind == "register_raw_artifact":
            n = rng.randint(0, 6)
            ops.append(
                {
                    "op": "register_raw_artifact",
                    "kind": "REST_BARS",
                    "provider_id": "coinbase_exchange",
                    "feed_id": "public_rest",
                    "instrument_id": str(INSTRUMENTS[0]) if n % 2 else None,
                    "timeframe_seconds": 60 if n % 2 else None,
                    "window_start_ns": 100 if n % 3 else None,
                    "window_end_ns": 200 if n % 3 else None,
                    "relative_path": f"raw/{n}.json.zst",
                    "content_sha256": f"{n + 100:064x}",
                    "raw_bytes": 1000 + n,
                    "stored_bytes": 300 + n,
                    "request": {"granularity": 60, "n": n, "text": "é "},
                    "http_status": rng.choice([200, None]),
                    "created_at": iso(now),
                }
            )
        else:
            if runs and rng.random() < 0.6:
                run = rng.choice(runs)
                long_error = "x" * rng.choice([5, 499, 500, 501, 900])
                ops.append(
                    {
                        "op": "finish_ingest_run",
                        "run_ref": run,
                        "now": iso(now),
                        "ok": rng.random() < 0.5,
                        "request_count": rng.randint(0, 9),
                        "row_count": rng.randint(0, 99),
                        "warning_count": rng.randint(0, 3),
                        "error_summary": rng.choice([None, "", long_error]),
                    }
                )
            else:
                runs.append(len(ops))
                ops.append(
                    {
                        "op": "start_ingest_run",
                        "provider_id": "coinbase_exchange",
                        "feed_id": rng.choice(["public_rest", None]),
                        "data_kind": "bars",
                        "instrument_id": rng.choice([str(INSTRUMENTS[1]), None]),
                        "requested_start_ns": rng.choice([None, rng.randint(0, 10**6)]),
                        "requested_end_ns": None,
                        "normalization_version": "1",
                        "now": iso(now),
                    }
                )
    return ops


async def seed_gaps(factory: Factory) -> None:
    async with factory() as session:
        for n in range(6):
            await session.execute(
                text(
                    "INSERT INTO market_data_gaps (gap_id, instrument_id, provider_id, feed_id, "
                    "data_kind, timeframe_seconds, start_ns, end_ns, reason, status, detected_at, "
                    "details) VALUES (:g, :i, 'coinbase_exchange', 'public_rest', 'bars', 60, :s, "
                    ":e, 'UNKNOWN', :st, :d, '{}')"
                ),
                {
                    "g": uuid.UUID(int=0xA000 + n),
                    "i": INSTRUMENTS[n % 3],
                    "s": n * 1000,
                    "e": n * 1000 + 500,
                    "st": ["OPEN", "OPEN", "REPAIRING", "OPEN", "WAITING_PROVIDER_WINDOW", "OPEN"][
                        n
                    ],
                    "d": T0,
                },
            )
        await session.commit()


async def python_run(factory: Factory, ops: list[dict[str, Any]]) -> list[Any]:
    results: list[Any] = []
    for op in ops:
        async with factory() as session:
            try:
                answer = await python_step(session, op, results)
                await session.commit()
            except ValueError:
                await session.rollback()
                answer = {"error": "ValueError"}
            except LookupError:
                await session.rollback()
                answer = {"error": "LookupError"}
            except repo.ManifestConflictError:
                await session.rollback()
                answer = {"error": "ManifestConflictError"}
        results.append(answer)
    return results


def _series(op: dict[str, Any]) -> dict[str, Any]:
    return {
        "instrument_id": uuid.UUID(op["instrument_id"]),
        "provider_id": op["provider_id"],
        "feed_id": op["feed_id"],
        "data_kind": op["data_kind"],
        "timeframe_seconds": op["timeframe_seconds"],
        "adjustment_mode": op["adjustment_mode"],
    }


async def python_step(session: AsyncSession, op: dict[str, Any], results: list[Any]) -> Any:
    name = op["op"]
    if name == "register_files":
        entries = [FileManifestEntry(**e) for e in op["entries"]]
        return await repo.register_files(session, entries, build_id=op["build_id"])
    if name == "extend_coverage":
        merged = await repo.extend_coverage(
            session,
            **_series(op),
            start_ns=op["start_ns"],
            end_ns=op["end_ns"],
            quality=MarketDataQuality(op["quality"]),
            verified_at=datetime.fromisoformat(op["verified_at"]),
        )
        return list(merged)
    if name == "coverage_intervals":
        return [list(p) for p in await repo.coverage_intervals(session, **_series(op))]
    if name == "open_gaps":
        gaps = await repo.open_gaps(
            session,
            instrument_id=uuid.UUID(op["instrument_id"]),
            provider_id=op["provider_id"],
            feed_id=op["feed_id"],
            data_kind=op["data_kind"],
        )
        return [
            {
                "gap_id": str(g.gap_id),
                "timeframe_seconds": g.timeframe_seconds,
                "start_ns": g.start_ns,
                "end_ns": g.end_ns,
                "reason": g.reason,
                "status": g.status,
            }
            for g in gaps
        ]
    if name == "set_gap_status":
        await repo.set_gap_status(
            session,
            uuid.UUID(op["gap_id"]),
            GapStatus(op["status"]),
            now=datetime.fromisoformat(op["now"]),
            reason=None if op["reason"] is None else GapReason(op["reason"]),
        )
        return None
    if name == "register_raw_artifact":
        written = SimpleNamespace(
            relative_path=op["relative_path"],
            content_sha256=op["content_sha256"],
            raw_bytes=op["raw_bytes"],
            stored_bytes=op["stored_bytes"],
        )
        return await repo.register_raw_artifact(
            session,
            kind=op["kind"],
            provider_id=op["provider_id"],
            feed_id=op["feed_id"],
            instrument_id=None if op["instrument_id"] is None else uuid.UUID(op["instrument_id"]),
            timeframe_seconds=op["timeframe_seconds"],
            window_start_ns=op["window_start_ns"],
            window_end_ns=op["window_end_ns"],
            written=written,
            request=op["request"],
            http_status=op["http_status"],
            created_at=datetime.fromisoformat(op["created_at"]),
        )
    if name == "start_ingest_run":
        run_id = await repo.start_ingest_run(
            session,
            provider_id=op["provider_id"],
            feed_id=op["feed_id"],
            data_kind=op["data_kind"],
            instrument_id=None if op["instrument_id"] is None else uuid.UUID(op["instrument_id"]),
            requested_start_ns=op["requested_start_ns"],
            requested_end_ns=op["requested_end_ns"],
            normalization_version=op["normalization_version"],
            now=datetime.fromisoformat(op["now"]),
        )
        return str(run_id)
    if name == "finish_ingest_run":
        await repo.finish_ingest_run(
            session,
            uuid.UUID(results[op["run_ref"]]),
            now=datetime.fromisoformat(op["now"]),
            ok=op["ok"],
            request_count=op["request_count"],
            row_count=op["row_count"],
            warning_count=op["warning_count"],
            error_summary=op["error_summary"],
        )
        return None
    raise AssertionError(name)


def shape(results: list[Any], ops: list[dict[str, Any]]) -> list[Any]:
    """Run ids differ by design; everything else is compared exactly."""
    return [
        "run" if op["op"] == "start_ingest_run" and not isinstance(r, dict) else r
        for op, r in zip(ops, results, strict=True)
    ]


async def dump(factory: Factory) -> dict[str, list[dict[str, Any]]]:
    tables: dict[str, list[dict[str, Any]]] = {}
    async with factory() as session:
        for table, (excluded, order) in TABLES.items():
            result = await session.execute(text(f"SELECT * FROM {table} ORDER BY {order}"))  # noqa: S608 - fixed table list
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


@pytest.mark.parametrize("seed", [1, 2, 3, 4])
async def test_rust_and_python_write_the_same_rows(
    schemas: tuple[Factory, Factory, str], seed: int
) -> None:
    python_factory, rust_factory, rust_schema = schemas
    await seed_gaps(python_factory)
    await seed_gaps(rust_factory)
    ops = script(seed)

    python_results = await python_run(python_factory, ops)
    rust_results = json.loads(native.marketdb_run(rust_schema, json.dumps(ops)))

    assert shape(rust_results, ops) == shape(python_results, ops)
    assert await dump(rust_factory) == await dump(python_factory)
    # the script reached every interesting branch, or this test proves less than it says
    errors = {r["error"] for r in python_results if isinstance(r, dict)}
    assert {"ManifestConflictError", "ValueError", "LookupError"} <= errors or seed != 1


def test_the_build_id_matches_python() -> None:
    rng = random.Random(9)
    for _ in range(200):
        hashes = [f"{rng.randint(0, 10**6):064x}" for _ in range(rng.randint(0, 4))]
        expected = market_data_build_id(
            provider_id="p",
            feed_id="f",
            file_hashes=hashes,
            normalization_version="1",
            adjustment_mode=AdjustmentMode.RAW,
            aggregation_version="1",
            revision_policy="highest-revision",
        )
        assert (
            native.marketdb_build_id("p", "f", hashes, "1", "RAW", "1", "highest-revision")
            == expected
        )
