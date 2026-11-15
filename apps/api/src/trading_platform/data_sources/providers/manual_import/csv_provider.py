"""`manual_csv` provider: `ohlcv_v1` schema.

M0.28 defines the manifest format but not the CSV column layout itself.
`ohlcv_v1` here means the minimal, documented interpretation: a header
row `date,open,high,low,close,volume` — flagged as an interpretation
(like the GDELT URL-normalization rules), not a spec-mandated exact
format, since none is given.
"""

from __future__ import annotations

import csv
from datetime import UTC, datetime, timedelta
from pathlib import Path

from trading_platform.data_sources.contracts import OHLCVBar
from trading_platform.data_sources.providers.manual_import.manifest import ImportManifest

REQUIRED_COLUMNS = ("date", "open", "high", "low", "close", "volume")


def load_ohlcv_v1_csv(
    csv_path: Path,
    manifest: ImportManifest,
    *,
    instrument_id: str,
    received_at: datetime,
) -> list[OHLCVBar]:
    if manifest.schema_name != "ohlcv_v1":
        raise ValueError(
            f"load_ohlcv_v1_csv requires schema_name='ohlcv_v1', got {manifest.schema_name!r}"
        )

    with csv_path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"CSV is missing required ohlcv_v1 columns: {missing}")

        bars: list[OHLCVBar] = []
        for row in reader:
            bar_start = datetime.strptime(row["date"], "%Y-%m-%d").replace(tzinfo=UTC)
            bars.append(
                OHLCVBar(
                    instrument_id=instrument_id,
                    timeframe="1Day",
                    bar_start=bar_start,
                    bar_end=bar_start + timedelta(days=1),
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=float(row["volume"]),
                    adjustment=manifest.adjustment,
                    source="manual_csv",
                    received_at=received_at,
                )
            )
    return bars
