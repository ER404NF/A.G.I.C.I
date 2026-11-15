"""Provider error model and retry classification (M4.98, M4.99).

An error carries only what is safe to log or show: no request headers, keys or tokens. Whether
it may be retried is decided HERE, from the category, not by each adapter.
"""

from __future__ import annotations

import re
from enum import StrEnum


class ProviderErrorCategory(StrEnum):
    AUTH = "AUTH"
    ENTITLEMENT = "ENTITLEMENT"
    RATE_LIMIT = "RATE_LIMIT"
    NOT_FOUND = "NOT_FOUND"
    INVALID_REQUEST = "INVALID_REQUEST"
    TRANSIENT = "TRANSIENT"
    PARSE = "PARSE"
    SCHEMA = "SCHEMA"
    UNKNOWN = "UNKNOWN"


# Never retried blindly: the request itself is wrong or unauthorized, so repeating it cannot help.
_RETRYABLE = frozenset({ProviderErrorCategory.RATE_LIMIT, ProviderErrorCategory.TRANSIENT})
_MAX_MESSAGE = 300
_SECRET = re.compile(
    r"(?i)\b(authorization|api[-_ ]?key|apca[-_a-z]*|secret|token|password|bearer)\b"
    r"(\s*[:=]\s*|\s+)([^\s,;&]+)"
)
_SCHEME = re.compile(r"(?i)\b(bearer|basic)\s+\S+")
_LONG_TOKEN = re.compile(r"\b[A-Za-z0-9_\-]{32,}\b")


def safe_message(raw: object) -> str:
    """A short message with header-like secrets and long token-looking strings masked."""

    text = str(raw).replace("\r", " ").replace("\n", " ").strip()
    text = _SCHEME.sub("[redacted]", text)  # the scheme word hides the real credential
    text = _SECRET.sub(lambda m: f"{m.group(1)}{m.group(2)}[redacted]", text)
    text = _LONG_TOKEN.sub("[redacted]", text)
    return text[:_MAX_MESSAGE]


class ProviderError(Exception):
    def __init__(
        self,
        provider_id: str,
        category: ProviderErrorCategory,
        message: str,
        *,
        http_status: int | None = None,
        provider_request_id: str | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        self.provider_id = provider_id
        self.category = category
        self.safe_message = safe_message(message)
        self.http_status = http_status
        self.provider_request_id = provider_request_id
        self.retry_after_seconds = retry_after_seconds
        super().__init__(f"{provider_id}: {category.value}: {self.safe_message}")

    @property
    def retryable(self) -> bool:
        return self.category in _RETRYABLE


def category_for_http_status(status: int) -> ProviderErrorCategory:
    if status == 401:
        return ProviderErrorCategory.AUTH
    if status == 403:
        return ProviderErrorCategory.ENTITLEMENT
    if status == 404:
        return ProviderErrorCategory.NOT_FOUND
    if status == 429:
        return ProviderErrorCategory.RATE_LIMIT
    if status in (400, 422):
        return ProviderErrorCategory.INVALID_REQUEST
    if status in (408, 425) or 500 <= status <= 599:
        return ProviderErrorCategory.TRANSIENT
    return ProviderErrorCategory.UNKNOWN


def error_from_http(
    provider_id: str,
    status: int,
    message: str = "",
    *,
    provider_request_id: str | None = None,
    retry_after_seconds: float | None = None,
) -> ProviderError:
    return ProviderError(
        provider_id,
        category_for_http_status(status),
        message or f"HTTP {status}",
        http_status=status,
        provider_request_id=provider_request_id,
        retry_after_seconds=retry_after_seconds,
    )


def error_from_exception(provider_id: str, exc: BaseException) -> ProviderError:
    """Timeouts and dropped connections are transient; anything else is UNKNOWN (not retried)."""

    if isinstance(exc, ProviderError):
        return exc
    if isinstance(exc, (TimeoutError, ConnectionError)):  # ConnectionResetError included
        return ProviderError(provider_id, ProviderErrorCategory.TRANSIENT, type(exc).__name__)
    return ProviderError(provider_id, ProviderErrorCategory.UNKNOWN, type(exc).__name__)
