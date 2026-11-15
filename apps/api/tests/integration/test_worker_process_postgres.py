"""
M1.40 / M1.15.5: the worker as a REAL operating-system process, stopped by a real console event.

`tests/unit/jobs/test_handlers_and_worker_units.py` and `test_jobs_postgres.py` cover the shutdown
policy with the stop event set in code, and the CLI handler with a patched `signal`. Neither proves
that a real `trading-platform worker` process, started the way an operator starts it, notices the
signal Windows or POSIX actually delivers, finishes cleanly and exits with status 0 inside its grace
period (CLOSEOUT 01-07).

The process runs against the test's throwaway schema (libpq reads `PGOPTIONS`), so it touches no
real data. On Windows the event is `CTRL_BREAK_EVENT` sent to a new process group (what `Ctrl+Break`
in a console sends); elsewhere it is `SIGTERM`. Without the handler, Windows ends such a process
with status 3221225786 (`STATUS_CONTROL_C_EXIT`), which the assertion on 0 rejects.
"""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.core.clock import SystemClock
from trading_platform.db.models.job import Job
from trading_platform.jobs.queue import PostgresJobQueue

Factory = async_sessionmaker[AsyncSession]
API_DIRECTORY = Path(__file__).resolve().parents[2]
START_TIMEOUT_SECONDS = 60.0
EXIT_TIMEOUT_SECONDS = 15.0  # the default WORKER_SHUTDOWN_GRACE_SECONDS is 10


async def _search_path(factory: Factory) -> str:
    async with factory() as session:
        return str((await session.execute(text("SHOW search_path"))).scalar_one()).replace(" ", "")


async def _status(factory: Factory, job_id: uuid.UUID) -> str:
    async with factory() as session:
        return (await session.execute(select(Job.status).where(Job.id == job_id))).scalar_one()


async def _wait_for_status(factory: Factory, job_id: uuid.UUID, wanted: str) -> bool:
    deadline = time.monotonic() + START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if await _status(factory, job_id) == wanted:
            return True
        await asyncio.sleep(0.5)
    return False


def _start_worker(search_path: str) -> subprocess.Popen[bytes]:
    environment = {**os.environ, "PGOPTIONS": f"-c search_path={search_path}"}
    creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    return subprocess.Popen(  # noqa: S603  (fixed command, no untrusted input)
        [sys.executable, "-m", "trading_platform.cli", "worker"],
        cwd=API_DIRECTORY,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=creationflags,
    )


def _stop_event() -> int:
    return signal.CTRL_BREAK_EVENT if sys.platform == "win32" else signal.SIGTERM  # type: ignore[attr-defined,no-any-return]


async def test_a_real_worker_process_runs_a_job_then_exits_cleanly_on_the_console_event(
    factory: Factory,
) -> None:
    job_id: uuid.UUID
    async with factory() as session:
        job, _ = await PostgresJobQueue(session, SystemClock()).enqueue(
            "system.self_test", {"message": "from-the-process-test"}
        )
        await session.commit()
        job_id = job.id

    process = _start_worker(await _search_path(factory))
    try:
        ran = await _wait_for_status(factory, job_id, "succeeded")
        if not ran:
            process.kill()
            output = process.communicate(timeout=10)[0].decode("utf-8", "replace")
            pytest.fail(
                f"the worker process never completed the job; its output:\n{output[-2000:]}"
            )

        started = time.monotonic()
        process.send_signal(_stop_event())
        try:
            returncode = process.wait(timeout=EXIT_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            pytest.fail("the worker did not exit after the stop event")
        took = time.monotonic() - started
    finally:
        if process.poll() is None:
            process.kill()
        if process.stdout is not None:
            process.stdout.close()

    assert returncode == 0, f"exit status {returncode} (3221225786 = the signal was not handled)"
    assert took < EXIT_TIMEOUT_SECONDS
    assert await _status(factory, job_id) == "succeeded"
