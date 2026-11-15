"""BLS provider facade, composing `rest.py` + `mapper.py`."""

from __future__ import annotations

from datetime import date

from trading_platform.data_sources.contracts import MacroObservation
from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.providers.bls.mapper import map_datapoint
from trading_platform.data_sources.providers.bls.rest import BlsRestClient

__all__ = ["BlsLaborDataProvider"]


class BlsLaborDataProvider:
    def __init__(
        self, *, registration_key: str | None = None, rest_client: BlsRestClient | None = None
    ) -> None:
        self._rest = rest_client or BlsRestClient(registration_key=registration_key)

    def close(self) -> None:
        self._rest.close()

    def __enter__(self) -> BlsLaborDataProvider:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def health(self) -> ProviderHealth:
        return self._rest.health()

    def get_observations(
        self,
        series_id: str,
        *,
        start_year: int,
        end_year: int,
        unit: str,
        ingested_at: date,
    ) -> list[MacroObservation]:
        response = self._rest.get_timeseries([series_id], start_year=start_year, end_year=end_year)
        if not response.Results.series:
            return []
        datapoints = response.Results.series[0].data
        return [
            map_datapoint(series_id=series_id, datapoint=dp, unit=unit, ingested_at=ingested_at)
            for dp in datapoints
        ]
