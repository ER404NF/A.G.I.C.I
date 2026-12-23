"""Creating the owner account (M1.8.3): one implementation for the command and the first run.

``trading-platform create-owner`` calls it directly against the database. The installed desktop
app calls it from ``POST /api/v1/setup/owner`` (ADR-0103), which needs the launcher's one-time
token and works only while no owner exists.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from trading_platform.core.clock import Clock

# NIST SP 800-63B 5.1.1.2 minimum length for user-chosen memorized secrets. M1.8.3 step 2 says only
# "validate minimum policy" without a number; this is the standard authority for "how long".
MIN_PASSWORD_LENGTH = 8

# Any constant works; it only has to be the same for everyone creating an owner.
_OWNER_LOCK_KEY = 0x4F574E4552


async def create_owner(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    email: str,
    password: str,
    recover: bool,
    clock: Clock,
    actor_type: str = "cli",
) -> tuple[bool, str]:
    """``(created, message)``. ``session_factory`` is explicit so tests can pass a fake one.

    The transaction takes a lock first: two first-run requests at the same moment create one
    owner, not two."""

    import uuid

    from sqlalchemy import select, text, update
    from sqlalchemy.exc import IntegrityError

    from trading_platform.audit.repository import AuditRepository
    from trading_platform.audit.service import AuditEventName, build_audit_event
    from trading_platform.core.security import hash_password
    from trading_platform.db.models import AuthSession, User

    async with session_factory() as session:
        await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _OWNER_LOCK_KEY})
        existing = await session.execute(select(User.id).where(User.is_owner.is_(True)).limit(1))
        if existing.first() is not None and not recover:
            return False, "an owner account already exists (pass --recover to create another)"

        now = clock.now()
        new_user = User(
            id=uuid.uuid4(),
            email=email,
            password_hash=hash_password(password),
            is_active=True,
            is_owner=True,
            updated_at=now,
        )
        session.add(new_user)
        try:
            await session.flush()
        except IntegrityError:
            await session.rollback()
            if not recover:
                return False, f"a user with email {email} already exists"
            # Recovery for an existing account (e.g. a forgotten password):
            # reset its password, make sure it is an active owner, and
            # revoke every session it had — a lost password may mean a
            # lost/compromised browser too.
            existing_user = (
                await session.execute(select(User).where(User.email == email))
            ).scalar_one_or_none()
            if existing_user is None:  # vanished between the two statements
                return False, f"a user with email {email} already exists"
            existing_user.password_hash = hash_password(password)
            existing_user.is_owner = True
            existing_user.is_active = True
            existing_user.updated_at = now
            await session.execute(
                update(AuthSession)
                .where(AuthSession.user_id == existing_user.id, AuthSession.revoked_at.is_(None))
                .values(revoked_at=now)
            )
            AuditRepository(session).add(
                build_audit_event(
                    AuditEventName.OWNER_RECOVERED,
                    occurred_at=now,
                    outcome="success",
                    severity="warning",
                    actor_type=actor_type,
                    actor_user_id=existing_user.id,
                    resource_type="user",
                    resource_id=str(existing_user.id),
                    metadata={"email": email},
                )
            )
            await session.commit()
            return True, f"owner account recovered ({email}); its sessions were revoked"

        # M1.8.3 step 6: "emit audit event with no password content" —
        # build_audit_event never receives the password or its hash,
        # only the new user's id/email.
        AuditRepository(session).add(
            build_audit_event(
                AuditEventName.OWNER_CREATED,
                occurred_at=now,
                outcome="success",
                severity="info",
                actor_type=actor_type,
                actor_user_id=new_user.id,
                resource_type="user",
                resource_id=str(new_user.id),
                metadata={"email": email},
            )
        )
        await session.commit()

    return True, f"owner account created ({email})"
