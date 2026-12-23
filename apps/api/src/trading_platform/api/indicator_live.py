"""The live indicator hub of this application: how it reads M4 bars (M6.130-M6.133).

The hub itself (``indicators.live``) knows nothing of databases or files; this module gives it a
loader that reads the visible window and its hidden pre-roll through the same M4 query service the
REST route uses, a probe that asks whether the bars it was seeded from have changed, and the VWAP
anchors for the markets that have them (continuous ones only, as in the REST route).
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.api.routes.market_data import build_market_data_service
from trading_platform.core.config import Settings
from trading_platform.indicators.anchors import anchor_loader, preroll_seconds
from trading_platform.indicators.live import LiveIndicatorHub, LiveInstance, LoadedBars
from trading_platform.indicators.registry import ALGORITHMS
from trading_platform.indicators.service import IndicatorService, digest_of_bars
from trading_platform.marketdata.enums import SessionPolicy
from trading_platform.marketdata.fx_history import FX_HISTORY
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.query_service import InstrumentNotFoundError

logger = logging.getLogger(__name__)

VISIBLE_BARS = 1000  # what a chart shows plus a margin: the live state starts from this many bars


def create_indicator_hub(
    session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> LiveIndicatorHub:
    async def load(
        instrument_id: uuid.UUID,
        timeframe_seconds: int,
        session_policy: str,
        adjustment_mode: str,
        instances: Sequence[LiveInstance],
    ) -> LoadedBars | None:
        preroll = max(
            (
                ALGORITHMS[i.indicator_id].recommended_preroll(dict(i.parameters))
                for i in instances
                if i.indicator_id in ALGORITHMS
            ),
            default=0,
        )
        now = time.time_ns()
        span = timeframe_seconds * NS_PER_SECOND
        start_ns = max(0, now - VISIBLE_BARS * span)
        # an anchored VWAP reads back to where the first visible bar's accumulation began
        preroll_ns = (
            max(
                (
                    preroll_seconds(dict(i.parameters), start_ns)
                    for i in instances
                    if i.indicator_id in ALGORITHMS and ALGORITHMS[i.indicator_id].needs_anchors
                ),
                default=0,
            )
            * NS_PER_SECOND
        )
        try:
            async with session_factory() as session:
                market = build_market_data_service(session, settings, fx=FX_HISTORY)
                service = IndicatorService(market)
                result = await service.load_bars(
                    instrument_id,
                    timeframe_seconds,
                    start_ns=start_ns,
                    end_ns=now + span,
                    session_policy=SessionPolicy(session_policy),
                    preroll_bars=preroll,
                    preroll_ns=preroll_ns,
                )
                anchors = (
                    await anchor_loader(market)(
                        instrument_id, result.bars[0].bar_start_ns, result.bars[-1].bar_start_ns
                    )
                    if result.bars
                    and any(
                        ALGORITHMS[i.indicator_id].needs_anchors
                        for i in instances
                        if i.indicator_id in ALGORITHMS
                    )
                    else None
                )
        except (InstrumentNotFoundError, ValueError):
            return None
        if result.source is None or not result.bars:
            return None
        return LoadedBars(
            result.bars,
            [(g.start_ns, g.end_ns) for g in result.gaps],
            digest_of_bars(result.bars),
            anchors,
        )

    async def probe(
        instrument_id: uuid.UUID,
        timeframe_seconds: int,
        session_policy: str,
        adjustment_mode: str,
        first_ns: int,
        last_ns: int,
    ) -> str | None:
        """The build id of the very bars a state was seeded from, as M4 holds them now. Bars that
        arrived since are outside this window, so a live append never looks like a change."""

        try:
            async with session_factory() as session:
                service = IndicatorService(
                    build_market_data_service(session, settings, fx=FX_HISTORY)
                )
                result = await service.load_bars(
                    instrument_id,
                    timeframe_seconds,
                    start_ns=first_ns,
                    end_ns=last_ns + 1,
                    session_policy=SessionPolicy(session_policy),
                    preroll_bars=0,
                )
        except Exception:  # noqa: BLE001 - M4 unreadable is "no answer", never "changed"
            logger.warning("live indicator build probe could not read M4")
            return None
        window = [b for b in result.bars if first_ns <= b.bar_start_ns <= last_ns]
        return digest_of_bars(window) if window else None

    return LiveIndicatorHub(load, probe=probe)
