"""What a bar source may show an assistant turn (M10.26-M10.27), for code that asks for bars itself.

``market_read.read_bars`` serves the tools that read bars directly. The indicator service asks the
bar source for its own windows (the visible range plus a pre-roll it widens as needed), so the same
rules are applied one level down, to the source it is given:

* a window never ends after the decision time;
* in point-in-time mode a bar still open at that moment is left out, and a bar the store has REVISED
  (revision above 1) is withheld, because the store keeps only the latest revision and no time for
  each, so the corrected values might not have been known then. A withheld bar is reported to the
  caller as a gap (so a value that depended on it is marked tainted, never silently trusted) and
  counted;
* the store's own gap list is not passed on in point-in-time mode: which gaps exist is learned
  later.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from trading_platform.assistant.market_read import to_ns
from trading_platform.marketdata.enums import SessionPolicy
from trading_platform.marketdata.models import MarketBar
from trading_platform.marketdata.query_service import (
    MAX_LIMIT,
    BarsResult,
    GapInfo,
    MarketDataQueryService,
)

WITHHELD_REVISED = "WITHHELD_REVISED"


@dataclass(frozen=True)
class KnownBars:
    kept: list[MarketBar]
    open_left_out: int
    withheld_revised: list[MarketBar]


def split_known(bars: list[MarketBar], decision_ns: int) -> KnownBars:
    """The bars that were closed and unrevised at ``decision_ns``, and what was left out."""

    closed = [bar for bar in bars if bar.bar_end_ns <= decision_ns]
    kept = [bar for bar in closed if bar.revision == 1]
    withheld = [bar for bar in closed if bar.revision != 1]
    return KnownBars(kept, len(bars) - len(closed), withheld)


class PointInTimeBars:
    """A ``BarSource`` (see the indicator service) that shows only what is knowable at ``decision``.

    ``open_bars_left_out`` and ``withheld_revised`` describe the LAST window asked for, which is the
    widest the indicator service used, so each bar is counted once."""

    def __init__(
        self, inner: MarketDataQueryService, decision: datetime, *, point_in_time: bool
    ) -> None:
        self._inner = inner
        self._decision_ns = to_ns(decision)
        self._point_in_time = point_in_time
        self.open_bars_left_out = 0
        self.withheld_revised = 0

    async def get_bars(
        self,
        instrument_id: uuid.UUID,
        *,
        timeframe_seconds: int,
        start_ns: int,
        end_ns: int,
        session_policy: Any = SessionPolicy.REGULAR_ONLY,
        provider_preference: str | None = None,
        limit: int = MAX_LIMIT,
    ) -> BarsResult:
        end_ns = min(end_ns, self._decision_ns)
        if start_ns >= end_ns:
            return BarsResult(
                instrument_id,
                timeframe_seconds,
                None,
                unavailable_reason="the range is not before the point in time of the turn",
            )
        result = await self._inner.get_bars(
            instrument_id,
            timeframe_seconds=timeframe_seconds,
            start_ns=start_ns,
            end_ns=end_ns,
            session_policy=session_policy,
            provider_preference=provider_preference,
            limit=limit,
        )
        if self._point_in_time:
            known = split_known(result.bars, self._decision_ns)
            self.open_bars_left_out = known.open_left_out
            self.withheld_revised = len(known.withheld_revised)
            result.bars = known.kept
            result.gaps = [
                GapInfo(bar.bar_start_ns, bar.bar_end_ns, WITHHELD_REVISED, "WITHHELD")
                for bar in known.withheld_revised
            ]
        return result
