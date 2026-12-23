"""``GET /api/v1/instrument-master/sources`` (M3.15): source health for the Data Sources page.

Owner-only and read-only. It reports what the LOCAL database knows (last check, last success,
health state, record count, snapshot hash, parser version, rights/access mode); it never calls
a provider and never exposes credentials or raw error bodies.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_db
from trading_platform.auth.dependencies import require_owner
from trading_platform.core.config import Settings, get_settings
from trading_platform.data_sources.coinbase_gate import coinbase_allowed, lists_allowed
from trading_platform.db.models.user import User
from trading_platform.instruments.config import load_instrument_master_config
from trading_platform.instruments.source_health import list_source_health

router = APIRouter(prefix="/instrument-master", tags=["instrument-master"])


class SourceHealthOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str
    mode: str  # automatic | manual | unconfigured
    health: str  # HEALTHY | STALE | FAILED | BLOCKED | DISABLED | NEVER_SYNCED
    last_success_at: datetime | None
    last_checked_at: datetime | None
    consecutive_failures: int
    last_error: str | None
    record_count: int | None
    content_sha256: str | None
    parser_version: str | None
    asset_scope: str | None
    refresh_cadence: str | None
    rights_note: str | None
    last_verified: str | None


class SourceHealthListOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sources: list[SourceHealthOut]


@router.get("/sources", response_model=SourceHealthListOut)
async def source_health(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SourceHealthListOut:
    config = load_instrument_master_config(
        settings.data.source_config.parent / "instrument_master.yaml"
    )
    entries = await list_source_health(session, config, now=datetime.now(UTC))
    items: list[SourceHealthOut] = []
    for entry in entries:
        if entry["source_id"] == "coinbase_public_products" and not coinbase_allowed():
            continue  # switched off for its terms: never checked, so not listed as "never synced"
        if entry["source_id"] in config.sources and not lists_allowed():
            continue
        automatic = config.sources.get(entry["source_id"])
        manual = config.manual_sources.get(entry["source_id"])
        described = automatic or manual
        items.append(
            SourceHealthOut(
                **entry,
                asset_scope=described.asset_scope if described else None,
                refresh_cadence=described.refresh_cadence if described else None,
                rights_note=described.rights_note if described else None,
                last_verified=described.last_verified if described else None,
            )
        )
    return SourceHealthListOut(sources=items)
