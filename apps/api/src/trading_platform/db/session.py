"""Async session factory + request-scoped session dependency (M1.7.3).

Source: spec/milestones/M01.md, M1.7.3 (Required database functions).

Rules from the same section, enforced by this module's own behavior,
not left to callers to remember: repositories do not call ``commit()``
unless explicitly designed to own the transaction; the service layer
controls commit/rollback. ``get_db_session()`` itself only rolls back
on an unhandled exception and always closes — it never commits, so a
service that forgets to commit fails safe (no partial write silently
persists).

``get_db_session`` takes ``session_factory`` as an explicit parameter
rather than the spec pseudocode's zero-argument
``async def get_db_session() -> AsyncIterator[AsyncSession]``: a real
FastAPI dependency needs the factory injected (typically via a nested
``Depends``, wired once ``main.py`` creates one engine/factory per
process at startup) rather than reaching for global state.
``main.py``'s lifespan creates the engine and this factory
(``app.state.session_factory``); ``api/dependencies.get_db`` is the
request-scoped dependency the ``auth`` routes use. ``get_db`` restates
this function's rollback-on-error contract inline rather than
delegating (an exception thrown into a delegating generator never
reaches the inner one's ``except`` — see its docstring).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """``expire_on_commit=False``: attributes already loaded on a model
    stay readable after commit — the common FastAPI pattern, since a
    response is usually serialized right after the request's commit.
    """

    return async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def get_db_session(
    session_factory: Callable[[], AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
