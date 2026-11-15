"""Corrections, retractions and deletions at the source (M9.18).

The collector can see that a publisher changed the text of an item (that is an update, and the
revision chain keeps both versions). It cannot see that a publisher *meant* a change as a correction
or withdrew a story: a feed that drops an item has rolled it off, not retracted it. So those three
statuses are judgements a person records, each with a note saying why, and nothing infers them.

Recording one ADDS a revision that carries the item's text unchanged with the new status, observed
now. It never edits or removes what was there: the original claim, when it became available, and
when the retraction became available all stay on record, and a view "as of" a past moment shows the
item as it was then (M9.14). A mistaken record is undone the same way, by recording a restore.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.audit.repository import AuditRepository
from trading_platform.audit.service import AuditEventName, build_audit_event
from trading_platform.news.ingestion import revision_id
from trading_platform.news.models import RECORDED_STATUSES, NewsItem, NewsRevision

MAX_NOTE = 1000


class StatusChangeError(ValueError):
    """The change was refused; nothing was written."""


@dataclass(frozen=True)
class StatusChange:
    news_id: uuid.UUID
    revision_number: int
    previous_status: str
    status: str
    observed_at: datetime


def _note(text: str) -> str:
    note = text.strip()
    if not note:
        raise StatusChangeError("say why: a status change needs a note")
    if len(note) > MAX_NOTE:
        raise StatusChangeError(f"the note is {len(note)} characters; the limit is {MAX_NOTE}")
    return note


async def _append(
    session: AsyncSession, news_id: uuid.UUID, status: str, note: str, observed_at: datetime
) -> StatusChange:
    if observed_at.tzinfo is None:
        raise StatusChangeError("the time must include a time zone")
    item = (
        await session.execute(select(NewsItem).where(NewsItem.news_id == news_id).with_for_update())
    ).scalar_one_or_none()
    if item is None:
        raise StatusChangeError(f"no news item {news_id}")
    if status == item.status:
        raise StatusChangeError(f"the item is already {item.status}")
    latest = (
        await session.execute(
            select(func.max(NewsRevision.observed_at)).where(NewsRevision.news_id == news_id)
        )
    ).scalar_one()
    if latest is not None and observed_at < latest:
        # history only grows forward: a record cannot be slipped in before what is already known
        raise StatusChangeError(
            f"the latest version was observed at {latest.isoformat()}; a change cannot be "
            "recorded as earlier than that"
        )
    number = item.current_revision + 1
    session.add(
        NewsRevision(
            news_revision_id=revision_id(news_id, number),
            news_id=news_id,
            revision_number=number,
            observed_at=observed_at,
            title=item.title,
            summary=item.summary,
            content_hash=item.content_hash,
            source_updated_at=item.source_updated_at,
            observation_id=None,
            status=status,
            basis="OPERATOR",
            note=note,
        )
    )
    previous = item.status
    item.status = status
    item.current_revision = number
    AuditRepository(session).add(
        build_audit_event(
            AuditEventName.NEWS_STATUS_RECORDED,
            occurred_at=observed_at,
            outcome="success",
            severity="info",
            actor_type="cli",
            resource_type="news_item",
            resource_id=str(news_id),
            metadata={"from": previous, "to": status, "revision": number, "note": note},
        )
    )
    await session.flush()
    return StatusChange(news_id, number, previous, status, observed_at)


async def record_status(
    session: AsyncSession,
    news_id: uuid.UUID,
    status: str,
    *,
    note: str,
    observed_at: datetime,
) -> StatusChange:
    """Record that the source corrected, retracted or deleted an item."""

    if status not in RECORDED_STATUSES:
        raise StatusChangeError(
            f"{status!r} is not a status a person records; choose one of "
            f"{', '.join(RECORDED_STATUSES)}"
        )
    return await _append(session, news_id, status, _note(note), observed_at)


async def restore_status(
    session: AsyncSession, news_id: uuid.UUID, *, note: str, observed_at: datetime
) -> StatusChange:
    """Undo a mistaken record. The item goes back to what the feed alone says (updated if the
    publisher ever changed the text, otherwise active); the mistaken record stays in the history."""

    item = await session.get(NewsItem, news_id)
    if item is None:
        raise StatusChangeError(f"no news item {news_id}")
    if item.status not in RECORDED_STATUSES:
        raise StatusChangeError(f"nothing to restore: the item is {item.status}")
    changed_by_publisher = (
        await session.execute(
            select(func.count())
            .select_from(NewsRevision)
            .where(
                NewsRevision.news_id == news_id,
                NewsRevision.basis == "PUBLISHER_FEED",
                NewsRevision.revision_number > 1,
            )
        )
    ).scalar_one()
    return await _append(
        session, news_id, "UPDATED" if changed_by_publisher else "ACTIVE", _note(note), observed_at
    )
