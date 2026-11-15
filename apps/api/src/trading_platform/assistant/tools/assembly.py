"""The assistant's tool registry, assembled (M10.12, M10.13).

One function builds the registry the orchestrator is given: every v1 tool that can be built on what
exists, registered in one place so the model is offered exactly that and nothing else. The v1 tools
that cannot be built yet are named here WITH the reason (``UNAVAILABLE_V1_TOOLS``), and a test holds
the two lists together so a tool is never silently missing from both: when the stores they need
exist, a tool moves from the second list to the first.
"""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.assistant.tools.drawing_tools import register_drawing_tools
from trading_platform.assistant.tools.fundamentals_tools import register_fundamentals_tools
from trading_platform.assistant.tools.indicator_tools import register_indicator_tools
from trading_platform.assistant.tools.market_tools import register_market_tools
from trading_platform.assistant.tools.news_tools import register_news_tools
from trading_platform.assistant.tools.registry import ToolRegistry
from trading_platform.marketdata.query_service import MarketDataQueryService

REGISTRY_VERSION = "1.0.0"

# M10.12 tools with no data behind them yet, and what is missing (ADR-0057).
UNAVAILABLE_V1_TOOLS: dict[str, str] = {
    "get_financial_statement": (
        "M8 has no financial-statement entity and its canonical metrics carry no statement "
        "classification or line order"
    ),
    "get_filing_chunks": "M8 stores filing metadata and facts, not filing documents or sections",
    "compare_filings": "M8 stores filing metadata and facts, not filing documents or sections",
    "search_internal_evidence": (
        "there is no prepared filing text to search (M10.21); news is searched by get_news_events"
    ),
}


def build_registry(
    sessions: async_sessionmaker[AsyncSession],
    bars_service_for: Callable[[AsyncSession], MarketDataQueryService],
) -> ToolRegistry:
    """Every buildable v1 tool, read only, each with its own authorizer and point-in-time rule."""

    registry = ToolRegistry(REGISTRY_VERSION)
    register_market_tools(registry, sessions, bars_service_for)
    register_indicator_tools(registry, sessions, bars_service_for)
    register_drawing_tools(registry, sessions)
    register_fundamentals_tools(registry, sessions)
    register_news_tools(registry, sessions)
    return registry
