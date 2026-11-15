"""
Map Twelve Data bars to the canonical ``OHLCVBar`` (M0.6.2).

Conventions, stated rather than guessed:

* Only intraday intervals are mapped. A daily, weekly or monthly bar carries an exchange-local DATE,
  not an instant, and the canonical bar needs an instant; the chart's market-data layer (M4) owns
  session-aware daily bars, so a daily interval raises ``UnsupportedInterval`` here.
* The request asks for ``timezone=UTC`` and ``adjust=none``, so ``bar_start`` is the UTC time the
  bar opened and the adjustment is ``RAW``.
* A bar without a volume (most forex pairs) is mapped with ``volume=0.0`` because the canonical
  contract has no empty volume; the facade reports that fact beside the bars
  (``volume_available=False``) so nothing downstream reads a zero as a measurement.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from trading_platform.data_sources.contracts import AdjustmentMode, OHLCVBar
from trading_platform.data_sources.providers.twelvedata.models import TdTimeSeries

SOURCE = "twelve_data"

_INTRADAY: dict[str, tuple[str, timedelta]] = {
    "1min": ("1Min", timedelta(minutes=1)),
    "5min": ("5Min", timedelta(minutes=5)),
    "15min": ("15Min", timedelta(minutes=15)),
    "30min": ("30Min", timedelta(minutes=30)),
    "45min": ("45Min", timedelta(minutes=45)),
    "1h": ("1Hour", timedelta(hours=1)),
    "2h": ("2Hour", timedelta(hours=2)),
    "4h": ("4Hour", timedelta(hours=4)),
    "8h": ("8Hour", timedelta(hours=8)),
}


class UnsupportedInterval(ValueError):
    """The interval has no canonical instant-based bar here (daily and longer)."""


def parse_utc(text: str) -> datetime:
    """``YYYY-MM-DD HH:MM:SS`` (the API's intraday form, requested in UTC) as an aware datetime."""

    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)


def map_bars(
    series: TdTimeSeries, *, instrument_id: str, received_at: datetime
) -> tuple[list[OHLCVBar], bool]:
    """The bars of a series and whether the provider gave a volume for them."""

    interval = series.meta.interval
    if interval not in _INTRADAY:
        raise UnsupportedInterval(
            f"{interval!r} bars are exchange-local dates, not instants; use an intraday interval"
        )
    timeframe, width = _INTRADAY[interval]
    bars = []
    volume_available = True
    for value in series.values:
        start = parse_utc(value.datetime)
        if value.volume is None:
            volume_available = False
        bars.append(
            OHLCVBar(
                instrument_id=instrument_id,
                timeframe=timeframe,
                bar_start=start,
                bar_end=start + width,
                open=float(value.open),
                high=float(value.high),
                low=float(value.low),
                close=float(value.close),
                volume=float(value.volume) if value.volume is not None else 0.0,
                adjustment=AdjustmentMode.RAW,
                source=SOURCE,
                received_at=received_at,
            )
        )
    return bars, volume_available
