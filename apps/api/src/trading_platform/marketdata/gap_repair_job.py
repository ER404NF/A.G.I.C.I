"""``market_data.gap_repair`` job handler (CLOSEOUT 04-04; ADR-0084).

Payload: ``{"gap_id": "<uuid>", "demand": <bool>}``. The handler is retry-safe: it fetches
read-only, storage is content-addressed and idempotent, and the gap row only moves forward on
evidence, so a crashed or repeated run costs at most one more look at the provider. A gap id that
does not exist, or that is already final, ends the job with that said in its result.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from trading_platform.core.config import get_settings
from trading_platform.db.engine import create_database_engine
from trading_platform.db.session import create_session_factory
from trading_platform.marketdata.backfill import BackfillRequest
from trading_platform.marketdata.disk import backfill_pause_reason
from trading_platform.marketdata.gap_repair import (
    GAP_REPAIR_JOB_TYPE,
    default_provider_for,
    priority_for,
    repair_gap,
    request_priority_for,
)
from trading_platform.marketdata.parquet_store import BARS_SUBPATH
from trading_platform.marketdata.providers.contracts import MarketDataProvider
from trading_platform.marketdata.raw_artifacts import RAW_SUBPATH, make_raw_sink
from trading_platform.marketdata.shared_ratelimit import shared_budget_for

if TYPE_CHECKING:
    from trading_platform.jobs.handlers import JobContext

__all__ = ["GAP_REPAIR_JOB_TYPE", "GapRepairJobError", "handle", "make_payload", "parse_payload"]


class GapRepairJobError(Exception):
    """The job payload is not a gap-repair payload; the message is safe to show."""


def make_payload(gap_id: uuid.UUID, *, demand: bool) -> dict[str, Any]:
    return {"gap_id": str(gap_id), "demand": demand}


def parse_payload(payload: Mapping[str, Any]) -> tuple[uuid.UUID, bool]:
    raw = payload.get("gap_id")
    if not isinstance(raw, str):
        raise GapRepairJobError("the payload has no gap_id")
    try:
        gap_id = uuid.UUID(raw)
    except ValueError as exc:
        raise GapRepairJobError("the gap_id is not a UUID") from exc
    return gap_id, payload.get("demand") is True


async def handle(context: JobContext) -> dict[str, Any]:
    gap_id, demand = parse_payload(context.payload)
    settings = get_settings()
    engine = create_database_engine(settings)
    try:
        factory = create_session_factory(engine)
        bars_root = settings.data.root.joinpath(*BARS_SUBPATH)

        async def provider_for(request: BackfillRequest) -> MarketDataProvider | None:
            return await default_provider_for(factory, request)

        outcome = await repair_gap(
            factory=factory,
            bars_root=bars_root,
            provider_for=provider_for,
            gap_id=gap_id,
            now=datetime.now(UTC),
            # one budget per provider across the worker, the API and the CLI (M4.85, ADR-0083)
            budget_for=lambda provider_id: shared_budget_for(provider_id, factory),
            priority=request_priority_for(priority_for(demand)),
            disk_guard=lambda: backfill_pause_reason(bars_root, settings.market_data_max_local_gb),
            raw_sink=make_raw_sink(
                factory, settings.data.root.joinpath(*RAW_SUBPATH), now=datetime.now(UTC)
            ),
        )
        return outcome.as_result()
    finally:
        await engine.dispose()
