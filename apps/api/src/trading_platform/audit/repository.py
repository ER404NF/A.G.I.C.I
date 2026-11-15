"""Persistence for audit events (M1.3 tree, M1.23).

``audit/service.py`` only *constructs* events. This is the single place
that adds one to a session and reads them back. Like every repository it
never commits (M1.7.3): the caller adds the event inside the same
transaction as the state change it describes, then commits once — that is
what makes "audit row and state change succeed or fail together" true.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.db.models.audit_event import AuditEvent

DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 1000


class AuditRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def add(self, event: AuditEvent) -> None:
        self._session.add(event)

    async def list_recent(
        self,
        *,
        category: str | None = None,
        operation: str | None = None,
        limit: int = DEFAULT_LIST_LIMIT,
    ) -> Sequence[AuditEvent]:
        """Newest first. ``limit`` is clamped to ``[1, MAX_LIST_LIMIT]`` so
        a caller can never accidentally pull the whole table."""

        bounded = max(1, min(limit, MAX_LIST_LIMIT))
        statement = select(AuditEvent).order_by(AuditEvent.occurred_at.desc()).limit(bounded)
        if category is not None:
            statement = statement.where(AuditEvent.category == category)
        if operation is not None:
            statement = statement.where(AuditEvent.operation == operation)
        return (await self._session.execute(statement)).scalars().all()
