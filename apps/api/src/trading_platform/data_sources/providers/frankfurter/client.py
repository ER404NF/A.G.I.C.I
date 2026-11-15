"""Frankfurter provider facade, composing `rest.py` + `mapper.py`."""

from __future__ import annotations

from datetime import date

from trading_platform.data_sources.contracts import MacroObservation
from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.providers.frankfurter.mapper import map_rate
from trading_platform.data_sources.providers.frankfurter.rest import FrankfurterRestClient

__all__ = ["FrankfurterFxProvider"]


class FrankfurterFxProvider:
    def __init__(self, *, rest_client: FrankfurterRestClient | None = None) -> None:
        self._rest = rest_client or FrankfurterRestClient()

    def close(self) -> None:
        self._rest.close()

    def __enter__(self) -> FrankfurterFxProvider:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def health(self) -> ProviderHealth:
        return self._rest.health()

    def get_all_rates(self, *, base: str, retrieved_at: date) -> list[MacroObservation]:
        rates = self._rest.get_all_rates(base=base)
        return [map_rate(r, retrieved_at=retrieved_at) for r in rates]

    def get_rate(
        self, base: str, quote: str, *, as_of: date | None = None, retrieved_at: date
    ) -> MacroObservation:
        rate = self._rest.get_rate(base, quote, as_of=as_of)
        return map_rate(rate, retrieved_at=retrieved_at)
