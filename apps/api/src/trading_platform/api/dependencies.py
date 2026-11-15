"""Shared FastAPI dependencies (M1.3 reserves this module).

Source: spec/milestones/M01.md, M1.7.3 (request-scoped DB session),
M1.16.1 (Clock), M1.18 (request ID).

Each is a plain dependency function so tests can swap any of them via
``app.dependency_overrides`` — the same pattern this app already uses
for ``get_settings``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import HTTPConnection

from trading_platform.core.clock import Clock, SystemClock

_clock: Clock = SystemClock()


def get_clock() -> Clock:
    return _clock


async def get_db(request: HTTPConnection) -> AsyncIterator[AsyncSession]:
    """One ``AsyncSession`` per request from the process-wide factory
    ``main.py``'s lifespan stores on ``app.state``. Never commits —
    the service layer owns the transaction (M1.7.3).

    Same rollback-on-error/always-close contract as ``db/session.py``'s
    ``get_db_session``, written out here rather than delegated to it with
    ``async for``: an exception FastAPI throws into *this* generator at
    its ``yield`` never reaches an inner generator's ``except``, so the
    delegated version silently skipped the rollback (caught by
    ``test_get_db_dependency_yields_and_rolls_back_on_error``)."""

    async with request.app.state.session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


@dataclass(frozen=True)
class ClientInfo:
    """What the server may learn about the caller. Raw values are only
    ever passed through ``hash_client_value`` before storage."""

    ip: str | None
    user_agent: str | None
    request_id: str | None
    origin: str | None
    host: str | None
    scheme: str


def get_client_info(request: HTTPConnection) -> ClientInfo:
    # `request.client.host` is the direct peer. X-Forwarded-For is
    # deliberately NOT trusted: without a known trusted proxy it is
    # attacker-controlled and would let a caller pick their own
    # rate-limit key. Proxy support is a deployment-time addition.
    client = request.client
    return ClientInfo(
        ip=client.host if client else None,
        user_agent=request.headers.get("user-agent"),
        request_id=getattr(request.state, "request_id", None),
        origin=request.headers.get("origin"),
        host=request.headers.get("host"),
        # A WebSocket handshake's Origin is an http(s) origin, so map the
        # ws(s) scheme back before comparing.
        scheme={"ws": "http", "wss": "https"}.get(request.url.scheme, request.url.scheme),
    )
