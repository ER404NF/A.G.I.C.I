"""The Rust runtime pieces against their Python twins (ADR-0097, slice 2.7a).

The disk guard, the retry delay, the application's per-minute share and the raw artifact files are
compared on generated inputs. The shared rate budget is compared on the same database: one
scripted sequence of grants, refusals and blocks through ``SharedRateBudget`` in one throwaway
schema and through Rust in another; decisions must agree exactly and the waits within a second
(each side reads the database clock when it runs). Skipped without the compiled extension.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import random
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import trading_platform.db.models  # noqa: F401  (registers every table)
from trading_platform.core.config import Settings
from trading_platform.db.base import Base
from trading_platform.marketdata.disk import backfill_pause_reason, directory_size_bytes
from trading_platform.marketdata.lease import lease_key
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory
from trading_platform.marketdata.providers.limits import SOURCE_LIMITS
from trading_platform.marketdata.providers.retry import retry_provider_call
from trading_platform.marketdata.ratelimit import RequestPriority
from trading_platform.marketdata.raw_artifacts import RawArtifactStore, RawKind
from trading_platform.marketdata.shared_ratelimit import SharedRateBudget, per_minute_for

native = pytest.importorskip("agici_native")
Factory = async_sessionmaker[AsyncSession]


# -- disk guard -------------------------------------------------------------------------------
def test_the_directory_size_and_pause_reason_match_python(tmp_path: Path) -> None:
    rng = random.Random(1)
    for n in range(40):
        folder = tmp_path / f"a{n % 5}" / f"b{n % 3}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"f{n}.bin").write_bytes(
            bytes(rng.randrange(256) for _ in range(rng.randint(0, 900)))
        )
    assert native.runtime_directory_size(str(tmp_path)) == directory_size_bytes(tmp_path)
    assert native.runtime_directory_size(str(tmp_path / "missing")) == 0
    for gb in (1, 3, 50):
        assert native.runtime_pause_reason(str(tmp_path), gb) == backfill_pause_reason(tmp_path, gb)
    with pytest.raises(ValueError, match="positive"):
        native.runtime_pause_reason(str(tmp_path), 0)


def test_the_disk_wording_and_levels_match_python() -> None:
    from trading_platform.marketdata.disk import DiskReport

    rng = random.Random(5)
    gib = 1024**3
    for _ in range(2000):
        cap_gb = rng.choice([1, 3, 50, 500])
        used = rng.choice(
            [
                0,
                cap_gb * gib,
                cap_gb * gib - 1,
                int(cap_gb * gib * 0.85),
                rng.randint(0, 2 * cap_gb * gib),
            ]
        )
        report = DiskReport(used, cap_gb * gib)
        assert native.runtime_disk_report(used, cap_gb) == (report.describe(), report.level.value)


# -- retry ------------------------------------------------------------------------------------
def test_the_retry_delay_matches_python_over_a_grid() -> None:
    rng = random.Random(2)
    for _ in range(3000):
        attempt = rng.randint(1, 12)
        base = rng.choice([0.5, 1.0, 0.1, 2.0])
        cap = rng.choice([30.0, 5.0, 0.2])
        rate_limited = rng.random() < 0.5
        after = rng.choice([None, 0.0, 1.0, 7.5, 100.0, 29.9])
        slept: list[float] = []

        async def sleep(seconds: float, slept: list[float] = slept) -> None:
            slept.append(seconds)

        calls = {"n": 0}

        async def fail(
            calls: dict[str, int] = calls,
            rate_limited: bool = rate_limited,
            after: float | None = after,
        ) -> None:
            calls["n"] += 1
            raise ProviderError(
                "p",
                ProviderErrorCategory.RATE_LIMIT
                if rate_limited
                else ProviderErrorCategory.TRANSIENT,
                "x",
                retry_after_seconds=after,
            )

        with pytest.raises(ProviderError):
            asyncio.run(
                retry_provider_call(
                    "p",
                    fail,
                    max_attempts=attempt + 1,
                    base_delay_seconds=base,
                    max_delay_seconds=cap,
                    sleep=sleep,
                )
            )
        assert calls["n"] == attempt + 1
        for i, seconds in enumerate(slept, start=1):
            assert native.runtime_retry_delay(i, base, cap, rate_limited, after) == seconds


def test_the_per_minute_share_matches_python() -> None:
    for limit in list(range(1, 2500)) + [None]:
        assert native.runtime_per_minute(limit) == (
            None if limit is None else max(1, int(limit * 0.9 // 1))
        )
    for provider, limits in SOURCE_LIMITS.items():
        assert native.runtime_per_minute(limits.historical_requests_per_minute) == per_minute_for(
            provider
        )


def test_the_advisory_lock_key_is_the_same_in_both_languages() -> None:
    # two processes only share a window if both derive the same key from the name
    for name in ("rate_budget:coinbase_exchange", "rate_budget:alpaca", "x", "é"):
        assert native.runtime_lock_key(name) == lease_key(name)


# -- raw artifacts ----------------------------------------------------------------------------
def test_raw_artifacts_are_readable_across_languages(tmp_path: Path) -> None:
    rng = random.Random(3)
    day = datetime(2026, 11, 21, 23, 59, 59, tzinfo=UTC)
    python_store = RawArtifactStore(tmp_path / "py")
    for _ in range(60):
        body = bytes(rng.randrange(256) for _ in range(rng.choice([0, 1, 100, 5000, 70_000])))
        path, digest, raw_bytes, stored_bytes, created = native.runtime_raw_write(
            str(tmp_path / "rs"), "coinbase_exchange", "public_rest", day.isoformat(), body
        )
        python = python_store.write(
            kind=RawKind.REST_BARS,
            provider_id="coinbase_exchange",
            feed_id="public_rest",
            day=day,
            body=body,
        )
        assert (path, digest, raw_bytes) == (
            python.relative_path,
            python.content_sha256,
            python.raw_bytes,
        )
        assert digest == hashlib.sha256(body).hexdigest()
        # Python reads the Rust file (it hashes to what the manifest would say), and the reverse
        rust_store = RawArtifactStore(tmp_path / "rs")
        assert rust_store.matches(path, digest)
        assert gzip.decompress((tmp_path / "rs" / path).read_bytes()) == body
        # a repeat is no new file
        again = native.runtime_raw_write(
            str(tmp_path / "rs"), "coinbase_exchange", "public_rest", day.isoformat(), body
        )
        assert again[4] is False and again[3] == stored_bytes
        assert created in (True, False)
    assert not list((tmp_path / "rs").rglob(".tmp-*"))


def test_unusable_raw_names_are_refused_by_both(tmp_path: Path) -> None:
    day = datetime(2026, 11, 21, tzinfo=UTC)
    for provider in ("A", "a/b", "", "x" * 41, "a b"):
        with pytest.raises(ValueError, match="plain lower-case"):
            native.runtime_raw_write(str(tmp_path), provider, "f", day.isoformat(), b"x")
        with pytest.raises(Exception, match="plain lower-case"):
            RawArtifactStore(tmp_path).write(
                kind=RawKind.REST_BARS, provider_id=provider, feed_id="f", day=day, body=b"x"
            )
    assert not list(tmp_path.rglob("*.gz"))


# -- shared rate budget -----------------------------------------------------------------------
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
    return async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession), (admin, engine)


@pytest.fixture
async def schemas() -> AsyncIterator[tuple[Factory, str]]:
    try:
        Settings()
    except Exception:
        pytest.skip("no usable settings/secrets for a real PostgreSQL")
    names = [f"t_{uuid.uuid4().hex[:12]}" for _ in range(2)]
    created: list[tuple[str, Any]] = []
    try:
        python_factory, python_engines = await _schema(names[0])
        created.append((names[0], python_engines))
        _, rust_engines = await _schema(names[1])
        created.append((names[1], rust_engines))
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        await _drop(created)
        pytest.skip(f"PostgreSQL not reachable/usable: {type(exc).__name__}")
    try:
        yield python_factory, names[1]
    finally:
        await _drop(created)


async def _drop(created: list[tuple[str, Any]]) -> None:
    for name, (admin, engine) in created:
        await engine.dispose()
        async with admin.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{name}" CASCADE'))
        await admin.dispose()


def budget_script(seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    ops: list[dict[str, Any]] = []
    for _ in range(120):
        provider = rng.choice(["p_one", "p_two"])
        per_minute = {"p_one": 10, "p_two": 3}[provider]
        kind = rng.choice(
            ["try_acquire"] * 7 + ["note_rate_limited", "remaining", "acquire_invalid"]
        )
        op: dict[str, Any] = {"op": kind, "provider_id": provider, "per_minute": per_minute}
        if kind in ("try_acquire", "acquire_invalid"):
            op["cost"] = (
                rng.choice([1, 1, 1, 2, 3, 12]) if kind == "try_acquire" else rng.choice([0, 100])
            )
            op["priority"] = rng.randint(0, 3)
        if kind == "note_rate_limited":
            op["seconds"] = rng.choice([0, -1, 20, 5])
        ops.append(op)
    return ops


async def python_budget(factory: Factory, ops: list[dict[str, Any]]) -> list[Any]:
    results: list[Any] = []
    for op in ops:
        budget = SharedRateBudget(factory, op["provider_id"], op["per_minute"])
        kind = op["op"]
        if kind == "try_acquire":
            try:
                results.append(
                    await budget.try_acquire(op["cost"], priority=RequestPriority(op["priority"]))
                )
            except ValueError:
                results.append({"error": "ValueError"})
        elif kind == "acquire_invalid":
            try:
                await budget.acquire(op["cost"], priority=RequestPriority(op["priority"]))
                results.append(0.0)
            except ValueError:
                results.append({"error": "ValueError"})
        elif kind == "note_rate_limited":
            await budget.note_rate_limited(op["seconds"])
            results.append(None)
        else:
            results.append(await budget.remaining())
    return results


async def budget_rows(factory: Factory) -> dict[str, Any]:
    async with factory() as session:
        events = await session.execute(
            text("SELECT provider_id, cost FROM provider_rate_events ORDER BY event_id")
        )
        blocks = await session.execute(
            text("SELECT provider_id FROM provider_rate_blocks ORDER BY provider_id")
        )
    return {
        "events": [tuple(r) for r in events],
        "blocked": [r[0] for r in blocks],
    }


@pytest.mark.parametrize("seed", [1, 2, 3])
async def test_the_shared_budget_decides_like_python(
    schemas: tuple[Factory, str], seed: int
) -> None:
    python_factory, rust_schema = schemas
    ops = budget_script(seed)
    expected = await python_budget(python_factory, ops)
    got = json.loads(native.runtime_budget_run(rust_schema, json.dumps(ops)))
    assert len(got) == len(expected)
    for op, mine, theirs in zip(ops, got, expected, strict=True):
        if isinstance(theirs, float) and theirs > 0:
            assert isinstance(mine, float) and mine > 0 and abs(mine - theirs) < 1.0, op
        else:
            assert mine == theirs, op
    # the same rows exist on both sides, so a Python process would see the Rust grants as its own
    settings = Settings()
    engine = create_async_engine(
        settings.database.dsn, connect_args={"options": f"-c search_path={rust_schema},public"}
    )
    try:
        rust_rows = await budget_rows(async_sessionmaker(engine, class_=AsyncSession))
    finally:
        await engine.dispose()
    assert rust_rows == await budget_rows(python_factory)


async def test_python_and_rust_share_one_window_on_one_schema(schemas: tuple[Factory, str]) -> None:
    """The point of the shared budget: a grant by one language is used up for the other."""

    _, rust_schema = schemas
    settings = Settings()
    engine = create_async_engine(
        settings.database.dsn, connect_args={"options": f"-c search_path={rust_schema},public"}
    )
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    try:
        budget = SharedRateBudget(factory, "shared_p", 4)
        grants = [
            {
                "op": "try_acquire",
                "provider_id": "shared_p",
                "per_minute": 4,
                "cost": 1,
                "priority": 1,
            }
        ]
        # two from Python
        assert await budget.try_acquire(1, priority=RequestPriority.USER_BACKFILL) == 0.0
        assert await budget.try_acquire(1, priority=RequestPriority.USER_BACKFILL) == 0.0
        # Rust sees them and takes the rest (capacity 4; the P1 reserve rounds down to 0)
        first = json.loads(native.runtime_budget_run(rust_schema, json.dumps(grants)))[0]
        second = json.loads(native.runtime_budget_run(rust_schema, json.dumps(grants)))[0]
        third = json.loads(native.runtime_budget_run(rust_schema, json.dumps(grants)))[0]
        assert (first, second) == (0.0, 0.0)
        assert isinstance(third, float) and 0 < third <= 60
        # and Python now waits too
        assert await budget.try_acquire(1, priority=RequestPriority.USER_BACKFILL) > 0
        # one process's 429 blocks the other
        json.loads(
            native.runtime_budget_run(
                rust_schema,
                json.dumps(
                    [
                        {
                            "op": "note_rate_limited",
                            "provider_id": "other_p",
                            "per_minute": 4,
                            "seconds": 30,
                        }
                    ]
                ),
            )
        )
        other = SharedRateBudget(factory, "other_p", 4)
        assert await other.try_acquire(1, priority=RequestPriority.USER_BACKFILL) > 20
    finally:
        await engine.dispose()


async def test_each_priority_gets_the_same_number_of_slots_as_in_python(
    schemas: tuple[Factory, str],
) -> None:
    """The reserves decide who may use the last slots; count grants per priority."""

    python_factory, rust_schema = schemas
    ops: list[dict[str, Any]] = []
    for per_minute in (10, 20, 100):
        for priority in range(4):
            provider = f"cap{per_minute}_p{priority}"
            ops += [
                {
                    "op": "try_acquire",
                    "provider_id": provider,
                    "per_minute": per_minute,
                    "cost": 1,
                    "priority": priority,
                }
                for _ in range(per_minute + 2)
            ]
    expected = await python_budget(python_factory, ops)
    got = json.loads(native.runtime_budget_run(rust_schema, json.dumps(ops)))
    granted = lambda answers: [a == 0.0 for a in answers]  # noqa: E731
    assert granted(got) == granted(expected)
    assert sum(granted(expected)) == sum(  # the reserves really bite: fewer grants below P0
        per_minute - per_minute * [0, 5, 15, 30][p] // 100
        for per_minute in (10, 20, 100)
        for p in range(4)
    )
