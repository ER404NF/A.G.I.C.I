from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from trading_platform.data_sources.providers.manual_import.csv_provider import load_ohlcv_v1_csv
from trading_platform.data_sources.providers.manual_import.manifest import ImportManifest

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "manual_import"


def _manifest() -> ImportManifest:
    return ImportManifest(
        provider="manual_csv",
        source_name="BorsaIstanbulUserDownload",
        asset_class="equity",
        market="BIST",
        schema="ohlcv_v1",
        symbol="THYAO",
        currency="TRY",
        adjustment="RAW",
        timezone="Europe/Istanbul",
        first_row_date=date(2026, 9, 9),
        last_row_date=date(2026, 9, 10),
    )


def test_load_ohlcv_v1_csv_produces_canonical_bars() -> None:
    bars = load_ohlcv_v1_csv(
        FIXTURES / "bist_daily_bars.csv",
        _manifest(),
        instrument_id="TR:BIST:THYAO",
        received_at=datetime(2026, 9, 10, tzinfo=UTC),
    )
    assert len(bars) == 2
    assert bars[0].source == "manual_csv"
    assert bars[0].open == 255.10
    assert bars[0].bar_start == datetime(2026, 9, 9, tzinfo=UTC)


def test_load_ohlcv_v1_csv_rejects_wrong_schema_name() -> None:
    # Simulate a manifest for a different (unimplemented) schema being passed in by mistake.
    # Bypasses ImportManifest's own validator (which would reject "manual_json_v1" up front)
    # specifically to test load_ohlcv_v1_csv's own defensive check.
    wrong_schema_manifest = _manifest()
    wrong_schema_manifest.schema_name = "manual_json_v1"
    with pytest.raises(ValueError, match="ohlcv_v1"):
        load_ohlcv_v1_csv(
            FIXTURES / "bist_daily_bars.csv",
            wrong_schema_manifest,
            instrument_id="TR:BIST:THYAO",
            received_at=datetime(2026, 9, 10, tzinfo=UTC),
        )
