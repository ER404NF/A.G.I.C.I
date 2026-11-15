"""Sidecar/catalog record contract for locally stored payloads (M1.34).

Source: spec/milestones/M01.md, M1.34 (Local filesystem / dataset
contract): "Every externally obtained payload stored to disk should
later have a sidecar or catalog record with at least" the 7 fields
below. M1 only creates this directory layout/contract — provider
ingestion (actually writing these records alongside real payloads)
comes later, per the same section's own text.

`data/manifests/` (already created, M0.32/M1.4.1) is where these
records are expected to live as JSON/YAML files, one per stored
payload.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator


class DatasetManifest(BaseModel):
    """One sidecar record per externally obtained payload stored under
    ``DATA_ROOT`` (M1.34). Field names follow the spec's list verbatim.
    """

    model_config = ConfigDict(extra="forbid")

    source_id: str
    retrieved_at: datetime
    source_url_or_endpoint_id: str
    request_parameters: dict[str, Any]
    content_hash: str
    license_or_access_class: str
    schema_version: str

    @field_validator("retrieved_at")
    @classmethod
    def _retrieved_at_must_be_timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("retrieved_at must be timezone-aware (M1.16.2 UTC storage)")
        return value


def compute_content_hash(payload: bytes) -> str:
    """SHA-256 hex digest of a stored payload's raw bytes.

    Not itself required by the spec's field list to be any specific
    algorithm, but SHA-256 is the hash already used elsewhere in this
    codebase for content-identity purposes (M1.8.4's session-token
    hashing) — reused here rather than introducing a second convention.
    """

    return hashlib.sha256(payload).hexdigest()
