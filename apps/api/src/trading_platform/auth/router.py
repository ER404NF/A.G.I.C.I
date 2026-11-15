"""``/api/v1/auth`` routes (M1.8.8).

Source: spec/milestones/M01.md, M1.8.5 (cookie policy), M1.8.8.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from trading_platform.api.dependencies import ClientInfo, get_client_info
from trading_platform.auth.dependencies import (
    get_auth_service,
    get_current_user,
    require_csrf,
)
from trading_platform.auth.schemas import LoginRequest, LoginResponse, UserOut
from trading_platform.auth.service import AuthenticatedSession, AuthService
from trading_platform.core.config import Settings, get_settings
from trading_platform.db.models.user import User

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_session_cookies(
    response: Response, settings: Settings, *, session_token: str, csrf_token: str
) -> None:
    """Session cookie: HttpOnly, SameSite=Strict, Path=/, no ``Domain``
    (required for ``__Host-``), ``Secure`` per settings — which
    ``Settings`` already forces on in production (M1.8.5). CSRF cookie:
    script-readable on purpose (the UI echoes it in ``X-CSRF-Token``);
    it is derived from, and reveals nothing about, the session token."""

    max_age = settings.session.absolute_ttl_seconds
    response.set_cookie(
        settings.session.cookie_name,
        session_token,
        max_age=max_age,
        path="/",
        secure=settings.session.cookie_secure,
        httponly=True,
        samesite="strict",
    )
    response.set_cookie(
        settings.session.csrf_cookie_name,
        csrf_token,
        max_age=max_age,
        path="/",
        secure=settings.session.cookie_secure,
        httponly=False,
        samesite="strict",
    )


def _delete_session_cookies(response: Response, settings: Settings) -> None:
    for name, httponly in (
        (settings.session.cookie_name, True),
        (settings.session.csrf_cookie_name, False),
    ):
        response.delete_cookie(
            name,
            path="/",
            secure=settings.session.cookie_secure,
            httponly=httponly,
            samesite="strict",
        )


@router.post("/login", response_model=LoginResponse)
async def login(
    body: LoginRequest,
    response: Response,
    service: Annotated[AuthService, Depends(get_auth_service)],
    settings: Annotated[Settings, Depends(get_settings)],
    client: Annotated[ClientInfo, Depends(get_client_info)],
) -> LoginResponse:
    result = await service.login(
        email=body.email, password=body.password.get_secret_value(), client=client
    )
    _set_session_cookies(
        response, settings, session_token=result.session_token, csrf_token=result.csrf_token
    )
    response.headers["Cache-Control"] = "no-store"
    return LoginResponse(user=UserOut.model_validate(result.user))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    response: Response,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    service: Annotated[AuthService, Depends(get_auth_service)],
    settings: Annotated[Settings, Depends(get_settings)],
    client: Annotated[ClientInfo, Depends(get_client_info)],
) -> None:
    await service.logout(auth, client=client)
    _delete_session_cookies(response, settings)


@router.get("/me", response_model=UserOut)
async def me(response: Response, user: Annotated[User, Depends(get_current_user)]) -> UserOut:
    response.headers["Cache-Control"] = "no-store"
    return UserOut.model_validate(user)
