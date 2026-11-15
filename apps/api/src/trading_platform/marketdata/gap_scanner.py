"""Finds the live gaps that are due for repair and queues one idempotent job for each (CLOSEOUT
04-04; ADR-0084).

The scanner only ENQUEUES. The repair itself is a job (``market_data.gap_repair``), so the worker
runs it with the queue's retries, leases and visibility, and a slow provider never stalls the live
loop that hosts the scanner.

* A gap is due when automatic attempts remain and the backoff since its last attempt has passed.
* The job key names the gap AND its last attempt (``<gap>:<seconds>``), so scanning twice before
  the worker runs queues one job, while a gap that was attempted since (even if that job crashed
  before writing its outcome) gets a fresh job once it is due again.
* A gap on an instrument somebody is looking at is queued ahead of background work.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.core.clock import Clock
from trading_platform.jobs.queue import PostgresJobQueue
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.db_models import MarketDataGap
from trading_platform.marketdata.gap_repair import (
    BASE_BACKOFF_SECONDS,
    GAP_REPAIR_JOB_TYPE,
    MAX_AUTOMATIC_ATTEMPTS,
    REPAIRABLE_REASONS,
    is_due,
    priority_for,
)
from trading_platform.marketdata.gap_repair_job import make_payload

logger = logging.getLogger(__name__)

DEFAULT_SCAN_LIMIT = 50


@dataclass
class ScanResult:
    candidates: int = 0
    enqueued: int = 0
    already_queued: int = 0
    not_due: int = 0


def job_key(gap: MarketDataGap) -> str:
    attempted = 0 if gap.last_attempt_at is None else int(gap.last_attempt_at.timestamp())
    return f"{gap.gap_id}:{attempted}"


class GapRepairScanner:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        clock: Clock,
        has_demand: Callable[[uuid.UUID], bool] = lambda instrument_id: False,
        limit: int = DEFAULT_SCAN_LIMIT,
    ) -> None:
        self._factory = session_factory
        self._clock = clock
        self._has_demand = has_demand
        self._limit = limit
        self.scans = 0
        self.enqueued = 0
        self.last_error: str | None = None

    def bind_demand(self, has_demand: Callable[[uuid.UUID], bool]) -> None:
        """Where "is anybody looking at this instrument" comes from (the live runtime's bus)."""

        self._has_demand = has_demand

    async def scan_once(self) -> ScanResult:
        now = self._clock.now()
        result = ScanResult()
        async with self._factory() as session:
            gaps = await repo.repairable_gaps(
                session,
                reasons=REPAIRABLE_REASONS,
                # the shortest backoff: the per-gap one is applied below
                attempted_before=now - timedelta(seconds=BASE_BACKOFF_SECONDS),
                max_provider_attempts=MAX_AUTOMATIC_ATTEMPTS,
                limit=self._limit,
            )
            queue = PostgresJobQueue(session, self._clock)
            for gap in gaps:
                result.candidates += 1
                if not is_due(gap, now):  # the query already left out the exhausted ones
                    result.not_due += 1
                    continue
                demand = self._has_demand(gap.instrument_id)
                _, created = await queue.enqueue(
                    GAP_REPAIR_JOB_TYPE,
                    make_payload(gap.gap_id, demand=demand),
                    priority=priority_for(demand),
                    idempotency_key=job_key(gap),
                )
                if created:
                    result.enqueued += 1
                else:
                    result.already_queued += 1
            await session.commit()
        self.scans += 1
        self.enqueued += result.enqueued
        return result

    async def scan_safely(self) -> ScanResult | None:
        """One scan that never raises: the database may be down, and the live loop must go on."""

        try:
            result = await self.scan_once()
        except Exception as exc:  # noqa: BLE001 - reported in status, retried at the next tick
            self.last_error = type(exc).__name__
            logger.warning("gap scan failed (%s)", self.last_error)
            return None
        self.last_error = None
        return result

    def status(self) -> dict[str, object]:
        return {"scans": self.scans, "enqueued": self.enqueued, "last_error": self.last_error}
