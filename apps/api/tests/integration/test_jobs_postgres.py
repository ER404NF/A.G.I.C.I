"""M1.15 / M1.44 / M1.40 against a real PostgreSQL.

These need a reachable database, so they **skip** (never fail) when none
is available — e.g. a fresh checkout without ``secrets/`` — keeping the
rest of the suite DB-free. When one is (local PostgreSQL, or CI's
service container), each test gets its own throwaway schema
(``search_path``) with the real ORM tables created in it and dropped
afterwards, so nothing here touches real application data and tests
cannot claim each other's (or a developer's) jobs.

M1.44's required cases: one job / two workers -> exactly one claims it;
two jobs / two workers -> distinct jobs; a leased job is hidden until
its lease expires; an expired retry-safe lease is requeued once; the
same ``(job_type, idempotency_key)`` twice -> one logical job.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.core.clock import FrozenClock, SystemClock
from trading_platform.db.models.job import Job
from trading_platform.jobs.handlers import HANDLERS, HandlerSpec, JobContext
from trading_platform.jobs.queue import PostgresJobQueue
from trading_platform.jobs.repository import (
    LEASE_EXPIRED_CODE,
    LEASE_EXPIRED_UNSAFE_CODE,
    JobRepository,
)
from trading_platform.jobs.worker import (
    HANDLER_ERROR_CODE,
    INTERRUPTED_CODE,
    UNKNOWN_JOB_TYPE_CODE,
    Worker,
    WorkerConfig,
)

T0 = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
Factory = async_sessionmaker[AsyncSession]


async def _enqueue(
    factory: Factory, clock: FrozenClock | SystemClock, job_type: str = "t.job", **kwargs: Any
) -> uuid.UUID:
    async with factory() as session:
        job, _ = await PostgresJobQueue(session, clock).enqueue(
            job_type, {"message": "m"}, **kwargs
        )
        await session.commit()
        return job.id


async def _row(factory: Factory, job_id: uuid.UUID) -> Job:
    async with factory() as session:
        job = (await session.execute(select(Job).where(Job.id == job_id))).scalar_one()
        return job


# --- M1.44 -----------------------------------------------------------------


async def test_one_job_two_workers_exactly_one_claims_it(factory: Factory) -> None:
    clock = FrozenClock(T0)
    job_id = await _enqueue(factory, clock)

    async with factory() as session_a, factory() as session_b:
        first = await JobRepository(session_a).claim_next(
            worker_id="A", now=clock.now(), lease_seconds=60
        )
        # A's row lock is still held (uncommitted): B must *skip* it, not wait.
        second = await asyncio.wait_for(
            JobRepository(session_b).claim_next(worker_id="B", now=clock.now(), lease_seconds=60),
            timeout=5,
        )
        await session_a.commit()

    assert first is not None and first.id == job_id
    assert second is None
    job = await _row(factory, job_id)
    assert (job.status, job.lease_owner, job.attempt_count) == ("running", "A", 1)


async def test_two_jobs_two_workers_claim_distinct_jobs(factory: Factory) -> None:
    clock = FrozenClock(T0)
    ids = {await _enqueue(factory, clock), await _enqueue(factory, clock)}

    async with factory() as session_a, factory() as session_b:
        a = await JobRepository(session_a).claim_next(
            worker_id="A", now=clock.now(), lease_seconds=60
        )
        b = await JobRepository(session_b).claim_next(
            worker_id="B", now=clock.now(), lease_seconds=60
        )
        await session_a.commit()
        await session_b.commit()

    assert a is not None and b is not None
    assert {a.id, b.id} == ids


async def test_truly_concurrent_claims_never_double_lease(factory: Factory) -> None:
    clock = FrozenClock(T0)
    for _ in range(3):
        await _enqueue(factory, clock)

    async def claim(worker_id: str) -> uuid.UUID | None:
        async with factory() as session:
            job = await JobRepository(session).claim_next(
                worker_id=worker_id, now=clock.now(), lease_seconds=60
            )
            await session.commit()
            return job.id if job else None

    results = await asyncio.gather(*(claim(f"w{i}") for i in range(8)))
    claimed = [r for r in results if r is not None]
    assert len(claimed) == 3
    assert len(set(claimed)) == 3  # no job leased twice


async def test_a_leased_job_is_hidden_until_the_lease_expires_then_requeued_once(
    factory: Factory,
) -> None:
    clock = FrozenClock(T0)
    job_id = await _enqueue(factory, clock)
    async with factory() as session:
        await JobRepository(session).claim_next(worker_id="A", now=clock.now(), lease_seconds=60)
        await session.commit()

    async with factory() as session:  # hidden while leased
        assert (
            await JobRepository(session).claim_next(
                worker_id="B", now=clock.now(), lease_seconds=60
            )
            is None
        )

    async def recover() -> tuple[int, int]:
        async with factory() as session:
            outcome = await JobRepository(session).recover_expired_leases(
                now=clock.now(), retry_safe_job_types={"t.job"}
            )
            await session.commit()
            return outcome

    assert await recover() == (0, 0)  # lease still valid
    clock.advance(timedelta(seconds=61))
    assert await recover() == (1, 0)  # expired + retry-safe -> requeued...
    assert await recover() == (0, 0)  # ...exactly once
    job = await _row(factory, job_id)
    assert (job.status, job.lease_owner, job.lease_expires_at) == ("queued", None, None)

    async with factory() as session:
        again = await JobRepository(session).claim_next(
            worker_id="B", now=clock.now(), lease_seconds=60
        )
        await session.commit()
    assert again is not None and again.attempt_count == 2


async def test_same_type_and_idempotency_key_is_one_logical_job(factory: Factory) -> None:
    clock = FrozenClock(T0)
    async with factory() as session:
        queue = PostgresJobQueue(session, clock)
        first, created_first = await queue.enqueue("t.job", {}, idempotency_key="k1")
        await session.commit()
    async with factory() as session:
        second, created_second = await PostgresJobQueue(session, clock).enqueue(
            "t.job", {}, idempotency_key="k1"
        )
        await session.commit()
    assert (created_first, created_second) == (True, False)
    assert first.id == second.id

    # A different type, or no key at all, is a different logical job.
    await _enqueue(factory, clock, "t.other", idempotency_key="k1")
    await _enqueue(factory, clock)
    await _enqueue(factory, clock)
    async with factory() as session:
        assert (await session.execute(select(func.count()).select_from(Job))).scalar_one() == 4


async def test_concurrent_submissions_of_one_key_race_to_a_single_row(factory: Factory) -> None:
    clock = FrozenClock(T0)

    async def submit() -> tuple[uuid.UUID, bool]:
        async with factory() as session:
            job, created = await PostgresJobQueue(session, clock).enqueue(
                "t.job", {}, idempotency_key="race"
            )
            await session.commit()
            return job.id, created

    results = await asyncio.gather(*(submit() for _ in range(6)))
    assert len({job_id for job_id, _ in results}) == 1
    assert sum(1 for _, created in results if created) == 1


# --- repository semantics ----------------------------------------------------


async def test_priority_order_then_fifo_and_future_jobs_are_not_claimable(factory: Factory) -> None:
    clock = FrozenClock(T0)
    low = await _enqueue(factory, clock, priority=200)
    high = await _enqueue(factory, clock, priority=10)
    await _enqueue(factory, clock, available_at=T0 + timedelta(hours=1))

    claimed = []
    for _ in range(3):
        async with factory() as session:
            job = await JobRepository(session).claim_next(
                worker_id="A", now=clock.now(), lease_seconds=60
            )
            await session.commit()
            claimed.append(job.id if job else None)
    assert claimed == [high, low, None]


async def test_cancel_only_works_before_the_job_starts(factory: Factory) -> None:
    clock = FrozenClock(T0)
    queued = await _enqueue(factory, clock)
    running = await _enqueue(factory, clock)
    async with factory() as session:
        await JobRepository(session).claim_next(worker_id="A", now=clock.now(), lease_seconds=60)
        await session.commit()  # claims `queued` first (FIFO) -> it is now running
    async with factory() as session:
        queue = PostgresJobQueue(session, clock)
        assert await queue.cancel(queued) is False  # already running
        assert await queue.cancel(running) is True
        assert await queue.cancel(running) is False  # already cancelled
        await session.commit()
        got = await queue.get(running)
        assert got is not None and got.status == "cancelled" and got.finished_at == T0
        assert await queue.get(uuid.uuid4()) is None


async def test_workers_that_lost_their_lease_cannot_overwrite_the_outcome(
    factory: Factory,
) -> None:
    clock = FrozenClock(T0)
    job_id = await _enqueue(factory, clock)
    async with factory() as session:
        await JobRepository(session).claim_next(worker_id="A", now=clock.now(), lease_seconds=60)
        await session.commit()
    clock.advance(timedelta(seconds=61))
    async with factory() as session:
        await JobRepository(session).recover_expired_leases(
            now=clock.now(), retry_safe_job_types={"t.job"}
        )
        await JobRepository(session).claim_next(worker_id="B", now=clock.now(), lease_seconds=60)
        await session.commit()

    async with factory() as session:
        repo = JobRepository(session)
        stale_complete = await repo.complete(
            job_id, worker_id="A", result={"x": 1}, now=clock.now()
        )
        stale_renew = await repo.renew_lease(
            job_id, worker_id="A", lease_expires_at=clock.now() + timedelta(hours=1)
        )
        stale_fail = await repo.fail_or_retry(
            job_id,
            worker_id="A",
            error_code="X",
            error_message="x",
            now=clock.now(),
            retry_at=None,
        )
        await session.commit()
    assert (stale_complete, stale_renew, stale_fail) == (False, False, False)
    job = await _row(factory, job_id)
    assert (job.status, job.lease_owner, job.result) == ("running", "B", None)


async def test_expired_lease_fails_closed_unless_retry_safe_with_attempts_left(
    factory: Factory,
) -> None:
    clock = FrozenClock(T0)
    unsafe = await _enqueue(factory, clock, "t.unsafe")
    exhausted = await _enqueue(factory, clock, "t.job", max_attempts=1)
    for _ in range(2):
        async with factory() as session:
            await JobRepository(session).claim_next(
                worker_id="A", now=clock.now(), lease_seconds=60
            )
            await session.commit()
    clock.advance(timedelta(seconds=61))
    async with factory() as session:
        outcome = await JobRepository(session).recover_expired_leases(
            now=clock.now(), retry_safe_job_types={"t.job"}
        )
        await session.commit()

    assert outcome == (0, 2)
    unsafe_job, exhausted_job = await _row(factory, unsafe), await _row(factory, exhausted)
    assert (unsafe_job.status, unsafe_job.error_code) == ("failed", LEASE_EXPIRED_UNSAFE_CODE)
    assert (exhausted_job.status, exhausted_job.error_code) == ("failed", LEASE_EXPIRED_CODE)


async def test_enqueue_rejects_a_non_positive_attempt_budget(factory: Factory) -> None:
    async with factory() as session:
        with pytest.raises(ValueError, match="max_attempts"):
            await PostgresJobQueue(session, FrozenClock(T0)).enqueue("t.job", {}, max_attempts=0)


# --- worker ----------------------------------------------------------------


def _worker(
    factory: Factory,
    clock: FrozenClock | SystemClock,
    handlers: dict[str, HandlerSpec] | None = None,
    **config: float,
) -> Worker:
    return Worker(
        session_factory=factory,
        clock=clock,
        handlers=handlers if handlers is not None else HANDLERS,
        config=WorkerConfig(**config) if config else WorkerConfig(),
        worker_id="test-worker",
    )


async def test_self_test_job_round_trips_through_the_worker(factory: Factory) -> None:
    clock = FrozenClock(T0)
    job_id = await _enqueue(factory, clock, "system.self_test")

    assert await _worker(factory, clock).run_once() is True

    job = await _row(factory, job_id)
    assert job.status == "succeeded"
    assert job.result == {"echo": "m", "worker_id": "test-worker"}
    assert (job.attempt_count, job.lease_owner, job.lease_expires_at) == (1, None, None)
    assert job.started_at == job.finished_at == T0
    assert await _worker(factory, clock).run_once() is False  # queue drained


async def test_an_unknown_job_type_fails_closed_without_retry(factory: Factory) -> None:
    clock = FrozenClock(T0)
    job_id = await _enqueue(factory, clock, "not.registered")
    await _worker(factory, clock).run_once()
    job = await _row(factory, job_id)
    assert (job.status, job.error_code) == ("failed", UNKNOWN_JOB_TYPE_CODE)
    assert job.attempt_count == 1


def _failing(retry_safe: bool) -> dict[str, HandlerSpec]:
    async def boom(context: JobContext) -> dict[str, Any]:
        raise RuntimeError("kaput " + "x" * 2000)

    return {"t.job": HandlerSpec(handler=boom, retry_safe=retry_safe)}


async def test_a_retry_safe_handler_error_backs_off_then_fails_when_attempts_run_out(
    factory: Factory,
) -> None:
    clock = FrozenClock(T0)
    job_id = await _enqueue(factory, clock, "t.job", max_attempts=2)
    worker = _worker(factory, clock, _failing(retry_safe=True))

    await worker.run_once()
    job = await _row(factory, job_id)
    assert (job.status, job.error_code) == ("queued", HANDLER_ERROR_CODE)
    assert job.available_at == T0 + timedelta(seconds=1)  # 1s backoff after attempt 1
    assert job.error_message is not None and len(job.error_message) <= 500
    assert "Traceback" not in job.error_message

    assert await worker.run_once() is False  # still backing off
    clock.advance(timedelta(seconds=2))
    assert await worker.run_once() is True  # attempt 2 of 2
    job = await _row(factory, job_id)
    assert (job.status, job.attempt_count, job.finished_at) == ("failed", 2, clock.now())


async def test_a_handler_error_is_terminal_when_the_handler_is_not_retry_safe(
    factory: Factory,
) -> None:
    clock = FrozenClock(T0)
    job_id = await _enqueue(factory, clock, "t.job", max_attempts=5)
    await _worker(factory, clock, _failing(retry_safe=False)).run_once()
    job = await _row(factory, job_id)
    assert (job.status, job.error_code, job.attempt_count) == ("failed", HANDLER_ERROR_CODE, 1)


async def test_the_lease_is_renewed_while_a_long_handler_runs(factory: Factory) -> None:
    async def slow(context: JobContext) -> dict[str, Any]:
        await asyncio.sleep(0.6)
        return {}

    clock = SystemClock()
    job_id = await _enqueue(factory, clock, "t.job")
    worker = _worker(factory, clock, {"t.job": HandlerSpec(slow, True)}, lease_seconds=0.3)

    task = asyncio.create_task(worker.run_once())
    await asyncio.sleep(0.15)
    first = (await _row(factory, job_id)).lease_expires_at
    await asyncio.sleep(0.25)  # > one renewal interval (lease/3 = 0.1s)
    later = (await _row(factory, job_id)).lease_expires_at
    await task

    assert first is not None and later is not None and later > first
    assert (await _row(factory, job_id)).status == "succeeded"


async def test_a_dropped_connection_while_renewing_does_not_end_renewal(factory: Factory) -> None:
    """One failed renewal must not leave the rest of a long job without a lease."""

    async def slow(context: JobContext) -> dict[str, Any]:
        await asyncio.sleep(0.8)
        return {}

    calls = 0

    def flaky() -> AsyncSession:
        nonlocal calls
        calls += 1
        if calls == 2:  # 1 is the claim, 2 is the first renewal
            raise SQLAlchemyError("connection dropped")
        return factory()

    clock = SystemClock()
    job_id = await _enqueue(factory, clock, "t.job")
    worker = Worker(
        session_factory=flaky,
        clock=clock,
        handlers={"t.job": HandlerSpec(slow, True)},
        config=WorkerConfig(lease_seconds=0.3),  # a renewal every 0.1s
        worker_id="test-worker",
    )

    task = asyncio.create_task(worker.run_once())
    await asyncio.sleep(0.15)  # the first renewal has failed by now
    first = (await _row(factory, job_id)).lease_expires_at
    await asyncio.sleep(0.45)
    later = (await _row(factory, job_id)).lease_expires_at
    await task

    assert first is not None and later is not None and later > first  # renewal carried on
    assert (await _row(factory, job_id)).status == "succeeded"


async def _wait_until_running(factory: Factory, job_id: uuid.UUID) -> None:
    for _ in range(100):
        if (await _row(factory, job_id)).status == "running":
            return
        await asyncio.sleep(0.02)
    raise AssertionError("job never started running")


async def test_interrupting_the_self_test_handler_releases_a_retry_safe_job(
    factory: Factory,
) -> None:
    """M1.40: 'Tests must cover worker interruption during the M1
    self-test handler.' Real handler, real (long) in-flight job."""

    clock = SystemClock()
    async with factory() as session:
        job, _ = await PostgresJobQueue(session, clock).enqueue(
            "system.self_test", {"message": "m", "delay_seconds": 30}
        )
        await session.commit()
        job_id = job.id
    worker = _worker(factory, clock, shutdown_grace_seconds=0.2)
    stop = asyncio.Event()

    task = asyncio.create_task(worker.run_once(stop))
    await _wait_until_running(factory, job_id)
    started = asyncio.get_running_loop().time()
    stop.set()
    await asyncio.wait_for(task, timeout=5)
    assert asyncio.get_running_loop().time() - started < 3  # nowhere near the 30s delay

    job_row = await _row(factory, job_id)
    assert job_row.status == "queued"  # released immediately, retry-safe
    assert job_row.error_code == INTERRUPTED_CODE
    assert (job_row.lease_owner, job_row.lease_expires_at) == (None, None)
    assert job_row.attempt_count == 1


async def test_interrupting_a_non_retry_safe_job_fails_it_closed(factory: Factory) -> None:
    async def slow(context: JobContext) -> dict[str, Any]:
        await asyncio.sleep(30)
        return {}

    clock = SystemClock()
    job_id = await _enqueue(factory, clock, "t.job")
    worker = _worker(
        factory, clock, {"t.job": HandlerSpec(slow, False)}, shutdown_grace_seconds=0.1
    )
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run_once(stop))
    await _wait_until_running(factory, job_id)
    stop.set()
    await asyncio.wait_for(task, timeout=5)

    job = await _row(factory, job_id)
    assert (job.status, job.error_code) == ("failed", INTERRUPTED_CODE)


async def test_a_job_that_finishes_within_the_grace_period_completes_normally(
    factory: Factory,
) -> None:
    async def short(context: JobContext) -> dict[str, Any]:
        await asyncio.sleep(0.3)
        return {"done": True}

    clock = SystemClock()
    job_id = await _enqueue(factory, clock, "t.job")
    worker = _worker(factory, clock, {"t.job": HandlerSpec(short, True)}, shutdown_grace_seconds=5)
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run_once(stop))
    await _wait_until_running(factory, job_id)
    stop.set()
    await asyncio.wait_for(task, timeout=5)

    job = await _row(factory, job_id)
    assert (job.status, job.result) == ("succeeded", {"done": True})


async def test_run_loop_drains_the_queue_and_stops_claiming_after_stop(factory: Factory) -> None:
    clock = SystemClock()
    ids = [await _enqueue(factory, clock, "system.self_test") for _ in range(2)]
    worker = _worker(factory, clock, poll_interval_seconds=0.05)
    stop = asyncio.Event()

    loop_task = asyncio.create_task(worker.run(stop))
    for _ in range(100):
        statuses = [(await _row(factory, i)).status for i in ids]
        if statuses == ["succeeded", "succeeded"]:
            break
        await asyncio.sleep(0.05)
    else:
        raise AssertionError("jobs were never processed")

    stop.set()
    await asyncio.wait_for(loop_task, timeout=5)

    late = await _enqueue(factory, clock, "system.self_test")
    await asyncio.wait_for(worker.run(stop), timeout=5)  # already stopped: returns at once
    assert (await _row(factory, late)).status == "queued"  # never claimed after stop


async def test_worker_recovery_requeues_only_retry_safe_expired_jobs(factory: Factory) -> None:
    clock = FrozenClock(T0)
    safe = await _enqueue(factory, clock, "system.self_test")
    unsafe = await _enqueue(factory, clock, "t.unsafe")
    for _ in range(2):
        async with factory() as session:
            await JobRepository(session).claim_next(
                worker_id="dead-worker", now=clock.now(), lease_seconds=60
            )
            await session.commit()
    clock.advance(timedelta(seconds=120))

    assert await _worker(factory, clock).recover_expired() == (1, 1)
    assert (await _row(factory, safe)).status == "queued"
    assert (await _row(factory, unsafe)).status == "failed"
