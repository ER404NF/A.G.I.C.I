"""M1.7.3: session factory + the ``get_db_session`` dependency generator.

The exception/rollback test uses a fake session rather than a real
SQLAlchemy ``AsyncSession`` against a live database (none exists in
this environment) — it verifies *this module's own* control flow
(yield once, roll back and close on error), not SQLAlchemy's internal
transaction machinery.
"""

from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from trading_platform.db.session import create_session_factory, get_db_session


class _FakeSession:
    def __init__(self) -> None:
        self.rollback = AsyncMock()
        self.closed = False

    async def __aenter__(self) -> "_FakeSession":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        self.closed = True
        return False


async def test_create_session_factory_binds_to_the_given_engine() -> None:
    engine = create_async_engine("postgresql+psycopg://u:p@h:5432/d")
    try:
        factory = create_session_factory(engine)
        assert isinstance(factory, async_sessionmaker)
        session = factory()
        try:
            assert isinstance(session, AsyncSession)
            assert session.bind is engine
        finally:
            await session.close()
    finally:
        await engine.dispose()


async def test_get_db_session_yields_exactly_one_session_and_closes() -> None:
    fake = _FakeSession()
    got = None
    async for session in get_db_session(lambda: fake):
        got = session
    assert got is fake
    assert fake.closed is True
    fake.rollback.assert_not_awaited()


async def test_get_db_session_rolls_back_and_reraises_on_exception() -> None:
    fake = _FakeSession()
    gen = get_db_session(lambda: fake)
    session = await gen.__anext__()
    assert session is fake

    with pytest.raises(ValueError, match="boom"):
        await gen.athrow(ValueError("boom"))

    fake.rollback.assert_awaited_once()
    assert fake.closed is True
