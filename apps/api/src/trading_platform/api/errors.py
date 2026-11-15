"""Error contract (M1.17): a single JSON envelope for every API error.

Source: spec/milestones/M01.md, M1.17 (Error contract).

This module is deliberately FastAPI-free: it defines the schema, the
stable machine-readable ``ErrorCode``s, and the ``ApiError`` exception
that feature code raises. Wiring it into actual FastAPI exception
handlers (so a raised ``ApiError``/an unhandled exception/a request-
validation failure all render through this envelope) is ``main.py``'s
job (M1.5.3, step 7) — see ``create_app()``'s ``@app.exception_handler``
registrations there.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict

from trading_platform.core.logging import scrub_secret_like_fields


class ErrorCode(StrEnum):
    """Initial error codes (M1.17) — stable and machine-readable."""

    AUTH_REQUIRED = "AUTH_REQUIRED"
    AUTH_FORBIDDEN = "AUTH_FORBIDDEN"
    AUTH_INVALID_CREDENTIALS = "AUTH_INVALID_CREDENTIALS"
    AUTH_SESSION_EXPIRED = "AUTH_SESSION_EXPIRED"
    CSRF_INVALID = "CSRF_INVALID"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    RESOURCE_NOT_FOUND = "RESOURCE_NOT_FOUND"
    CONFLICT = "CONFLICT"
    RATE_LIMITED = "RATE_LIMITED"
    JOB_NOT_FOUND = "JOB_NOT_FOUND"
    WATCHLIST_VERSION_CONFLICT = "WATCHLIST_VERSION_CONFLICT"
    CHART_LAYOUT_VERSION_CONFLICT = "CHART_LAYOUT_VERSION_CONFLICT"
    DRAWING_VERSION_CONFLICT = "DRAWING_VERSION_CONFLICT"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"


DEFAULT_HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.AUTH_REQUIRED: 401,
    ErrorCode.AUTH_FORBIDDEN: 403,
    ErrorCode.AUTH_INVALID_CREDENTIALS: 401,
    ErrorCode.AUTH_SESSION_EXPIRED: 401,
    ErrorCode.CSRF_INVALID: 403,
    ErrorCode.VALIDATION_ERROR: 422,
    ErrorCode.RESOURCE_NOT_FOUND: 404,
    ErrorCode.CONFLICT: 409,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.JOB_NOT_FOUND: 404,
    ErrorCode.WATCHLIST_VERSION_CONFLICT: 409,
    ErrorCode.CHART_LAYOUT_VERSION_CONFLICT: 409,
    ErrorCode.DRAWING_VERSION_CONFLICT: 409,
    ErrorCode.INTERNAL_ERROR: 500,
    ErrorCode.SERVICE_UNAVAILABLE: 503,
}

_SAFE_INTERNAL_ERROR_MESSAGE = "An unexpected error occurred. Please try again or contact support."


class ErrorBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: ErrorCode
    message: str
    request_id: str | None = None
    details: dict[str, Any] | None = None


class ErrorEnvelope(BaseModel):
    """Exact shape from M1.17: ``{"error": {...}}``."""

    model_config = ConfigDict(extra="forbid")

    error: ErrorBody


class ApiError(Exception):
    """Raise this from feature code to produce a spec-shaped error
    response. ``details`` is scrubbed of secret-looking fields on
    construction — "secrets never appear in details" is enforced here,
    not left to callers to remember."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = scrub_secret_like_fields(details) if details else None
        self.status_code = status_code if status_code is not None else DEFAULT_HTTP_STATUS[code]

    def to_envelope(self, request_id: str | None = None) -> ErrorEnvelope:
        return ErrorEnvelope(
            error=ErrorBody(
                code=self.code,
                message=self.message,
                request_id=request_id,
                details=self.details,
            )
        )


def internal_error_envelope(request_id: str | None = None) -> ErrorEnvelope:
    """The envelope for any *unhandled* exception.

    Never echoes the underlying exception's message or traceback —
    M1.17's "stack traces never sent to clients" rule holds even when
    feature code didn't raise an ``ApiError`` at all.
    """

    return ErrorEnvelope(
        error=ErrorBody(
            code=ErrorCode.INTERNAL_ERROR,
            message=_SAFE_INTERNAL_ERROR_MESSAGE,
            request_id=request_id,
            details=None,
        )
    )
