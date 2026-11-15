"""M1.34: the local filesystem / dataset sidecar contract."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from trading_platform.data_sources.dataset_manifest import (
    DatasetManifest,
    compute_content_hash,
)


def _valid_kwargs() -> dict:
    return {
        "source_id": "alpaca_iex",
        "retrieved_at": datetime(2026, 1, 1, tzinfo=UTC),
        "source_url_or_endpoint_id": "alpaca:v2:bars",
        "request_parameters": {"symbol": "AAPL", "timeframe": "1Day"},
        "content_hash": compute_content_hash(b"payload bytes"),
        "license_or_access_class": "vendor-licensed",
        "schema_version": "1",
    }


def test_dataset_manifest_accepts_all_seven_required_fields() -> None:
    manifest = DatasetManifest(**_valid_kwargs())
    assert manifest.source_id == "alpaca_iex"
    assert manifest.request_parameters == {"symbol": "AAPL", "timeframe": "1Day"}


def test_dataset_manifest_rejects_a_naive_retrieved_at() -> None:
    kwargs = _valid_kwargs()
    kwargs["retrieved_at"] = datetime(2026, 1, 1)
    with pytest.raises(ValidationError, match="timezone-aware"):
        DatasetManifest(**kwargs)


def test_dataset_manifest_rejects_unknown_fields() -> None:
    kwargs = _valid_kwargs()
    kwargs["extra_field"] = "not allowed"
    with pytest.raises(ValidationError):
        DatasetManifest(**kwargs)


@pytest.mark.parametrize(
    "missing_field",
    [
        "source_id",
        "retrieved_at",
        "source_url_or_endpoint_id",
        "request_parameters",
        "content_hash",
        "license_or_access_class",
        "schema_version",
    ],
)
def test_dataset_manifest_requires_every_field(missing_field: str) -> None:
    kwargs = _valid_kwargs()
    del kwargs[missing_field]
    with pytest.raises(ValidationError):
        DatasetManifest(**kwargs)


def test_compute_content_hash_is_deterministic() -> None:
    assert compute_content_hash(b"same bytes") == compute_content_hash(b"same bytes")


def test_compute_content_hash_differs_for_different_payloads() -> None:
    assert compute_content_hash(b"payload a") != compute_content_hash(b"payload b")


def test_compute_content_hash_is_sha256_hex() -> None:
    digest = compute_content_hash(b"x")
    assert len(digest) == 64
    int(digest, 16)  # raises ValueError if not valid hex


def test_dataset_manifest_round_trips_through_json() -> None:
    manifest = DatasetManifest(**_valid_kwargs())
    restored = DatasetManifest.model_validate_json(manifest.model_dump_json())
    assert restored == manifest
