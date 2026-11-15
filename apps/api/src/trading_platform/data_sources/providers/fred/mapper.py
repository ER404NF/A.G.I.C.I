"""Map raw FRED observations to the canonical MacroObservation contract.

`unit` is supplied by the caller rather than fetched from FRED's series
metadata endpoint (`fred/series`), which is out of scope for M0.10.4
(series observations only) — the initial series catalog (M0.10.6) is
expected to carry each series' unit/frequency alongside its series id.
"""

from __future__ import annotations

from trading_platform.data_sources.contracts import MacroObservation
from trading_platform.data_sources.providers.fred.models import FredRawObservation, parse_value


def map_observation(
    *,
    series_id: str,
    raw: FredRawObservation,
    unit: str,
) -> MacroObservation:
    return MacroObservation(
        series_id=series_id,
        observation_date=raw.date,
        value=parse_value(raw.value),
        unit=unit,
        vintage_start=raw.realtime_start,
        vintage_end=raw.realtime_end,
        source="fred",
    )
