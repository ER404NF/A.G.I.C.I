"""Raw Twelve Data responses (docs read 2026-11-03: /docs/llms/market-data/time-series.md and
/docs/llms/advanced/api-usage.md, https://twelvedata.com).

Strict types, unknown fields refused (M0.46): prices arrive as strings and a number where the docs
say string (or the reverse) is drift, not something to convert quietly.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from trading_platform.data_sources.raw_model import (
    STRICT_PROVIDER_CONFIG,
    ProviderSchemaDrift,
    RawProviderModel,
)


class TdMeta(RawProviderModel):
    """``meta`` of a time series. Every key the docs list; others are drift."""

    model_config = STRICT_PROVIDER_CONFIG

    symbol: str
    interval: str
    currency: str | None = None
    currency_base: str | None = None
    currency_quote: str | None = None
    exchange_timezone: str | None = None
    exchange: str | None = None
    mic_code: str | None = None
    type: str | None = None


class TdValue(RawProviderModel):
    """One bar: all prices are strings in the docs; ``volume`` is absent for most forex."""

    model_config = STRICT_PROVIDER_CONFIG

    datetime: str
    open: str
    high: str
    low: str
    close: str
    volume: str | None = None
    previous_close: str | None = None


class TdTimeSeries(RawProviderModel):
    model_config = STRICT_PROVIDER_CONFIG

    meta: TdMeta
    values: list[TdValue]
    status: str | None = None


class TdApiUsage(RawProviderModel):
    """``/api_usage``: requests in the last minute and today, against the plan's limits."""

    model_config = STRICT_PROVIDER_CONFIG

    timestamp: str
    current_usage: int
    plan_limit: int
    daily_usage: int | None = None
    plan_daily_limit: int | None = None
    plan_category: str | None = None


def parse_time_series(body: dict[str, Any]) -> TdTimeSeries:
    try:
        return TdTimeSeries.model_validate(body)
    except ValidationError as exc:
        raise ProviderSchemaDrift("twelve_data", "time_series", exc) from None


def parse_api_usage(body: dict[str, Any]) -> TdApiUsage:
    try:
        return TdApiUsage.model_validate(body)
    except ValidationError as exc:
        raise ProviderSchemaDrift("twelve_data", "api_usage", exc) from None
