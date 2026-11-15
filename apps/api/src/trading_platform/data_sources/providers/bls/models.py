"""Raw BLS Public Data API v2 response models (M0.11.3 example request)."""

from __future__ import annotations

from trading_platform.data_sources.raw_model import RawProviderModel


class BlsDatapoint(RawProviderModel):
    year: str
    period: str
    periodName: str
    value: str


class BlsSeries(RawProviderModel):
    seriesID: str
    data: list[BlsDatapoint]


class BlsResults(RawProviderModel):
    series: list[BlsSeries] = []


class BlsResponse(RawProviderModel):
    status: str
    responseTime: int | None = None
    message: list[str] = []
    Results: BlsResults = BlsResults()
