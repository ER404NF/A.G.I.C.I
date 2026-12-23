"""M1.15: handler registry, self-test handler, and the worker's pure
helpers (no database — the SQL paths are covered in
tests/integration/test_jobs_postgres.py)."""

from __future__ import annotations

import asyncio

import pytest

from trading_platform.jobs.handlers import HANDLERS, SELF_TEST_JOB_TYPE, JobContext
from trading_platform.jobs.handlers.self_test import MAX_DELAY_SECONDS, handle
from trading_platform.jobs.worker import (
    WorkerConfig,
    _safe_error_message,
    backoff_seconds,
    new_worker_id,
)


def _context(payload: dict, worker_id: str = "w1") -> JobContext:
    return JobContext(
        job_id="j1", job_type=SELF_TEST_JOB_TYPE, payload=payload, worker_id=worker_id, attempt=1
    )


def test_registry_is_a_static_mapping_with_the_retry_safe_self_test() -> None:
    assert set(HANDLERS) == {
        "system.self_test",
        "market_data.backfill",
        "market_data.gap_repair",
        "instruments.refresh",  # ADR-0103
    }
    assert HANDLERS[SELF_TEST_JOB_TYPE].retry_safe is True


async def test_self_test_echoes_the_message_and_names_the_worker() -> None:
    result = await HANDLERS[SELF_TEST_JOB_TYPE].handler(_context({"message": "hello-worker"}))
    assert result == {"echo": "hello-worker", "worker_id": "w1"}


@pytest.mark.parametrize("payload", [{}, {"message": 3}, {"message": None}])
async def test_self_test_rejects_a_payload_without_a_string_message(payload: dict) -> None:
    with pytest.raises(ValueError, match="message"):
        await handle(_context(payload))


async def test_self_test_delay_is_honoured_and_clamped(monkeypatch) -> None:
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    await handle(_context({"message": "m", "delay_seconds": 2.5}))
    await handle(_context({"message": "m", "delay_seconds": 10_000}))
    await handle(_context({"message": "m", "delay_seconds": -5}))  # negative -> no sleep
    await handle(_context({"message": "m", "delay_seconds": True}))  # bool is not a number
    await handle(_context({"message": "m", "delay_seconds": "3"}))
    assert slept == [2.5, MAX_DELAY_SECONDS]


def test_backoff_doubles_and_caps() -> None:
    assert [backoff_seconds(n) for n in (0, 1, 2, 3, 4)] == [1.0, 1.0, 2.0, 4.0, 8.0]
    assert backoff_seconds(50) == 60.0


def test_error_messages_are_class_plus_truncated_text_never_a_traceback() -> None:
    assert _safe_error_message(RuntimeError("boom")) == "RuntimeError: boom"
    assert len(_safe_error_message(ValueError("x" * 5000))) == 500


def test_worker_ids_are_unique_per_call_and_carry_host_and_pid() -> None:
    first, second = new_worker_id(), new_worker_id()
    assert first != second
    assert first.count(":") == 2


@pytest.mark.parametrize(
    "field",
    [
        "poll_interval_seconds",
        "lease_seconds",
        "shutdown_grace_seconds",
        "recovery_interval_seconds",
    ],
)
def test_worker_config_rejects_non_positive_timings(field: str) -> None:
    with pytest.raises(ValueError, match=field):
        WorkerConfig(**{field: 0})
    assert WorkerConfig().lease_seconds > 0
