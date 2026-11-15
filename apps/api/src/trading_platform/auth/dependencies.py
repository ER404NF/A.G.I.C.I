"""Auth dependencies (M1.9 authorization boundary + M1.8.7 CSRF).

Source: spec/milestones/M01.md, M1.9 (``get_current_user``,
``require_owner``) and M1.8.7 (CSRF). API authorization here is
authoritative — frontend route guards are UX only.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import HTTPConnection

from trading_platform.api.dependencies import ClientInfo, get_client_info, get_clock, get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.auth.repository import AuthRepository
from trading_platform.auth.service import AuthenticatedSession, AuthService
from trading_platform.core.clock import Clock
from trading_platform.core.config import Settings, get_settings
from trading_platform.core.rate_limit import InProcessRateLimiter
from trading_platform.core.security import verify_csrf_token
from trading_platform.db.models.user import User

CSRF_HEADER = "X-CSRF-Token"
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def get_login_limiter(request: HTTPConnection) -> InProcessRateLimiter:
    limiter: InProcessRateLimiter = request.app.state.login_rate_limiter
    return limiter


def get_auth_service(
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    clock: Annotated[Clock, Depends(get_clock)],
    limiter: Annotated[InProcessRateLimiter, Depends(get_login_limiter)],
) -> AuthService:
    return AuthService(
        repository=AuthRepository(session),
        session=session,
        settings=settings,
        clock=clock,
        limiter=limiter,
    )


async def get_auth_context(
    request: Request,
    service: Annotated[AuthService, Depends(get_auth_service)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AuthenticatedSession:
    token = request.cookies.get(settings.session.cookie_name)
    if not token:
        raise ApiError(ErrorCode.AUTH_REQUIRED, "Authentication required.")
    return await service.authenticate(token)


async def get_current_user(
    auth: Annotated[AuthenticatedSession, Depends(get_auth_context)],
) -> User:
    return auth.user


async def require_owner(user: Annotated[User, Depends(get_current_user)]) -> User:
    """M1 has exactly two states — unauthenticated, owner-authenticated.
    Business routes depend on this by default (M1.9)."""

    if not user.is_owner:
        raise ApiError(ErrorCode.AUTH_FORBIDDEN, "Forbidden.")
    return user


def _allowed_origins(settings: Settings, client: ClientInfo) -> set[str]:
    allowed = {settings.app_frontend_origin.rstrip("/")}
    if client.host:
        allowed.add(f"{client.scheme}://{client.host}")
    return allowed


def origin_is_allowed(settings: Settings, client: ClientInfo) -> bool:
    """An absent ``Origin`` is allowed (non-browser clients, same-origin
    GETs); a present one must be the configured frontend origin or this
    server's own. Shared by the CSRF check and the WebSocket handshake
    (browsers do not apply CORS to WebSockets, so this is the only
    cross-site-hijacking guard there besides ``SameSite=Strict``)."""

    if client.origin is None:
        return True
    return client.origin.rstrip("/") in _allowed_origins(settings, client)


# A short-lived `AuthService` bound to its own DB session, for callers
# (WebSocket handlers) that must NOT hold a request-scoped session open
# for the life of a long connection.
AuthServiceScope = Callable[[], AbstractAsyncContextManager[AuthService]]


def get_auth_service_scope(
    connection: HTTPConnection,
    settings: Annotated[Settings, Depends(get_settings)],
    clock: Annotated[Clock, Depends(get_clock)],
    limiter: Annotated[InProcessRateLimiter, Depends(get_login_limiter)],
) -> AuthServiceScope:
    session_factory = connection.app.state.session_factory

    @asynccontextmanager
    async def _scope() -> AsyncIterator[AuthService]:
        async with session_factory() as session:
            yield AuthService(
                repository=AuthRepository(session),
                session=session,
                settings=settings,
                clock=clock,
                limiter=limiter,
            )

    return _scope


async def require_csrf(
    request: Request,
    auth: Annotated[AuthenticatedSession, Depends(get_auth_context)],
    service: Annotated[AuthService, Depends(get_auth_service)],
    settings: Annotated[Settings, Depends(get_settings)],
    client: Annotated[ClientInfo, Depends(get_client_info)],
) -> AuthenticatedSession:
    """Synchronizer-style token check (``X-CSRF-Token`` against the value
    bound to this session) plus an Origin check as defense in depth
    (M1.8.7). Safe methods pass untouched — GET/HEAD/OPTIONS stay
    side-effect free."""

    if request.method in _SAFE_METHODS:
        return auth

    if not origin_is_allowed(settings, client):
        await service.record_csrf_rejection(auth, client=client, reason="origin_mismatch")
        raise ApiError(ErrorCode.CSRF_INVALID, "CSRF validation failed.")

    provided = request.headers.get(CSRF_HEADER)
    expected = service.csrf_token_for(auth.session_token)
    if not verify_csrf_token(provided, expected):
        reason = "missing_token" if not provided else "token_mismatch"
        await service.record_csrf_rejection(auth, client=client, reason=reason)
        raise ApiError(ErrorCode.CSRF_INVALID, "CSRF validation failed.")
    return auth
