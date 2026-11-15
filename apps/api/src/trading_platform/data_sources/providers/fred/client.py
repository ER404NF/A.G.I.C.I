"""FRED/ALFRED provider facade, composing `rest.py` + `mapper.py`.

Only this object should be held by other code (spec/milestones/M01.md
M1.3 Repository rule).
"""

from __future__ import annotations

from datetime import date

from trading_platform.data_sources.contracts import MacroObservation
from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.providers.fred.mapper import map_observation
from trading_platform.data_sources.providers.fred.rest import FredQueryMode, FredRestClient

__all__ = ["FredMacroDataProvider", "FredQueryMode"]


class FredMacroDataProvider:
    def __init__(self, api_key: str, *, rest_client: FredRestClient | None = None) -> None:
        self._rest = rest_client or FredRestClient(api_key)

    def close(self) -> None:
        self._rest.close()

    def __enter__(self) -> FredMacroDataProvider:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def health(self) -> ProviderHealth:
        return self._rest.health()

    def get_revised_research_observations(
        self, series_id: str, *, unit: str
    ) -> list[MacroObservation]:
        """Today's revised view — for exploratory research, never for a promotion-grade backtest."""
        raw = self._rest.get_series_observations(series_id, mode=FredQueryMode.REVISED_RESEARCH)
        return [map_observation(series_id=series_id, raw=r, unit=unit) for r in raw]

    def get_point_in_time_observations(
        self, series_id: str, *, unit: str, as_of: date
    ) -> list[MacroObservation]:
        """Only what was known as of `as_of` — required for promotion-grade backtests (M0.10.5)."""
        raw = self._rest.get_series_observations(
            series_id, mode=FredQueryMode.POINT_IN_TIME, as_of=as_of
        )
        return [map_observation(series_id=series_id, raw=r, unit=unit) for r in raw]
