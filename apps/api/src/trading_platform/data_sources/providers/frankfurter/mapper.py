"""Map raw Frankfurter rates to the canonical MacroObservation contract.

`source="frankfurter"` always, never `"ecb"` — this is an aggregator and
must retain its own provenance (M0.16) even though it republishes
central-bank data.
"""

from __future__ import annotations

from datetime import date

from trading_platform.data_sources.contracts import MacroObservation
from trading_platform.data_sources.providers.frankfurter.models import FrankfurterRate

_OPEN_ENDED_VINTAGE = date(9999, 12, 31)


def map_rate(rate: FrankfurterRate, *, retrieved_at: date) -> MacroObservation:
    return MacroObservation(
        series_id=f"FRANKFURTER_FX_{rate.quote}_{rate.base}",
        observation_date=rate.date,
        value=rate.rate,
        unit=f"{rate.quote} per {rate.base}",
        vintage_start=retrieved_at,
        vintage_end=_OPEN_ENDED_VINTAGE,
        source="frankfurter",
    )
