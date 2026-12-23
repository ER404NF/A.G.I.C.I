"""``/api/v1/news/storage``: how old news is SHOWN (owner only; the change needs CSRF).

Old articles can be shown as a short two-line summary. Nothing stored is deleted or changed: the
setting only shortens what the News table displays, so turning it off (or raising the number of
days) brings the full text back.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_clock, get_db
from trading_platform.auth.dependencies import require_csrf, require_owner
from trading_platform.core.clock import Clock
from trading_platform.db.models.user import User
from trading_platform.news.compact import (
    DEFAULT_SHRINK_DAYS,
    MAX_DAYS,
    MIN_DAYS,
    SHRINK_CHOICES,
)
from trading_platform.news.models import NewsDisplaySettings, NewsItem

router = APIRouter(prefix="/news/storage", tags=["news"])

Owner = Annotated[User, Depends(require_owner)]
Session = Annotated[AsyncSession, Depends(get_db)]
Now = Annotated[Clock, Depends(get_clock)]


class StorageSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: show articles older than this many days as a short summary; null means never
    shrink_after_days: int | None = Field(ge=MIN_DAYS, le=MAX_DAYS)


class StorageOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shrink_after_days: int | None
    default_days: int
    choices: list[int]
    articles: int
    shown_short: int  # how many articles the setting shortens right now


async def shrink_days(session: AsyncSession, user_id: object) -> int | None:
    """The owner's setting: the default until they change it."""

    row = await session.get(NewsDisplaySettings, user_id)
    return DEFAULT_SHRINK_DAYS if row is None else row.shrink_after_days


async def _out(session: AsyncSession, days: int | None, now_utc: Clock) -> StorageOut:
    seen = func.coalesce(NewsItem.published_at, NewsItem.first_observed_at)
    articles = await session.scalar(select(func.count()).select_from(NewsItem)) or 0
    short = 0
    if days is not None:
        short = (
            await session.scalar(
                select(func.count())
                .select_from(NewsItem)
                .where(seen < now_utc.now() - timedelta(days=days))
            )
            or 0
        )
    return StorageOut(
        shrink_after_days=days,
        default_days=DEFAULT_SHRINK_DAYS,
        choices=list(SHRINK_CHOICES),
        articles=int(articles),
        shown_short=int(short),
    )


@router.get("", response_model=StorageOut)
async def get_storage(owner: Owner, session: Session, clock: Now) -> StorageOut:
    return await _out(session, await shrink_days(session, owner.id), clock)


@router.put("", response_model=StorageOut, dependencies=[Depends(require_csrf)])
async def set_storage(body: StorageSet, owner: Owner, session: Session, clock: Now) -> StorageOut:
    row = await session.get(NewsDisplaySettings, owner.id)
    if row is None:
        row = NewsDisplaySettings(user_id=owner.id)
        session.add(row)
    row.shrink_after_days = body.shrink_after_days
    await session.flush()
    out = await _out(session, body.shrink_after_days, clock)
    await session.commit()
    return out
