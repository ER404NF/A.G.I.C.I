"""The assistant's chart and instrument tools (M10.12, M10.14-M10.16): ``get_active_workspace``,
``get_chart_snapshot``, ``get_visible_bars`` and ``get_instrument_profile``.

* **The chart is the server's account of it.** ``get_active_workspace`` and ``get_chart_snapshot``
  return the ``ChartAiContext`` the server built for this turn (``assistant/workspace.py``); they
  take no arguments, so the model cannot ask about a chart that is not open, and nothing in them is
  read from pixels or from the browser's own words (M10.14).
* **Bars are canonical** (M10.16): the store's values as exact decimal text, with revision,
  settlement state and session kind, from one resolved source. A range with more bars than
  ``max_bars`` returns the NEWEST ``max_bars`` and a deterministic summary of the earlier ones
  (their count, span, first open, last close, high, low and total volume): the model is told what it
  is not seeing.
* **Point in time is the tool's job** (M10.27). The window ends at the decision time; in
  point-in-time mode a bar still open then is left out and a revised bar is withheld and counted
  (see ``market_read``); coverage and gap facts, which are learned later, are not reported then.
* **The instrument profile is identity, not history**: the instrument master is not versioned by
  time, so ``get_instrument_profile`` declares it does NOT honour ``as_of`` and is unavailable in
  point-in-time mode (a status or a name learned later would leak the future). Names and codes that
  came from a data vendor are cleaned and kept under ``untrusted``; a value is shown plainly only if
  it has the shape of a ticker or a code.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.assistant import permissions
from trading_platform.assistant.market_read import ns_to_utc, read_bars
from trading_platform.assistant.tools.common import (
    decision_time,
    json_size,
    plain_identifier,
    untrusted,
    utc,
)
from trading_platform.assistant.tools.registry import ToolContext, ToolRegistry, ToolSpec
from trading_platform.assistant.workspace import MAX_TIMEFRAME_SECONDS, ChartAiContext
from trading_platform.instruments.models import Instrument
from trading_platform.instruments.resolution import InstrumentDetails, get_instrument_details
from trading_platform.marketdata.enums import SessionPolicy
from trading_platform.marketdata.models import MarketBar
from trading_platform.marketdata.query_service import MarketDataQueryService

SessionFactory = async_sessionmaker[AsyncSession]
BarsServiceFactory = Callable[[AsyncSession], MarketDataQueryService]

DEFAULT_BARS = 200
MAX_BARS = 500
MAX_GAPS = 10
BARS_BYTES = 120_000
PROFILE_BYTES = 24_000
WORKSPACE_BYTES = 4_000
MAX_LISTED = 20  # aliases or identifiers shown per instrument
MAX_NAME = 300

UUID = {"type": "string", "format": "uuid"}


def _dec(value: Decimal) -> str:
    """An exact decimal as text without the store's trailing zeros (``11``, not ``11.0000...``)."""

    return format(value.normalize(), "f")


# -- workspace and chart ------------------------------------------------------------------------
def _chart_body(chart: ChartAiContext) -> dict[str, Any]:
    plain = plain_identifier(chart.symbol)
    return {
        "instrument_id": str(chart.instrument_id),
        "symbol": plain,
        "venue": chart.venue,
        "timeframe_seconds": chart.timeframe_seconds,
        "visible_from": utc(chart.visible_from),
        "visible_to": utc(chart.visible_to),
        "session_mode": chart.session_mode,
        "adjustment_mode": chart.adjustment_mode,
        "scale_mode": chart.scale_mode,
        "latest_bar_time": utc(chart.latest_bar_time) if chart.latest_bar_time else None,
        "source": chart.source,
        "data_quality": chart.data_quality,
        "untrusted": {"symbol": None if plain is not None else untrusted(chart.symbol, MAX_NAME)},
    }


def _guard_chart(chart: ChartAiContext, context: ToolContext) -> None:
    """Fail closed if a chart claims to see past the turn's point in time (the builder clamps it,
    so this can only fire if something upstream is wrong)."""

    if context.as_of is None:
        return
    if chart.visible_to > context.as_of or (
        chart.latest_bar_time is not None and chart.latest_bar_time > context.as_of
    ):
        raise ValueError("the chart context is later than the point in time of the turn")


def _active_workspace() -> ToolSpec:
    async def execute(arguments: Mapping[str, Any], context: ToolContext) -> Mapping[str, Any]:
        chart = context.workspace.chart if context.workspace else None
        if chart is None:
            return {"chart_open": False, "note": "No chart is open in the user's workspace."}
        _guard_chart(chart, context)
        plain = plain_identifier(chart.symbol)
        return {
            "chart_open": True,
            "instrument_id": str(chart.instrument_id),
            "symbol": plain,
            "timeframe_seconds": chart.timeframe_seconds,
            "untrusted": {
                "symbol": None if plain is not None else untrusted(chart.symbol, MAX_NAME)
            },
            "note": "Use get_chart_snapshot for the chart's range, session and data quality.",
        }

    return ToolSpec(
        name="get_active_workspace",
        version="1.0.0",
        description=(
            "What the user has open: whether a chart is shown and for which instrument and "
            "timeframe. Takes no arguments."
        ),
        parameters={"type": "object", "properties": {}, "additionalProperties": False},
        execute=execute,
        timeout_ms=1000,
        max_result_bytes=WORKSPACE_BYTES,
        required_permissions=(permissions.WORKSPACE_READ,),
        honors_as_of=True,
    )


def _chart_snapshot() -> ToolSpec:
    async def execute(arguments: Mapping[str, Any], context: ToolContext) -> Mapping[str, Any]:
        chart = context.workspace.chart if context.workspace else None
        if chart is None:
            return {"chart": None, "note": "No chart is open in the user's workspace."}
        _guard_chart(chart, context)
        return {
            "chart": _chart_body(chart),
            "note": (
                "The visible range, session mode, scale mode and the data's source and quality, "
                "as the server knows them. Use get_visible_bars for the bars."
            ),
        }

    return ToolSpec(
        name="get_chart_snapshot",
        version="1.0.0",
        description=(
            "The chart the user is looking at: instrument, timeframe, visible range, session and "
            "scale mode, the newest bar's time, and the source and quality of the data. Takes no "
            "arguments; it describes the open chart, not any chart you name."
        ),
        parameters={"type": "object", "properties": {}, "additionalProperties": False},
        execute=execute,
        timeout_ms=1000,
        max_result_bytes=WORKSPACE_BYTES,
        required_permissions=(permissions.WORKSPACE_READ,),
        honors_as_of=True,
    )


# -- get_visible_bars ---------------------------------------------------------------------------
def _bar(bar: MarketBar) -> dict[str, Any]:
    return {
        "time": ns_to_utc(bar.bar_start_ns),
        "open": _dec(bar.open),
        "high": _dec(bar.high),
        "low": _dec(bar.low),
        "close": _dec(bar.close),
        "volume": _dec(bar.volume),
        "revision": bar.revision,
        "settlement_state": bar.settlement_state.value,
        "session_kind": bar.session_kind.value,
    }


def summarize(bars: list[MarketBar]) -> dict[str, Any]:
    """The earlier bars the model is not shown, deterministically: how many, over what span, and
    their first open, last close, highest high, lowest low and total volume."""

    return {
        "count": len(bars),
        "from": ns_to_utc(bars[0].bar_start_ns),
        "to": ns_to_utc(bars[-1].bar_end_ns),
        "open": _dec(bars[0].open),
        "high": _dec(max(b.high for b in bars)),
        "low": _dec(min(b.low for b in bars)),
        "close": _dec(bars[-1].close),
        "volume": _dec(sum((b.volume for b in bars), Decimal(0))),
    }


def _visible_bars(sessions: SessionFactory, bars_service_for: BarsServiceFactory) -> ToolSpec:
    async def authorize(arguments: Mapping[str, Any], context: ToolContext) -> bool:
        async with sessions() as session:
            return await session.get(Instrument, uuid.UUID(arguments["instrument_id"])) is not None

    async def execute(arguments: Mapping[str, Any], context: ToolContext) -> Mapping[str, Any]:
        when = decision_time(context)
        point_in_time = context.as_of is not None
        max_bars = int(arguments.get("max_bars", DEFAULT_BARS))
        chart = context.workspace.chart if context.workspace else None
        policy = (
            SessionPolicy(chart.session_mode) if chart is not None else SessionPolicy.REGULAR_ONLY
        )
        start = datetime.fromisoformat(arguments["from"])
        end = datetime.fromisoformat(arguments["to"])
        async with sessions() as session:
            window = await read_bars(
                bars_service_for(session),
                uuid.UUID(arguments["instrument_id"]),
                timeframe_seconds=int(arguments["timeframe"]),
                start=start,
                end=end,
                session_policy=policy,
                decision=when,
                point_in_time=point_in_time,
            )
        result = window.result
        bars = window.bars
        coverage: dict[str, Any] | None = None
        if result is not None and not point_in_time:
            gaps = [
                {
                    "from": ns_to_utc(g.start_ns),
                    "to": ns_to_utc(g.end_ns),
                    "reason": g.reason,
                    "status": g.status,
                }
                for g in result.gaps[:MAX_GAPS]
            ]
            coverage = {
                "complete": result.complete,
                "gaps": gaps,
                "gaps_omitted": max(0, len(result.gaps) - MAX_GAPS),
            }
        source = result.source if result is not None else None

        def result_for(count: int) -> dict[str, Any]:
            shown = bars[len(bars) - count :] if count else []
            earlier = bars[: len(bars) - count]
            return {
                **common,
                "bars": [_bar(b) for b in shown],
                "bars_returned": len(shown),
                "earlier_bars_summary": summarize(earlier) if earlier else None,
            }

        common: dict[str, Any] = {
            "instrument_id": arguments["instrument_id"],
            "timeframe_seconds": int(arguments["timeframe"]),
            "from": utc(start),
            "to": ns_to_utc(window.effective_end_ns) if window.effective_end_ns else utc(end),
            "as_of": utc(when),
            "session_policy": policy.value,
            "source": (
                {
                    "provider_id": source.provider_id,
                    "feed_id": source.feed_id,
                    "quality": source.quality.value,
                }
                if source is not None
                else None
            ),
            "unavailable_reason": result.unavailable_reason if result is not None else None,
            "bars_in_range": len(bars),
            "withheld_revised": window.withheld_revised,
            "open_bars_left_out": window.open_bars_left_out,
            "excluded_unknown_session": result.excluded_unknown_session if result else 0,
            "coverage": coverage,
            "note": (
                "Canonical stored bars, oldest first, prices as exact decimal text. "
                + (
                    "Point-in-time view: open and revised bars are left out and coverage is not "
                    "reported. "
                    if point_in_time
                    else ""
                )
                + "If earlier_bars_summary is present, only the newest bars are shown."
            ),
        }
        # the newest bars that fit: the oldest of them move into the summary until the result is
        # within its budget (one that cannot fit even a single bar is left for the executor)
        count = min(max_bars, len(bars))
        body = result_for(count)
        while json_size(body) > BARS_BYTES and count > 1:
            count -= 1
            body = result_for(count)
        return body

    return ToolSpec(
        name="get_visible_bars",
        version="1.0.0",
        description=(
            "Price bars (open, high, low, close, volume) of one instrument and timeframe over a "
            "time range, from the platform's stored market data, oldest first. If the range has "
            "more bars than max_bars you get the newest ones plus a summary of the earlier ones; "
            "ask for a narrower range to see them. Never read prices from anywhere else."
        ),
        parameters={
            "type": "object",
            "properties": {
                "instrument_id": {**UUID, "description": "The instrument."},
                "timeframe": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_TIMEFRAME_SECONDS,
                    "description": "Bar length in seconds (60, 300, 900, 3600, 86400 ...).",
                },
                "from": {"type": "string", "format": "date-time", "description": "Range start."},
                "to": {"type": "string", "format": "date-time", "description": "Range end."},
                "max_bars": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_BARS,
                    "description": f"The newest bars to return (default {DEFAULT_BARS}).",
                },
            },
            "required": ["instrument_id", "timeframe", "from", "to"],
            "additionalProperties": False,
        },
        execute=execute,
        authorize=authorize,
        timeout_ms=8000,
        max_result_bytes=BARS_BYTES,
        required_permissions=(permissions.MARKET_DATA_READ,),
        honors_as_of=True,
    )


# -- get_instrument_profile ---------------------------------------------------------------------
def _coded(text: str | None) -> tuple[str | None, dict[str, Any] | None]:
    """A code (ticker, ISIN ...) shown plainly if it has the shape of one, else fenced."""

    plain = plain_identifier(text)
    return plain, (None if plain is not None else untrusted(text, MAX_NAME))


def profile_body(details: InstrumentDetails) -> dict[str, Any]:
    symbol, symbol_untrusted = _coded(details.symbol)
    currency, currency_untrusted = _coded(details.currency)

    def identifiers(items: Any) -> list[dict[str, Any]]:
        rows = []
        for item in items:
            value, value_untrusted = _coded(item.value)
            rows.append(
                {
                    "id_type": item.id_type,
                    "value": value,
                    "value_untrusted": value_untrusted,
                    "source_id": item.source_id,
                }
            )
        return rows

    aliases = []
    for alias in details.aliases[:MAX_LISTED]:
        value, value_untrusted = _coded(alias.value)
        aliases.append(
            {
                "alias_type": alias.alias_type,
                "value": value,
                "value_untrusted": value_untrusted,
                "valid_from": alias.valid_from.isoformat() if alias.valid_from else None,
                "valid_to": alias.valid_to.isoformat() if alias.valid_to else None,
                "is_primary": alias.is_primary,
            }
        )
    venue = details.venue
    return {
        "instrument_id": str(details.instrument_id),
        "instrument_type": details.instrument_type,
        "status": details.lifecycle_status,
        "test_instrument": details.test_instrument,
        "symbol": symbol,
        "currency": currency,
        "venue": (
            {
                "mic": plain_identifier(venue.mic),
                "country_code": plain_identifier(venue.country_code),
                "lifecycle_status": venue.lifecycle_status,
            }
            if venue is not None
            else None
        ),
        "aliases": aliases,
        "aliases_omitted": max(0, len(details.aliases) - MAX_LISTED),
        "identifiers": identifiers(details.identifiers[:MAX_LISTED]),
        "identifiers_omitted": max(0, len(details.identifiers) - MAX_LISTED),
        "issuers": [
            {
                "issuer_id": str(issuer.issuer_id),
                "identifiers": identifiers(issuer.identifiers[:MAX_LISTED]),
                "untrusted": {"legal_name": untrusted(issuer.legal_name, MAX_NAME)},
            }
            for issuer in details.issuers
        ],
        "redirected_from": str(details.redirected_from) if details.redirected_from else None,
        "untrusted": {
            "name": untrusted(details.name, MAX_NAME),
            "symbol": symbol_untrusted,
            "currency": currency_untrusted,
            "venue_name": untrusted(venue.name, MAX_NAME) if venue is not None else None,
            "warnings": [untrusted(w, MAX_NAME) for w in details.warnings],
        },
        "note": (
            "Identity as the instrument master holds it today. Names and codes that came from a "
            "data vendor are under untrusted."
        ),
    }


def _instrument_profile(sessions: SessionFactory) -> ToolSpec:
    async def authorize(arguments: Mapping[str, Any], context: ToolContext) -> bool:
        async with sessions() as session:
            return (
                await get_instrument_details(session, uuid.UUID(arguments["instrument_id"]))
            ) is not None

    async def execute(arguments: Mapping[str, Any], context: ToolContext) -> Mapping[str, Any]:
        async with sessions() as session:
            details = await get_instrument_details(session, uuid.UUID(arguments["instrument_id"]))
        if details is None:
            raise LookupError("the instrument is gone")
        return profile_body(details)

    return ToolSpec(
        name="get_instrument_profile",
        version="1.0.0",
        description=(
            "Who an instrument is: type, status, market, currency, symbol aliases, identifiers "
            "(ISIN, CUSIP, CIK and the like) and the issuing company. Current identity only; it is "
            "not available when the question is about a past date."
        ),
        parameters={
            "type": "object",
            "properties": {"instrument_id": {**UUID, "description": "The instrument."}},
            "required": ["instrument_id"],
            "additionalProperties": False,
        },
        execute=execute,
        authorize=authorize,
        timeout_ms=2000,
        max_result_bytes=PROFILE_BYTES,
        required_permissions=(permissions.INSTRUMENTS_READ,),
        honors_as_of=False,
    )


def register_market_tools(
    registry: ToolRegistry, sessions: SessionFactory, bars_service_for: BarsServiceFactory
) -> None:
    """Add the four chart and instrument tools to ``registry``."""

    for spec in (
        _active_workspace(),
        _chart_snapshot(),
        _visible_bars(sessions, bars_service_for),
        _instrument_profile(sessions),
    ):
        registry.register(spec)
