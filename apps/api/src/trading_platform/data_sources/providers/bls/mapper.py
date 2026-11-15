"""Map raw BLS datapoints to the canonical MacroObservation contract.

BLS's basic timeseries endpoint does not expose vintage/revision windows
the way ALFRED does; each observation is "the currently known value as of
ingestion, valid until further notice." `ingested_at` is therefore a
required argument (never defaulted) rather than silently stamped with
`datetime.now()` inside the mapper — consistent with how the SEC adapter
requires an explicit `observed_at` (M0.8.9).
"""

from __future__ import annotations

import re
from datetime import date

from trading_platform.data_sources.contracts import MacroObservation
from trading_platform.data_sources.providers.bls.models import BlsDatapoint

_OPEN_ENDED_VINTAGE = date(9999, 12, 31)
_MONTHLY_PERIOD_RE = re.compile(r"^M(0[1-9]|1[0-2])$")


def period_to_date(year: str, period: str) -> date:
    """Only monthly periods (M01-M12) are supported for now.

    BLS also uses M13 (annual average), Q01-Q04 (quarterly), S01/S02
    (semiannual) and A01 (annual) period codes; those are not covered by
    M0.11's example request and are intentionally unsupported until a
    task actually needs them, rather than guessed at.
    """
    match = _MONTHLY_PERIOD_RE.match(period)
    if not match:
        raise ValueError(f"unsupported BLS period code: {period!r}")
    return date(int(year), int(match.group(1)), 1)


def map_datapoint(
    *,
    series_id: str,
    datapoint: BlsDatapoint,
    unit: str,
    ingested_at: date,
) -> MacroObservation:
    return MacroObservation(
        series_id=series_id,
        observation_date=period_to_date(datapoint.year, datapoint.period),
        value=float(datapoint.value) if datapoint.value.strip() else None,
        unit=unit,
        vintage_start=ingested_at,
        vintage_end=_OPEN_ENDED_VINTAGE,
        source="bls",
    )
