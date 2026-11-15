"""The workspace the assistant is told about: the chart the user is looking at (M10.14, M10.15).

The browser says what the user is looking at; the SERVER decides what the assistant is told. A
``ChartRequest`` is only a claim (an instrument, a timeframe, a visible range, a session mode and a
scale mode); ``build_chart_context`` checks it against the real instrument, clamps the range to the
decision time, and fills in everything the model must not be trusted to supply: the symbol and venue
from the instrument master, the latest bar and the source and quality of the data from the market
data store. The assistant never reads values off chart pixels (M10.14) and never hears a symbol, a
source or a time from the browser's say-so.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.assistant.market_read import read_bars
from trading_platform.instruments.models import Instrument, Venue
from trading_platform.marketdata.enums import AdjustmentMode, SessionPolicy
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.query_service import MarketDataQueryService

SCALE_MODES = ("PRICE", "LOG", "PERCENT", "INDEXED")  # the chart's own (M5.60)
MAX_TIMEFRAME_SECONDS = 7 * 86400
MAX_VISIBLE_SPAN = timedelta(days=3660)  # an inference: ten years is a long chart, not a database
UNAVAILABLE = "UNAVAILABLE"


class WorkspaceError(ValueError):
    """The claimed chart cannot be a chart the assistant may be told about."""


class UnknownInstrumentError(WorkspaceError):
    """The chart names an instrument that does not exist."""


@dataclass(frozen=True)
class ChartRequest:
    """What the browser claims the chart shows."""

    instrument_id: uuid.UUID
    timeframe_seconds: int
    visible_from: datetime
    visible_to: datetime
    session_mode: str = SessionPolicy.REGULAR_ONLY.value
    scale_mode: str = "PRICE"

    def __post_init__(self) -> None:
        if not 1 <= self.timeframe_seconds <= MAX_TIMEFRAME_SECONDS:
            raise WorkspaceError(f"the timeframe is 1 to {MAX_TIMEFRAME_SECONDS} seconds")
        for name in ("visible_from", "visible_to"):
            if getattr(self, name).tzinfo is None:
                raise WorkspaceError(f"{name} must include a time zone")
        if not self.visible_from < self.visible_to:
            raise WorkspaceError("the visible range must start before it ends")
        if self.visible_to - self.visible_from > MAX_VISIBLE_SPAN:
            raise WorkspaceError("the visible range is longer than ten years")
        if self.session_mode not in {p.value for p in SessionPolicy}:
            raise WorkspaceError(f"{self.session_mode!r} is not a session mode")
        if self.scale_mode not in SCALE_MODES:
            raise WorkspaceError(f"the scale mode is one of {', '.join(SCALE_MODES)}")


@dataclass(frozen=True)
class ChartAiContext:
    """M10.15: the chart as the assistant is told about it, every field set by the server."""

    instrument_id: uuid.UUID
    symbol: str
    venue: str | None  # the market's MIC, when the instrument has one
    timeframe_seconds: int
    visible_from: datetime
    visible_to: datetime
    session_mode: str
    adjustment_mode: str
    scale_mode: str
    # the start of the newest bar in the visible range that the assistant may see (not past the
    # decision time); None when there is none
    latest_bar_time: datetime | None
    source: str | None  # "provider/feed" of the bars
    data_quality: str  # a market-data quality, or UNAVAILABLE when no source can serve the bars

    def __post_init__(self) -> None:
        for name in ("visible_from", "visible_to", "latest_bar_time"):
            moment = getattr(self, name)
            if moment is not None and moment.tzinfo is None:
                raise ValueError(f"{name} must include a time zone")
        if not self.visible_from < self.visible_to:
            raise ValueError("the visible range must start before it ends")

    def to_json(self) -> dict[str, Any]:
        """The chart as a JSON-safe mapping (ids and times as text), for the run audit."""

        def moment(value: datetime | None) -> str | None:
            return None if value is None else value.isoformat().replace("+00:00", "Z")

        return {
            "instrument_id": str(self.instrument_id),
            "symbol": self.symbol,
            "venue": self.venue,
            "timeframe_seconds": self.timeframe_seconds,
            "visible_from": moment(self.visible_from),
            "visible_to": moment(self.visible_to),
            "session_mode": self.session_mode,
            "adjustment_mode": self.adjustment_mode,
            "scale_mode": self.scale_mode,
            "latest_bar_time": moment(self.latest_bar_time),
            "source": self.source,
            "data_quality": self.data_quality,
        }


@dataclass(frozen=True)
class WorkspaceSnapshot:
    """What is open. Today that is at most one chart; it is not a user-editable object."""

    chart: ChartAiContext | None = None

    def to_json(self) -> dict[str, Any]:
        return {"chart": None if self.chart is None else self.chart.to_json()}


async def build_chart_context(
    session: AsyncSession,
    service: MarketDataQueryService,
    request: ChartRequest,
    *,
    decision: datetime,
    point_in_time: bool,
) -> ChartAiContext:
    """The chart the assistant is told about, built from the claim and the facts.

    The visible range is clamped to the decision time (a replay's chart cannot show the future) and
    a chart that lies entirely after it is refused. The instrument must exist.
    """

    if decision.tzinfo is None:
        raise WorkspaceError("the decision time must include a time zone")
    instrument = await session.get(Instrument, request.instrument_id)
    if instrument is None:
        raise UnknownInstrumentError("there is no such instrument")
    venue = (
        await session.get(Venue, instrument.primary_venue_id)
        if instrument.primary_venue_id
        else None
    )
    visible_to = min(request.visible_to, decision)
    if not request.visible_from < visible_to:
        raise WorkspaceError("the visible range is entirely after the time of the question")
    window = await read_bars(
        service,
        request.instrument_id,
        timeframe_seconds=request.timeframe_seconds,
        start=request.visible_from,
        end=visible_to,
        session_policy=SessionPolicy(request.session_mode),
        decision=decision,
        point_in_time=point_in_time,
    )
    source = window.result.source if window.result is not None else None
    latest = max((bar.bar_start_ns for bar in window.bars), default=None)
    return ChartAiContext(
        instrument_id=request.instrument_id,
        symbol=instrument.display_symbol,
        venue=venue.mic if venue is not None else None,
        timeframe_seconds=request.timeframe_seconds,
        visible_from=request.visible_from,
        visible_to=visible_to,
        session_mode=request.session_mode,
        adjustment_mode=AdjustmentMode.RAW.value,
        scale_mode=request.scale_mode,
        latest_bar_time=(
            None if latest is None else datetime.fromtimestamp(latest // NS_PER_SECOND, UTC)
        ),
        source=f"{source.provider_id}/{source.feed_id}" if source is not None else None,
        data_quality=source.quality.value if source is not None else UNAVAILABLE,
    )
