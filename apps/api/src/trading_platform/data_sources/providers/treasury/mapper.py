"""Map parsed Treasury CSV rows to canonical TreasuryYieldPoint contracts."""

from __future__ import annotations

from trading_platform.data_sources.contracts import TreasuryYieldPoint
from trading_platform.data_sources.providers.treasury.parser import TreasuryCsvRow

CURVE_NAME = "US_TREASURY_PAR"


def map_row(row: TreasuryCsvRow) -> list[TreasuryYieldPoint]:
    return [
        TreasuryYieldPoint(
            curve=CURVE_NAME,
            date=row.row_date,
            tenor=tenor,
            yield_pct=yield_pct,
            source="us_treasury",
        )
        for tenor, yield_pct in row.yields_by_tenor.items()
    ]
