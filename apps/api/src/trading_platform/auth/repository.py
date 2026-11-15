"""Persistence for users and auth sessions (M1.8).

Repositories never commit (M1.7.3) — the auth service owns the
transaction.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.audit.repository import AuditRepository
from trading_platform.db.models.audit_event import AuditEvent
from trading_platform.db.models.auth_session import AuthSession
from trading_platform.db.models.user import User


class AuthRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._audit = AuditRepository(session)

    async def get_user_by_email(self, email: str) -> User | None:
        return (
            await self._session.execute(select(User).where(User.email == email))
        ).scalar_one_or_none()

    async def get_user_by_id(self, user_id: uuid.UUID) -> User | None:
        return (
            await self._session.execute(select(User).where(User.id == user_id))
        ).scalar_one_or_none()

    async def get_session_by_token_hash(self, token_hash: str) -> AuthSession | None:
        return (
            await self._session.execute(
                select(AuthSession).where(AuthSession.session_token_hash == token_hash)
            )
        ).scalar_one_or_none()

    def add_session(self, auth_session: AuthSession) -> None:
        self._session.add(auth_session)

    def add_audit_event(self, event: AuditEvent) -> None:
        self._audit.add(event)

    async def revoke_session(self, session_id: uuid.UUID, when: datetime) -> None:
        # Guarded on `revoked_at IS NULL` so a repeat revoke never
        # rewrites the original revocation time.
        await self._session.execute(
            update(AuthSession)
            .where(AuthSession.id == session_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=when)
        )
