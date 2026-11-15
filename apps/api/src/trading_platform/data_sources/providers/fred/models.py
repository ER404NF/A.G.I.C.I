"""Raw FRED API response models.

Source: spec/milestones/M00.md M0.10.4 (series observations). FRED
returns missing values as the literal string `"."`, and each observation
carries its own `realtime_start`/`realtime_end` (its vintage window) —
these must survive into the canonical `MacroObservation` (M0.36: missing
values preserved explicitly; vintage/revision fields retained).
"""

from __future__ import annotations

from datetime import date

from trading_platform.data_sources.raw_model import RawProviderModel

MISSING_VALUE_MARKER = "."


class FredRawObservation(RawProviderModel):
    realtime_start: date
    realtime_end: date
    date: date
    value: str


def parse_value(raw_value: str) -> float | None:
    if raw_value == MISSING_VALUE_MARKER:
        return None
    return float(raw_value)
