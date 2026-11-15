"""EIA provider facade, composing ``rest.py`` + ``mapper.py``.

Only this object should be held by other code (spec/milestones/M01.md M1.3 Repository rule).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date

from trading_platform.data_sources.contracts import MacroObservation
from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.providers.eia.mapper import map_rows
from trading_platform.data_sources.providers.eia.models import EiaRouteMetadata
from trading_platform.data_sources.providers.eia.rest import EiaRestClient

__all__ = ["EiaEnergyDataProvider"]


class EiaEnergyDataProvider:
    def __init__(self, api_key: str, *, rest_client: EiaRestClient | None = None) -> None:
        self._rest = rest_client or EiaRestClient(api_key)

    def close(self) -> None:
        self._rest.close()

    def __enter__(self) -> EiaEnergyDataProvider:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def health(self) -> ProviderHealth:
        return self._rest.health()

    def describe(self, route: str = "") -> EiaRouteMetadata:
        return self._rest.get_route(route)

    def get_series(
        self,
        route: str,
        *,
        series_id: str,
        value_column: str,
        frequency: str,
        facets: Mapping[str, Sequence[str]] | None = None,
        start: str | None = None,
        end: str | None = None,
        retrieved_at: date,
    ) -> list[MacroObservation]:
        """One EIA series (a route, its facets and one data column) as canonical observations.

        The unit is the one the route's own metadata gives for the column; the route is read first
        so a column the route does not have fails before any rows are fetched.
        """

        metadata = self._rest.get_route(route)
        column = metadata.data.get(value_column)
        if column is None:
            raise ValueError(f"route {route!r} has no data column {value_column!r}")
        _, rows = self._rest.get_data(
            route,
            frequency=frequency,
            columns=[value_column],
            facets=facets,
            start=start,
            end=end,
            descending=False,
        )
        return map_rows(
            rows,
            series_id=series_id,
            value_column=value_column,
            unit=column.units or column.alias or value_column,
            retrieved_at=retrieved_at,
        )
