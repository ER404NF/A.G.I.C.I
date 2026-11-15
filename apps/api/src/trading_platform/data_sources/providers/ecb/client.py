"""ECB provider facade, composing `rest.py` + `parser.py` + `mapper.py`."""

from __future__ import annotations

from datetime import date

from trading_platform.data_sources.contracts import MacroObservation
from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.providers.ecb.mapper import map_row
from trading_platform.data_sources.providers.ecb.parser import parse_sdmx_json
from trading_platform.data_sources.providers.ecb.rest import EcbRestClient

__all__ = ["EcbFxProvider"]


class EcbFxProvider:
    def __init__(self, *, rest_client: EcbRestClient | None = None) -> None:
        self._rest = rest_client or EcbRestClient()

    def close(self) -> None:
        self._rest.close()

    def __enter__(self) -> EcbFxProvider:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def health(self) -> ProviderHealth:
        return self._rest.health()

    def get_daily_fx(
        self,
        currencies: list[str],
        *,
        start_period: date | None = None,
        end_period: date | None = None,
        retrieved_at: date,
    ) -> list[MacroObservation]:
        payload = self._rest.get_daily_fx(
            currencies, start_period=start_period, end_period=end_period
        )
        rows = parse_sdmx_json(payload)
        return [map_row(row, retrieved_at=retrieved_at) for row in rows]
