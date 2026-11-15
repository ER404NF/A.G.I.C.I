"""M1.23: ``AuditRepository`` — unit (fake session) and real PostgreSQL."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tests.integration.conftest import Factory
from trading_platform.audit.repository import MAX_LIST_LIMIT, AuditRepository
from trading_platform.audit.service import AuditEventName, build_audit_event

T0 = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


def _event(name: AuditEventName, minutes: int = 0):
    return build_audit_event(
        name,
        occurred_at=T0 + timedelta(minutes=minutes),
        outcome="success",
        severity="info",
        actor_type="user",
        metadata={"n": minutes},
    )


def test_add_only_stages_the_event_and_never_commits() -> None:
    class _Session:
        def __init__(self) -> None:
            self.added: list[object] = []
            self.committed = False

        def add(self, obj: object) -> None:
            self.added.append(obj)

        async def commit(self) -> None:  # pragma: no cover - must never be called
            self.committed = True

    session = _Session()
    event = _event(AuditEventName.LOGOUT)
    AuditRepository(session).add(event)  # type: ignore[arg-type]
    assert session.added == [event]
    assert session.committed is False


async def test_events_round_trip_newest_first_with_filters(factory: Factory) -> None:
    async with factory() as session:
        repo = AuditRepository(session)
        repo.add(_event(AuditEventName.LOGIN_SUCCEEDED, 1))
        repo.add(_event(AuditEventName.LOGOUT, 2))
        repo.add(_event(AuditEventName.LOGIN_FAILED, 3))
        await session.commit()

    async with factory() as session:
        repo = AuditRepository(session)
        everything = await repo.list_recent()
        assert [e.operation for e in everything] == ["failed", "logout", "succeeded"]
        assert everything[0].metadata_ == {"n": 3}

        logins = await repo.list_recent(category="login")
        assert {e.operation for e in logins} == {"succeeded", "failed"}
        only_failed = await repo.list_recent(category="login", operation="failed")
        assert [e.operation for e in only_failed] == ["failed"]
        assert len(await repo.list_recent(limit=2)) == 2


async def test_limit_is_clamped(factory: Factory) -> None:
    async with factory() as session:
        repo = AuditRepository(session)
        repo.add(_event(AuditEventName.LOGOUT))
        await session.commit()
        assert len(await repo.list_recent(limit=0)) == 1  # floor of 1
        assert len(await repo.list_recent(limit=10**9)) == 1  # capped, not unbounded
    assert MAX_LIST_LIMIT == 1000


async def test_an_uncommitted_event_disappears_on_rollback(factory: Factory) -> None:
    """The audit row shares the caller's transaction — rolled back together."""

    async with factory() as session:
        AuditRepository(session).add(_event(AuditEventName.LOGOUT))
        await session.flush()
        await session.rollback()
    async with factory() as session:
        assert list(await AuditRepository(session).list_recent()) == []
