"""Map parsed ECB FX rows to the canonical MacroObservation contract.

Unlike M0.14 (Treasury), M0.15 defines no JSON schema of its own for FX
reference rates, so this reuses `MacroObservation` rather than inventing
a new contract (spec/CONTRACTS.md contract rule): each currency's daily
rate becomes a `series_id` of `ECB_FX_{CCY}_EUR`. `retrieved_at` is
required (never defaulted) since ECB reference rates carry no
vintage/revision metadata of their own — same discipline as the BLS
adapter's `ingested_at`.
"""

from __future__ import annotations

from datetime import date

from trading_platform.data_sources.contracts import MacroObservation
from trading_platform.data_sources.providers.ecb.parser import EcbFxRow

_OPEN_ENDED_VINTAGE = date(9999, 12, 31)


def map_row(row: EcbFxRow, *, retrieved_at: date) -> MacroObservation:
    return MacroObservation(
        series_id=f"ECB_FX_{row.currency}_EUR",
        observation_date=row.observation_date,
        value=row.value,
        unit=f"{row.currency} per EUR",
        vintage_start=retrieved_at,
        vintage_end=_OPEN_ENDED_VINTAGE,
        source="ecb",
    )
