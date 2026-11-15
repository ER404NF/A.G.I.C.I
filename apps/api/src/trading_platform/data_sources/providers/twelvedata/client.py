"""Twelve Data provider facade: a quota-aware, optional fallback for intraday bars (M0.17).

Only this object should be held by other code (spec/milestones/M01.md M1.3 Repository rule). Every
request spends credits from the budget first; a non-critical request is refused once the daily
reserve is reached, and the refusal is an exception, never a silent skip.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from trading_platform.data_sources.contracts import OHLCVBar
from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.providers.twelvedata.mapper import map_bars
from trading_platform.data_sources.providers.twelvedata.models import TdApiUsage
from trading_platform.data_sources.providers.twelvedata.rest import TwelveDataRestClient

__all__ = ["TwelveDataBars", "TwelveDataMarketDataProvider"]


@dataclass(frozen=True)
class TwelveDataBars:
    bars: list[OHLCVBar]
    volume_available: bool  # False: the zeros in ``volume`` mean "not provided", not "no trades"


class TwelveDataMarketDataProvider:
    def __init__(self, api_key: str, *, rest_client: TwelveDataRestClient | None = None) -> None:
        self._rest = rest_client or TwelveDataRestClient(api_key)

    def close(self) -> None:
        self._rest.close()

    def __enter__(self) -> TwelveDataMarketDataProvider:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def status(self) -> str:
        """``UP`` or ``DEGRADED_QUOTA`` (M0.17), from the local budget."""

        return self._rest.budget.status

    def health(self) -> ProviderHealth:
        return self._rest.health()

    def usage(self) -> TdApiUsage:
        return self._rest.get_api_usage()

    def get_bars(
        self,
        instrument_id: str,
        symbol: str,
        interval: str,
        *,
        outputsize: int = 30,
        start_date: str | None = None,
        end_date: str | None = None,
        critical: bool = False,
    ) -> TwelveDataBars:
        series = self._rest.get_time_series(
            symbol,
            interval,
            outputsize=outputsize,
            start_date=start_date,
            end_date=end_date,
            critical=critical,
        )
        bars, volume_available = map_bars(
            series, instrument_id=instrument_id, received_at=datetime.now(UTC)
        )
        return TwelveDataBars(bars=bars, volume_available=volume_available)
