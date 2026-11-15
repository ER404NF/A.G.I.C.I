"""In-memory stand-ins for the auth persistence layer (tests never need
a live database — see tests/integration/test_cli.py for the same
philosophy). Live SQL behaviour is verified separately against a real
PostgreSQL and recorded in docs/evidence/M01.md."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from trading_platform.api.dependencies import ClientInfo
from trading_platform.core.security import hash_password
from trading_platform.db.models.audit_event import AuditEvent
from trading_platform.db.models.auth_session import AuthSession
from trading_platform.db.models.user import User

T0 = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
PASSWORD = "correct horse battery"


class FakeAuthRepository:
    def __init__(self) -> None:
        self.users: dict[uuid.UUID, User] = {}
        self.sessions: dict[uuid.UUID, AuthSession] = {}
        self.audit: list[AuditEvent] = []

    def add_user(self, email: str = "owner@example.com", **overrides: object) -> User:
        fields: dict[str, object] = {
            "id": uuid.uuid4(),
            "email": email,
            "password_hash": hash_password(PASSWORD),
            "is_active": True,
            "is_owner": True,
            "created_at": T0,
            "updated_at": T0,
            "last_login_at": None,
        }
        fields.update(overrides)
        user = User(**fields)
        self.users[user.id] = user
        return user

    async def get_user_by_email(self, email: str) -> User | None:
        return next((u for u in self.users.values() if u.email == email), None)

    async def get_user_by_id(self, user_id: uuid.UUID) -> User | None:
        return self.users.get(user_id)

    async def get_session_by_token_hash(self, token_hash: str) -> AuthSession | None:
        return next((s for s in self.sessions.values() if s.session_token_hash == token_hash), None)

    def add_session(self, auth_session: AuthSession) -> None:
        self.sessions[auth_session.id] = auth_session

    def add_audit_event(self, event: AuditEvent) -> None:
        self.audit.append(event)

    async def revoke_session(self, session_id: uuid.UUID, when: datetime) -> None:
        session = self.sessions[session_id]
        if session.revoked_at is None:
            session.revoked_at = when


class FakeSession:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.added: list[object] = []

    def add(self, instance: object) -> None:
        self.added.append(instance)

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


def client_info(ip: str | None = "203.0.113.7", **overrides: object) -> ClientInfo:
    fields: dict[str, object] = {
        "ip": ip,
        "user_agent": "pytest-agent/1.0",
        "request_id": str(uuid.uuid4()),
        "origin": None,
        "host": "testserver",
        "scheme": "http",
    }
    fields.update(overrides)
    return ClientInfo(**fields)  # type: ignore[arg-type]


def build_auth_app(settings_factory, **settings_overrides):  # type: ignore[no-untyped-def]
    """The real app with only persistence swapped for the in-memory fakes.

    Returns ``(app, repo, clock, settings)``; one owner user
    (``owner@example.com`` / ``PASSWORD``) already exists.
    """

    from contextlib import asynccontextmanager

    from trading_platform.api.dependencies import get_clock
    from trading_platform.auth.dependencies import get_auth_service, get_auth_service_scope
    from trading_platform.auth.service import AuthService
    from trading_platform.core.clock import FrozenClock
    from trading_platform.main import create_app

    settings = settings_factory(**settings_overrides)
    app = create_app(settings)
    repo = FakeAuthRepository()
    repo.add_user()
    clock = FrozenClock(T0)
    session = FakeSession()

    app.dependency_overrides[get_auth_service] = lambda: AuthService(
        repository=repo,  # type: ignore[arg-type]
        session=session,
        settings=settings,
        clock=clock,
        limiter=app.state.login_rate_limiter,
    )
    app.dependency_overrides[get_clock] = lambda: clock

    @asynccontextmanager
    async def _scope():  # type: ignore[no-untyped-def]
        yield AuthService(
            repository=repo,  # type: ignore[arg-type]
            session=session,
            settings=settings,
            clock=clock,
            limiter=app.state.login_rate_limiter,
        )

    app.dependency_overrides[get_auth_service_scope] = lambda: _scope

    async def _db():  # type: ignore[no-untyped-def]
        yield session

    from trading_platform.api.dependencies import get_db

    app.dependency_overrides[get_db] = _db
    app.state.fake_session = session
    return app, repo, clock, settings
