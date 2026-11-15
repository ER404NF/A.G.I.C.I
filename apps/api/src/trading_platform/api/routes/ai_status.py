"""Whether the assistant has a model to talk to: ``GET /api/v1/ai/status`` (M10.1, M10.5).

The page uses this to tell the truth before anyone types a question: with no key configured the
panel says the assistant is not connected, instead of letting a question fail. It answers only
whether a model is CONFIGURED (a key exists for the chosen provider) and which model a turn would
use; it does not call the provider, and it never returns the key or any part of it.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from trading_platform.auth.dependencies import require_owner
from trading_platform.core.config import Settings, get_settings
from trading_platform.db.models.user import User

router = APIRouter(prefix="/ai", tags=["ai"])


class AiStatusOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    configured: bool
    model: str | None


@router.get("/status", response_model=AiStatusOut)
async def ai_status(
    _owner: Annotated[User, Depends(require_owner)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AiStatusOut:
    ai = settings.ai
    return AiStatusOut(configured=ai.configured, model=ai.model_fast if ai.configured else None)
