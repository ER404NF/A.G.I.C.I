"""Raw yfinance-shaped row (plain structure, not a pandas DataFrame — see __init__.py)."""

from __future__ import annotations

from datetime import date

from trading_platform.data_sources.raw_model import RawProviderModel


class YfinanceRow(RawProviderModel):
    row_date: date
    open: float
    high: float
    low: float
    close: float
    volume: float
    dividends: float = 0.0
    stock_splits: float = 0.0
