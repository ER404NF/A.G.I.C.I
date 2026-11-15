"""M0.43 Step 4: provider interface.

Source: spec/milestones/M00.md M0.43. The spec's own sketch is:

    class MarketDataProvider(Protocol):
        async def get_bars(self, request): ...
        async def get_latest_quote(self, instrument_id): ...
        async def stream(self, subscriptions): ...
        async def health(self): ...

    Separate protocols for filings, macro, news and fund data.

Deviations, documented rather than silently made:

1. **Sync, not async.** Every M0 adapter uses a synchronous
   `httpx.Client`, matching M0's own scope (no event loop existed when
   these were built). M01's async runtime (FastAPI/uvicorn) exists now,
   but these M0 adapters are already tested and frozen within M0's own
   scope — these Protocols describe the sync shape actually
   implemented; converting them to `async def` would be a deliberate
   M01-era refactor of already-shipped M0 code, not something this
   module's own existence implies.
2. **No single unified `get_bars(request)` signature.** Each provider's
   query shape is genuinely different (Alpaca needs a symbol + timeframe,
   FRED needs a series id + query mode + as_of, SEC needs a CIK) — a
   single generic `request` object would either lose type information or
   require a large unification refactor of already-tested adapters. So
   each Protocol below names its own domain-appropriate method instead of
   forcing one shared signature; only `close()`/context-manager exit is
   truly universal across every provider built.

Every already-built provider facade already satisfies the relevant
Protocol structurally (Python's `Protocol` is checked by shape, not
inheritance) — this module does not require changing them.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from trading_platform.data_sources.contracts import (
    Filing,
    FundamentalFact,
    NewsEventItem,
    OHLCVBar,
    Quote,
)


@runtime_checkable
class ClosableProvider(Protocol):
    """The one truly universal shape: every provider facade built so far has this."""

    def close(self) -> None: ...


@runtime_checkable
class MarketDataProvider(ClosableProvider, Protocol):
    """Satisfied by AlpacaMarketDataProvider, CoinbaseMarketDataProvider."""

    def get_bars(self, *args: object, **kwargs: object) -> list[OHLCVBar]: ...


@runtime_checkable
class QuoteProvider(ClosableProvider, Protocol):
    """Satisfied by AlpacaMarketDataProvider."""

    def get_latest_quote(self, *args: object, **kwargs: object) -> Quote: ...


@runtime_checkable
class FilingsProvider(ClosableProvider, Protocol):
    """Satisfied by SecEdgarProvider."""

    def get_filings(self, *args: object, **kwargs: object) -> list[Filing]: ...


@runtime_checkable
class FundDataProvider(ClosableProvider, Protocol):
    """Satisfied by SecEdgarProvider (get_fundamental_facts)."""

    def get_fundamental_facts(self, *args: object, **kwargs: object) -> list[FundamentalFact]: ...


@runtime_checkable
class MacroDataProvider(ClosableProvider, Protocol):
    """Satisfied by FredMacroDataProvider, BlsLaborDataProvider, EcbFxProvider,
    FrankfurterFxProvider, TreasuryYieldCurveProvider (method names vary; see
    the module docstring on why a single shared method name isn't forced)."""


@runtime_checkable
class NewsProvider(ClosableProvider, Protocol):
    """Satisfied by FedRssNewsProvider. NOT satisfied by GdeltNewsProvider,
    whose equivalent method is named `search_articles` (a query-driven
    search, not a feed pull) — a real divergence, not forced to match."""

    def get_feed_items(self, *args: object, **kwargs: object) -> list[NewsEventItem]: ...
