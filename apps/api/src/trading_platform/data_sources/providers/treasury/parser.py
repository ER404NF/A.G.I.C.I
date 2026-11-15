"""Parse the US Treasury daily par yield curve CSV (M0.14).

Uses the stdlib `csv` module — no pandas/numpy dependency for a single
small CSV parse (spec/milestones/M01.md M1.5.1: don't add pandas/numpy
unless a specific test requires them).
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date, datetime

#: Maps the Treasury CSV's column headers to spec/milestones/M00.md M0.14's
#: canonical tenor codes. Bank-discount/coupon-equivalent short-bill columns
#: are intentionally not mapped — M0.14 only lists the standard maturities.
TENOR_COLUMN_MAP = {
    "1 Mo": "1M",
    "1.5 Mo": "1.5M",
    "2 Mo": "2M",
    "3 Mo": "3M",
    "4 Mo": "4M",
    "6 Mo": "6M",
    "1 Yr": "1Y",
    "2 Yr": "2Y",
    "3 Yr": "3Y",
    "5 Yr": "5Y",
    "7 Yr": "7Y",
    "10 Yr": "10Y",
    "20 Yr": "20Y",
    "30 Yr": "30Y",
}


@dataclass
class TreasuryCsvRow:
    row_date: date
    yields_by_tenor: dict[str, float]


def parse_treasury_csv(csv_text: str) -> list[TreasuryCsvRow]:
    reader = csv.DictReader(io.StringIO(csv_text))
    rows: list[TreasuryCsvRow] = []
    for raw_row in reader:
        row_date = datetime.strptime(raw_row["Date"], "%m/%d/%Y").date()
        yields_by_tenor: dict[str, float] = {}
        for header, tenor in TENOR_COLUMN_MAP.items():
            raw_value = raw_row.get(header)
            if raw_value is None or raw_value.strip() == "":
                continue
            yields_by_tenor[tenor] = float(raw_value)
        rows.append(TreasuryCsvRow(row_date=row_date, yields_by_tenor=yields_by_tenor))
    return rows
