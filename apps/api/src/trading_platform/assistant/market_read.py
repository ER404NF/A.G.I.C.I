"""Reading bars for the assistant, point in time safe (M10.14-M10.16, M10.26-M10.27).

One function, used by both the chart snapshot builder and the ``get_visible_bars`` tool so they
cannot disagree about what a bar window is:

* the window ends no later than the decision time (the turn's ``as_of``, else now);
* in point-in-time mode a bar still open at that moment is left out (its values include trades after
  it) and a bar that has been REVISED (revision above 1) is withheld and counted: the store keeps
  only the latest revision and does not record when each was published, so the corrected values
  might not have been known then, and a missing bar that says so is safer than a corrected one that
  does not;
* nothing is cut silently: the result says how many bars were withheld.

Times are nanoseconds in the store; the assistant sees UTC text.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from trading_platform.marketdata.enums import SessionPolicy
from trading_platform.marketdata.models import NS_PER_SECOND, MarketBar
from trading_platform.marketdata.query_service import MAX_LIMIT, BarsResult, MarketDataQueryService


def to_ns(moment: datetime) -> int:
    return int(moment.timestamp()) * NS_PER_SECOND + moment.microsecond * 1000


def ns_to_utc(value: int) -> str:
    """Nanoseconds since the epoch as UTC text with a ``Z`` (whole seconds, as bars are)."""

    moment = datetime.fromtimestamp(value // NS_PER_SECOND, UTC)
    return moment.isoformat().replace("+00:00", "Z")


@dataclass
class BarWindow:
    """The bars of a range as the assistant may see them, oldest first."""

    result: BarsResult | None  # None when nothing was asked of the store (an empty range)
    bars: list[MarketBar] = field(default_factory=list)
    withheld_revised: int = 0
    open_bars_left_out: int = 0
    effective_end_ns: int = 0


async def read_bars(
    service: MarketDataQueryService,
    instrument_id: uuid.UUID,
    *,
    timeframe_seconds: int,
    start: datetime,
    end: datetime,
    session_policy: SessionPolicy,
    decision: datetime,
    point_in_time: bool,
) -> BarWindow:
    decision_ns = to_ns(decision)
    start_ns = to_ns(start)
    end_ns = min(to_ns(end), decision_ns)
    window = BarWindow(None, effective_end_ns=end_ns)
    if start_ns >= end_ns:
        return window
    result = await service.get_bars(
        instrument_id,
        timeframe_seconds=timeframe_seconds,
        start_ns=start_ns,
        end_ns=end_ns,
        session_policy=session_policy,
        limit=MAX_LIMIT,
    )
    window.result = result
    bars = list(result.bars)
    if point_in_time:
        closed = [bar for bar in bars if bar.bar_end_ns <= decision_ns]
        window.open_bars_left_out = len(bars) - len(closed)
        bars = [bar for bar in closed if bar.revision == 1]
        window.withheld_revised = len(closed) - len(bars)
    window.bars = bars
    return window
