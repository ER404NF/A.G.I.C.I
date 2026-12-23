"""Explicit job-handler registry (M1.15.5).

"Do not dynamically import arbitrary handler names from job payloads":
the only way a ``job_type`` string reaches code is a lookup in this
static mapping. A job whose type is absent is failed closed by the
worker, never resolved by name at runtime.

``retry_safe`` feeds M1.15.3's lease-recovery gate: only a handler
explicitly declared retry-safe may be re-run after its lease expires or
after a crash; anything else fails closed for manual inspection rather
than duplicating external side effects.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from trading_platform.jobs.handlers import self_test
from trading_platform.marketdata import backfill_job, gap_repair_job
from trading_platform.marketdata.backfill import BACKFILL_JOB_TYPE
from trading_platform.marketdata.gap_repair import GAP_REPAIR_JOB_TYPE
from trading_platform.meta import instrument_refresh


@dataclass(frozen=True)
class JobContext:
    job_id: str
    job_type: str
    payload: Mapping[str, Any]
    worker_id: str
    attempt: int


JobHandler = Callable[[JobContext], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class HandlerSpec:
    handler: JobHandler
    retry_safe: bool


SELF_TEST_JOB_TYPE = "system.self_test"

HANDLERS: Mapping[str, HandlerSpec] = {
    SELF_TEST_JOB_TYPE: HandlerSpec(handler=self_test.handle, retry_safe=True),
    BACKFILL_JOB_TYPE: HandlerSpec(handler=backfill_job.handle, retry_safe=True),
    GAP_REPAIR_JOB_TYPE: HandlerSpec(handler=gap_repair_job.handle, retry_safe=True),
    instrument_refresh.JOB_TYPE: HandlerSpec(handler=instrument_refresh.handle, retry_safe=True),
}
