"""ADR-0097, slice 2.7c: a Coinbase backfill belongs to the Rust worker, every other to Python.

Three things are proved. The two implementations name the same owned jobs (the Python constant and
the Rust one are parsed and compared). The Python queue neither claims nor recovers a Coinbase
backfill, but still claims a backfill for another provider, or one with no provider at all (so
every job has exactly one owner). And a REAL Rust worker process runs a Coinbase backfill end to
end, against a scripted local server, while a backfill for another provider is left queued for
Python. Skipped without the binary or a database.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.differential.test_backfill_job_native import INSTRUMENT, NS, T0, Script, payload, serve
from tests.integration.test_rust_worker_process_postgres import (
    REPO_ROOT,
    RustProcess,
    _enqueue,
    _job,
    _search_path,
    rust_worker,  # noqa: F401  (a fixture)
)
from tests.integration.test_worker_process_postgres import _wait_for_status
from trading_platform.db.models.job import Job
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import Instrument
from trading_platform.jobs.repository import RUST_OWNED_JOBS, JobRepository
from trading_platform.marketdata.db_models import MarketDataCoverage, MarketDataFile

Factory = async_sessionmaker[AsyncSession]
BACKFILL = "market_data.backfill"
NOW = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


def test_the_python_and_rust_lists_of_owned_jobs_are_the_same() -> None:
    source = (REPO_ROOT / "crates" / "agici-jobs" / "src" / "model.rs").read_text(encoding="utf-8")
    block = re.search(r"PAYLOAD_RULES: \[[^\]]*\] =\s*\[(.*?)\];", source, re.S)
    assert block is not None, "PAYLOAD_RULES was not found in model.rs"
    rust = tuple(re.findall(r'\(\s*"([^"]+)",\s*"([^"]+)",\s*"([^"]+)"\s*\)', block.group(1)))
    assert rust == RUST_OWNED_JOBS


async def _insert(factory: Factory, payload: dict[str, Any]) -> uuid.UUID:
    job_id = uuid.uuid4()
    async with factory() as session:
        await session.execute(
            text(
                "INSERT INTO jobs (id, job_type, status, priority, payload, attempt_count, "
                "max_attempts, available_at) VALUES "
                "(:i, :t, 'queued', 100, CAST(:p AS jsonb), 0, 3, :n)"
            ),
            {"i": job_id, "t": BACKFILL, "p": __import__("json").dumps(payload), "n": NOW},
        )
        await session.commit()
    return job_id


async def test_python_leaves_a_coinbase_backfill_alone_but_takes_every_other(
    factory: Factory,
) -> None:
    coinbase = await _insert(factory, payload(0, 1))
    others = [
        await _insert(factory, {"provider_id": "alpaca"}),
        await _insert(factory, {"instrument_id": "no-provider"}),
        await _insert(factory, {"provider_id": 7}),
        await _insert(factory, {"provider_id": "coinbase_exchange"}),
        await _insert(factory, payload(0, 1, feed_id=7)),
        await _insert(factory, payload(0, 1, timeframe_seconds=" 60")),
        await _insert(factory, payload(0, 1, instrument_id="{" + str(INSTRUMENT) + "}")),
    ]
    claimed: list[uuid.UUID] = []
    for _ in range(len(others) + 2):
        async with factory() as session:
            job = await JobRepository(session).claim_next(
                worker_id="python", now=NOW, lease_seconds=60
            )
            await session.commit()
            if job is not None:
                claimed.append(job.id)
    assert sorted(claimed) == sorted(others), "Python claims all but the Coinbase one"
    async with factory() as session:
        assert (await session.get(Job, coinbase)).status == "queued"  # type: ignore[union-attr]


async def test_python_does_not_recover_a_running_coinbase_backfill(factory: Factory) -> None:
    coinbase = await _insert(factory, payload(0, 1))
    other = await _insert(factory, {"provider_id": "alpaca"})
    malformed_coinbase = await _insert(factory, {"provider_id": "coinbase_exchange"})
    async with factory() as session:
        await session.execute(
            text(
                "UPDATE jobs SET status = 'running', lease_owner = 'dead', "
                "lease_expires_at = :e, attempt_count = 1"
            ),
            {"e": NOW},
        )
        await session.commit()
    async with factory() as session:
        requeued, failed = await JobRepository(session).recover_expired_leases(
            now=NOW + timedelta(seconds=61), retry_safe_job_types={BACKFILL}
        )
        await session.commit()
    assert (requeued, failed) == (2, 0)
    async with factory() as session:
        assert (await session.get(Job, other)).status == "queued"  # type: ignore[union-attr]
        untouched = await session.get(Job, coinbase)
        assert untouched is not None and untouched.status == "running"
        assert untouched.lease_owner == "dead"
        malformed = await session.get(Job, malformed_coinbase)
        assert malformed is not None and malformed.status == "queued"


async def test_a_real_rust_worker_runs_a_coinbase_backfill_and_leaves_alpaca_alone(
    factory: Factory,
    rust_worker: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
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
    coinbase = await _enqueue(factory, BACKFILL, payload(0, 120))
    alpaca = await _enqueue(factory, BACKFILL, payload(0, 120, provider_id="alpaca"))

    server, url, seen = serve(Script())
    process = RustProcess(
        rust_worker,
        await _search_path(factory),
        AGICI_COINBASE_BASE_URL=url,
        DATA_ROOT=str(tmp_path / "data"),
    )
    try:
        if not await _wait_for_status(factory, coinbase, "succeeded"):
            process.kill()
            pytest.fail(f"the Rust worker never finished the backfill:\n{process.output()[-3000:]}")
        await asyncio.sleep(1.0)  # time for it to (wrongly) take the other one, if it were going to
        assert process.stop() == 0
    finally:
        process.cleanup()
        server.shutdown()

    done = await _job(factory, coinbase)
    assert done.result is not None
    assert done.result["bars_written"] == 120 and done.result["gaps_resolved"] == 0
    assert done.result["notes"] == [] and done.result["paused_reason"] is None
    assert len(seen) == 1
    assert (await _job(factory, alpaca)).status == "queued", (
        "another provider's backfill is Python's"
    )
    async with factory() as session:
        files = (
            await session.execute(select(func.count()).select_from(MarketDataFile))
        ).scalar_one()
        coverage = (await session.execute(select(MarketDataCoverage))).scalars().all()
    assert files >= 1
    assert [(c.coverage_start_ns, c.coverage_end_ns) for c in coverage] == [
        (T0 * NS, (T0 + 120 * 60) * NS)
    ]
    assert list((tmp_path / "data" / "parquet" / "market_data" / "bars").rglob("part-*.parquet"))
    assert list((tmp_path / "data" / "raw" / "market_data").rglob("*.json.gz"))
