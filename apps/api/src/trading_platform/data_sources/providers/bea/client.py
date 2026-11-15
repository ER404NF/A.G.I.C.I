"""BEA provider facade, composing ``rest.py`` + ``mapper.py``.

Only this object should be held by other code (spec/milestones/M01.md M1.3 Repository rule).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from trading_platform.data_sources.contracts import MacroObservation
from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.providers.bea.mapper import map_nipa_row
from trading_platform.data_sources.providers.bea.rest import BeaRestClient

__all__ = ["BeaMacroDataProvider"]


class BeaMacroDataProvider:
    def __init__(self, user_id: str, *, rest_client: BeaRestClient | None = None) -> None:
        self._rest = rest_client or BeaRestClient(user_id)

    def close(self) -> None:
        self._rest.close()

    def __enter__(self) -> BeaMacroDataProvider:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def health(self) -> ProviderHealth:
        return self._rest.health()

    def get_nipa_observations(
        self,
        table_name: str,
        *,
        frequency: Sequence[str],
        years: Sequence[int],
        retrieved_at: date,
    ) -> list[MacroObservation]:
        """One NIPA table (e.g. ``T10101``, real GDP percent change) as canonical observations."""

        results = self._rest.get_nipa(table_name, frequency=frequency, years=years)
        return [map_nipa_row(row, retrieved_at=retrieved_at) for row in results.Data]
