"""M0.7.4 Authentication headers.

Credentials are received through the caller (dependency injection), never
hard-coded (spec/milestones/M00.md M0.5).
"""

from __future__ import annotations


def build_auth_headers(api_key_id: str, api_secret_key: str) -> dict[str, str]:
    """Build the ``APCA-API-KEY-ID`` / ``APCA-API-SECRET-KEY`` header pair."""
    if not api_key_id or not api_key_id.strip():
        raise ValueError("api_key_id must not be empty")
    if not api_secret_key or not api_secret_key.strip():
        raise ValueError("api_secret_key must not be empty")
    return {
        "APCA-API-KEY-ID": api_key_id,
        "APCA-API-SECRET-KEY": api_secret_key,
    }
