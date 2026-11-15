"""
The live yfinance shim (M0.27): daily bars for personal research, off unless asked for.

yfinance is an unofficial, unaffiliated wrapper of Yahoo Finance endpoints (its own documentation
says: research and educational use, personal use, endpoints may change). So:

* it is an OPTIONAL dependency (``uv sync --extra research-fallback``), imported only when a
  download is made, and the provider refuses to be built unless ``enabled=True`` is passed on
  purpose;
* what comes back is labelled ``TIER_D_UNOFFICIAL_RESEARCH`` (the mapper's source and trust class)
  and, with ``auto_adjust`` on, ``PROVIDER_ADJUSTED_UNKNOWN`` - never a stronger claim;
* a changed payload (a missing column, a non-numeric price) makes the provider DOWN with a named
  reason instead of a guessed bar (M0.46: "yfinance schema/API break: provider becomes DOWN; never
  break the canonical API contract"); a row with a missing price is dropped and COUNTED, not filled;
* it is never the only source for a live automated decision (M0.27) - the registry keeps it
  disabled.

The DataFrame never leaves this module: it is turned into the plain ``YfinanceRow`` the mapper
already takes.
"""

from __future__ import annotations

import importlib
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from trading_platform.data_sources.contracts import OHLCVBar
from trading_platform.data_sources.errors import SafeProviderError
from trading_platform.data_sources.health import ProviderHealth, check_health
from trading_platform.data_sources.providers.yfinance_research.mapper import map_row
from trading_platform.data_sources.providers.yfinance_research.models import YfinanceRow

REQUIRED_COLUMNS = ("Open", "High", "Low", "Close", "Volume")
OPTIONAL_COLUMNS = ("Dividends", "Stock Splits")
#: A BIST symbol Yahoo carries with the ``.IS`` suffix; one small history to see that Yahoo answers.
HEALTH_PROBE_TICKER = "THYAO.IS"


class YfinanceUnavailable(SafeProviderError):
    """yfinance is not installed, or Yahoo gave nothing usable (a break, a block, a delisting)."""


@dataclass(frozen=True)
class YfinanceBars:
    bars: list[OHLCVBar]
    dropped_rows: int  # rows Yahoo sent with a missing price; counted, never filled


Downloader = Callable[..., Any]


def default_downloader() -> Downloader:
    """``yfinance.Ticker(<symbol>).history`` - flat columns, which ``download`` does not give."""

    try:
        yf = importlib.import_module("yfinance")
    except ImportError as exc:  # the extra is not installed
        raise YfinanceUnavailable(
            "yfinance is not installed; run `uv sync --extra research-fallback`"
        ) from exc

    def download(ticker: str, **kwargs: Any) -> Any:
        return yf.Ticker(ticker).history(**kwargs)

    return download


def _number(value: Any) -> float | None:
    """A finite float, or None for a missing value (NaN/None); anything else is a break."""

    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise YfinanceUnavailable(f"a price is not a number: {type(value).__name__}") from None
    return None if math.isnan(number) else number


def rows_from_frame(frame: Any) -> tuple[list[YfinanceRow], int]:
    """The rows of a yfinance history frame and how many were dropped for a missing price."""

    try:
        columns = set(frame.columns)
    except AttributeError:
        raise YfinanceUnavailable("yfinance returned something that is not a table") from None
    missing = [c for c in REQUIRED_COLUMNS if c not in columns]
    if missing:
        raise YfinanceUnavailable(f"yfinance no longer returns the column(s): {', '.join(missing)}")
    rows: list[YfinanceRow] = []
    dropped = 0
    for index, record in frame.iterrows():
        try:
            day: date = index.date() if hasattr(index, "date") else date.fromisoformat(str(index))
        except ValueError:
            raise YfinanceUnavailable("a row has an index that is not a date") from None
        prices = [_number(record[c]) for c in REQUIRED_COLUMNS]
        if any(p is None for p in prices):
            dropped += 1
            continue
        opened, high, low, close, volume = (float(p) for p in prices if p is not None)
        rows.append(
            YfinanceRow(
                row_date=day,
                open=opened,
                high=high,
                low=low,
                close=close,
                volume=volume,
                dividends=_number(record.get("Dividends", 0.0)) or 0.0,
                stock_splits=_number(record.get("Stock Splits", 0.0)) or 0.0,
            )
        )
    return rows, dropped


class YfinanceResearchProvider:
    def __init__(
        self,
        *,
        enabled: bool = False,
        downloader: Downloader | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if not enabled:
            raise YfinanceUnavailable(
                "yfinance is an unofficial research fallback and is off unless enabled=True is "
                "passed on purpose (M0.27)"
            )
        self._downloader = downloader
        self._now = now

    def _download(self) -> Downloader:
        if self._downloader is None:
            self._downloader = default_downloader()
        return self._downloader

    def get_daily_bars(
        self,
        instrument_id: str,
        ticker: str,
        *,
        start: date,
        end: date,
        auto_adjust: bool = False,
    ) -> YfinanceBars:
        """Daily bars of a Yahoo symbol such as ``THYAO.IS`` for ``start`` <= day < ``end``.

        ``auto_adjust=False`` (the M0.27 example) keeps the prices as quoted and is labelled RAW.
        """

        if not ticker or any(c in ticker for c in " &?=/\\\n"):
            raise ValueError("ticker must be a plain Yahoo symbol such as THYAO.IS or AAPL")
        if end <= start:
            raise ValueError("end must be after start")
        try:
            frame = self._download()(
                ticker,
                start=start.isoformat(),
                end=end.isoformat(),
                interval="1d",
                auto_adjust=auto_adjust,
                actions=True,
            )
        except YfinanceUnavailable:
            raise
        except Exception as exc:
            # yfinance raises many things (network, JSON, its own errors); none may carry a URL out
            raise YfinanceUnavailable(f"yfinance failed: {type(exc).__name__}") from None
        rows, dropped = rows_from_frame(frame)
        received_at = self._now()
        bars = [
            map_row(
                row, instrument_id=instrument_id, auto_adjust=auto_adjust, received_at=received_at
            )
            for row in rows
        ]
        return YfinanceBars(bars=bars, dropped_rows=dropped)

    def health(self, *, ticker: str = HEALTH_PROBE_TICKER) -> ProviderHealth:
        """Up when Yahoo answers a short history with the columns we need and at least one row."""

        def ping() -> None:
            frame = self._download()(ticker, period="5d", interval="1d", auto_adjust=False)
            rows, _ = rows_from_frame(frame)
            if not rows:
                raise YfinanceUnavailable("yfinance returned no rows")

        return check_health(ping=_scrubbed(ping), now=self._now)


def _scrubbed(ping: Callable[[], None]) -> Callable[[], None]:
    """Report a failure as its type or its safe message, never a library message with a URL."""

    def run() -> None:
        try:
            ping()
        except YfinanceUnavailable:
            raise
        except Exception as exc:
            raise YfinanceUnavailable(f"yfinance failed: {type(exc).__name__}") from None

    return run
