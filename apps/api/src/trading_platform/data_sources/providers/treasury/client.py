"""Treasury provider facade, composing `rest.py` + `parser.py` + `mapper.py`."""

from __future__ import annotations

from trading_platform.data_sources.contracts import TreasuryYieldPoint
from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.providers.treasury.mapper import map_row
from trading_platform.data_sources.providers.treasury.parser import parse_treasury_csv
from trading_platform.data_sources.providers.treasury.rest import TreasuryRestClient

__all__ = ["TreasuryYieldCurveProvider"]


class TreasuryYieldCurveProvider:
    def __init__(self, *, rest_client: TreasuryRestClient | None = None) -> None:
        self._rest = rest_client or TreasuryRestClient()

    def close(self) -> None:
        self._rest.close()

    def __enter__(self) -> TreasuryYieldCurveProvider:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def health(self) -> ProviderHealth:
        return self._rest.health()

    def get_yield_curve(self, year: int) -> list[TreasuryYieldPoint]:
        csv_text = self._rest.get_yield_curve_csv(year)
        rows = parse_treasury_csv(csv_text)
        points: list[TreasuryYieldPoint] = []
        for row in rows:
            points.extend(map_row(row))
        return points
