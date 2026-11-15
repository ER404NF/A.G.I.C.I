from datetime import date

import pytest
from pydantic import ValidationError

from trading_platform.data_sources.contracts import AdjustmentMode
from trading_platform.data_sources.providers.manual_import.manifest import ImportManifest


def _valid_manifest_dict(**overrides: object) -> dict:
    base = dict(
        provider="manual_csv",
        source_name="BorsaIstanbulUserDownload",
        asset_class="equity",
        market="BIST",
        schema="ohlcv_v1",
        symbol="THYAO",
        currency="TRY",
        adjustment="RAW",
        timezone="Europe/Istanbul",
        first_row_date=date(2025, 1, 1),
        last_row_date=date(2026, 9, 10),
        source_url=None,
        notes="Downloaded manually by project owner",
    )
    base.update(overrides)
    return base


def test_import_manifest_accepts_the_specs_own_example() -> None:
    manifest = ImportManifest(**_valid_manifest_dict())
    assert manifest.schema_name == "ohlcv_v1"
    assert manifest.adjustment is AdjustmentMode.RAW


def test_import_manifest_rejects_unsupported_schema() -> None:
    with pytest.raises(ValidationError, match="unsupported import schema"):
        ImportManifest(**_valid_manifest_dict(schema="ohlcv_v2_does_not_exist"))


def test_import_manifest_rejects_inverted_date_range() -> None:
    with pytest.raises(ValidationError, match="last_row_date"):
        ImportManifest(
            **_valid_manifest_dict(first_row_date=date(2026, 9, 10), last_row_date=date(2025, 1, 1))
        )


def test_import_manifest_rejects_unknown_field() -> None:
    with pytest.raises(ValidationError):
        ImportManifest(**_valid_manifest_dict(made_up_field="nope"))
