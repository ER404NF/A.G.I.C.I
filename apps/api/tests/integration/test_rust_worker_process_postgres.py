"""
ADR-0091: the Rust job worker as a REAL operating-system process, on the same queue and with the
same fixtures as the Python worker.

Three things are proved that the Rust tests in ``crates/agici-jobs/tests`` cannot:

* the compiled binary, started the way an operator would, finishes a job and exits with status 0
  on the console event (the same scenario as ``test_worker_process_postgres.py``);
* a mixed fleet is safe: a Python worker and the Rust process on one queue run every job exactly
  once, and the Rust worker never touches a job type it does not implement;
* the two implementations agree on the lease semantics in the table: a Rust worker killed
  mid-job is recovered by the Python worker's recovery scan, and the job then runs to the end.

They run against the test's throwaway schema (libpq's ``PGOPTIONS``), so they touch no real
data, and they are skipped unless the binary has been built
(``cargo build --release -p agici-worker``) or ``AGICI_RUST_WORKER`` names it.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.test_worker_process_postgres import (
    EXIT_TIMEOUT_SECONDS,
    START_TIMEOUT_SECONDS,
    _search_path,
    _status,
    _stop_event,
    _wait_for_status,
)
from trading_platform.core.clock import SystemClock
from trading_platform.db.models.job import Job
from trading_platform.jobs.handlers import HANDLERS, HandlerSpec, JobContext
from trading_platform.jobs.queue import PostgresJobQueue
from trading_platform.jobs.worker import Worker, WorkerConfig

Factory = async_sessionmaker[AsyncSession]
REPO_ROOT = Path(__file__).resolve().parents[4]
SELF_TEST = "system.self_test"


def _binary() -> Path | None:
    name = "agici-worker.exe" if sys.platform == "win32" else "agici-worker"
    configured = os.environ.get("AGICI_RUST_WORKER")
    candidates = (
        [Path(configured)]
        if configured
        else [REPO_ROOT / "target" / "release" / name, REPO_ROOT / "target" / "debug" / name]
    )
    return next((path for path in candidates if path.is_file()), None)


@pytest.fixture
def rust_worker() -> Path:
    binary = _binary()
    if binary is None:
        pytest.skip("the Rust worker is not built: cargo build --release -p agici-worker")
    return binary


class RustProcess:
    """The worker binary, started the way an operator would, logging to a file.

    A pipe nobody reads fills up (a few kilobytes on Windows) and then blocks the worker on its next
    log line; a file never does.
    """

    def __init__(self, binary: Path, search_path: str, **extra_environment: str) -> None:
        self._log = tempfile.TemporaryFile()  # noqa: SIM115  (closed in cleanup)
        environment = {**os.environ, "PGOPTIONS": f"-c search_path={search_path}"}
        environment.update(extra_environment)
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
        self.popen = subprocess.Popen(  # noqa: S603  (the repository's own binary)
            [str(binary)],
            cwd=REPO_ROOT,
            env=environment,
            stdout=self._log,
            stderr=subprocess.STDOUT,
            creationflags=creationflags,
        )

    def output(self) -> str:
        self._log.seek(0)
        return self._log.read().decode("utf-8", "replace")

    def stop(self) -> int:
        """The console event an operator sends; returns the exit status."""

        self.popen.send_signal(_stop_event())
        try:
            return self.popen.wait(timeout=EXIT_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            self.popen.kill()
            pytest.fail(
                f"the Rust worker did not exit after the stop event:\n{self.output()[-2000:]}"
            )

    def kill(self) -> None:
        self.popen.kill()
        self.popen.wait(timeout=10)

    def cleanup(self) -> None:
        if self.popen.poll() is None:
            self.kill()
        self._log.close()


async def _enqueue(factory: Factory, job_type: str, payload: dict[str, Any]) -> uuid.UUID:
    async with factory() as session:
        job, _ = await PostgresJobQueue(session, SystemClock()).enqueue(job_type, payload)
        await session.commit()
        return job.id


async def _job(factory: Factory, job_id: uuid.UUID) -> Job:
    async with factory() as session:
        return (await session.execute(select(Job).where(Job.id == job_id))).scalar_one()


def _python_worker(factory: Factory, handlers: dict[str, HandlerSpec], **config: float) -> Worker:
    return Worker(
        session_factory=factory,
        clock=SystemClock(),
        handlers=handlers,
        config=WorkerConfig(**config) if config else WorkerConfig(poll_interval_seconds=0.05),
        worker_id="python-worker",
    )


async def test_a_real_rust_worker_runs_a_job_then_exits_cleanly_on_the_console_event(
    factory: Factory, rust_worker: Path
) -> None:
    job_id = await _enqueue(factory, SELF_TEST, {"message": "from-the-rust-process-test"})
    process = RustProcess(rust_worker, await _search_path(factory))
    try:
        if not await _wait_for_status(factory, job_id, "succeeded"):
            process.kill()
            pytest.fail(f"the Rust worker never completed the job:\n{process.output()[-2000:]}")
        started = time.monotonic()
        returncode = process.stop()
        took = time.monotonic() - started
    finally:
        process.cleanup()

    assert returncode == 0, f"exit status {returncode} (3221225786 = the signal was not handled)"
    assert took < EXIT_TIMEOUT_SECONDS
    finished = await _job(factory, job_id)
    assert finished.status == "succeeded"
    assert finished.result["echo"] == "from-the-rust-process-test"
    assert finished.result["worker_id"] != "python-worker"


async def test_a_python_worker_and_the_rust_worker_share_one_queue(
    factory: Factory, rust_worker: Path
) -> None:
    process = RustProcess(rust_worker, await _search_path(factory))
    stop = asyncio.Event()
    python = _python_worker(factory, dict(HANDLERS))
    python_task = asyncio.create_task(python.run(stop))
    try:
        # the Rust process is up once it has run a probe job
        probe = await _enqueue(factory, SELF_TEST, {"message": "probe"})
        assert await _wait_for_status(factory, probe, "succeeded")

        # slow jobs, so that both workers are busy and both get some
        ids = [
            await _enqueue(factory, SELF_TEST, {"message": f"job-{n}", "delay_seconds": 0.25})
            for n in range(24)
        ]
        deadline = time.monotonic() + 4 * START_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            statuses = [await _status(factory, job_id) for job_id in ids]
            if all(status == "succeeded" for status in statuses):
                break
            await asyncio.sleep(0.25)
        jobs = [await _job(factory, job_id) for job_id in ids]
    finally:
        stop.set()
        await asyncio.wait_for(python_task, timeout=EXIT_TIMEOUT_SECONDS)
        returncode = process.stop()
        process.cleanup()

    assert returncode == 0
    assert [job.status for job in jobs] == ["succeeded"] * 24, "every job ran"
    assert [job.attempt_count for job in jobs] == [1] * 24, "and exactly once"
    assert sorted(job.result["echo"] for job in jobs) == sorted(f"job-{n}" for n in range(24))
    workers = {job.result["worker_id"] for job in jobs}
    assert "python-worker" in workers and len(workers) == 2, f"both workers took part: {workers}"


async def test_the_rust_worker_leaves_a_job_type_it_does_not_implement_alone(
    factory: Factory, rust_worker: Path
) -> None:
    python_only = await _enqueue(factory, "t.python_only", {"message": "for-python"})
    process = RustProcess(rust_worker, await _search_path(factory))
    try:
        probe = await _enqueue(factory, SELF_TEST, {"message": "probe"})
        assert await _wait_for_status(factory, probe, "succeeded"), "the Rust worker is polling"
        await asyncio.sleep(1.0)  # many polls: it had every chance to take the Python-only job
        untouched = await _job(factory, python_only)
        assert (untouched.status, untouched.attempt_count) == ("queued", 0)
        returncode = process.stop()
    finally:
        process.cleanup()
    assert returncode == 0

    async def handle(context: JobContext) -> dict[str, Any]:
        return {"by": "python"}

    worker = _python_worker(factory, {"t.python_only": HandlerSpec(handle, True)})
    assert await worker.run_once() is True, "still claimable by the worker that implements it"
    assert (await _job(factory, python_only)).result == {"by": "python"}


async def test_a_rust_worker_killed_mid_job_is_recovered_by_the_python_worker(
    factory: Factory, rust_worker: Path
) -> None:
    # a one-second lease so the crash does not have to be waited out
    process = RustProcess(rust_worker, await _search_path(factory), JOB_LEASE_SECONDS="1")
    try:
        job_id = await _enqueue(factory, SELF_TEST, {"message": "survivor", "delay_seconds": 5})
        assert await _wait_for_status(factory, job_id, "running"), "the Rust worker took it"
        held = await _job(factory, job_id)
        assert held.lease_owner and held.lease_owner != "python-worker"
        process.kill()  # a crash: no graceful release
    finally:
        process.cleanup()

    await asyncio.sleep(2.5)  # the lease (renewals stopped with the process) has expired
    worker = _python_worker(factory, dict(HANDLERS), poll_interval_seconds=0.05)
    assert await worker.recover_expired() == (1, 0), "retry-safe, attempts left: requeued once"
    assert (await _job(factory, job_id)).status == "queued"

    assert await worker.run_once() is True
    finished = await _job(factory, job_id)
    assert (finished.status, finished.attempt_count) == ("succeeded", 2)
    assert finished.result["worker_id"] == "python-worker"
