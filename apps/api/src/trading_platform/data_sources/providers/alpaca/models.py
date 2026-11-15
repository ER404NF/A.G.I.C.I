"""Raw Alpaca API response models (provider-specific, not canonical).

These mirror Alpaca's wire format exactly (spec/milestones/M00.md M0.7.5-
M0.7.8) and are converted to canonical contracts by `mapper.py`. Feature
code must never consume these directly (spec/CONTRACTS.md, Contract rule).
"""

from __future__ import annotations

from datetime import datetime

from pydantic import ConfigDict, Field

from trading_platform.data_sources.raw_model import RawProviderModel


class AlpacaRawBar(RawProviderModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    t: datetime
    o: float
    h: float
    l: float  # noqa: E741 - matches Alpaca's wire field name exactly
    c: float
    v: float
    n: int | None = None
    vw: float | None = None


class AlpacaBarsPage(RawProviderModel):
    """Response shape for both multi-symbol and single-symbol bar endpoints.

    Alpaca's single-symbol endpoint returns ``{"bars": [...], "symbol": "..."}``
    while the multi-symbol endpoint returns ``{"bars": {"AAPL": [...]}}``; both
    are normalized to ``bars: dict[symbol, list[bar]]`` by `parse_bars_page`.
    """

    bars: dict[str, list[AlpacaRawBar]]
    next_page_token: str | None = None


def parse_bars_page(payload: dict) -> AlpacaBarsPage:
    bars = payload.get("bars")
    if isinstance(bars, list):
        symbol = payload.get("symbol")
        if not symbol:
            raise ValueError("single-symbol bars response is missing 'symbol'")
        bars = {symbol: bars}
    return AlpacaBarsPage(bars=bars or {}, next_page_token=payload.get("next_page_token"))


class AlpacaRawQuote(RawProviderModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    t: datetime
    ax: str | None = None
    ap: float
    ask_size: float = Field(alias="as")
    bx: str | None = None
    bp: float
    bs: float
    conditions: list[str] = Field(default_factory=list, alias="c")
    tape: str | None = Field(default=None, alias="z")


class AlpacaLatestQuoteResponse(RawProviderModel):
    symbol: str
    quote: AlpacaRawQuote
