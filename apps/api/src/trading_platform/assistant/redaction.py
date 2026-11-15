"""Keeping credentials out of text that is logged, stored or shown (M10.5, SECURITY).

A credential can leak through a header, an error message, a log line or a repr. The provider layer
never builds such text from a raw header or a response body, and this module is the second line:
whatever text is about to be written is passed through ``redact`` with the secrets this process
knows, and through a pattern for the credential shapes it does not know about.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

REDACTED = "[REDACTED]"

# an HTTP bearer credential, and the shape of an NVIDIA API key ("nvapi-...")
_BEARER = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}")
_NVIDIA_KEY = re.compile(r"\bnvapi-[A-Za-z0-9_-]{8,}")
_SENSITIVE_HEADERS = frozenset(
    {"authorization", "proxy-authorization", "x-api-key", "api-key", "cookie", "set-cookie"}
)
_MIN_SECRET = 6  # shorter values would redact ordinary words


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    """``text`` with every known secret, bearer credential and key-shaped token replaced."""

    for secret in sorted((s for s in secrets if len(s) >= _MIN_SECRET), key=len, reverse=True):
        text = text.replace(secret, REDACTED)
    text = _BEARER.sub(rf"\1 {REDACTED}", text)
    return _NVIDIA_KEY.sub(REDACTED, text)


def safe_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """A copy of ``headers`` that is safe to log: credential-carrying headers are masked."""

    return {
        name: REDACTED if name.lower() in _SENSITIVE_HEADERS else value
        for name, value in headers.items()
    }
