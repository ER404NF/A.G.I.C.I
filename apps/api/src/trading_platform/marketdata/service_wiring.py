"""The market-data query service as the CLI and the worker build it (not the API: that one is a
FastAPI dependency).

The resolver learns whether Alpaca is configured from the same place everything else does (the two
key variables, as booleans), the policy is the default one, and the deployment mode is the personal
local one this project runs in. Nothing here reads a secret value."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.core.config import provider_credentials_present
from trading_platform.data_sources.coinbase_gate import alpaca_allowed, coinbase_allowed
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.providers.policy import DeploymentMode, SourcePolicy
from trading_platform.marketdata.providers.registry import ALPACA_CREDENTIALS, TIINGO_CREDENTIALS
from trading_platform.marketdata.providers.resolver import MarketDataResolver, ResolverConfig
from trading_platform.marketdata.query_service import MarketDataQueryService

PresenceCheck = Callable[[Sequence[str]], dict[str, bool]]


def resolver_config(presence: PresenceCheck = provider_credentials_present) -> ResolverConfig:
    """Which keyed providers are set, from presence only."""

    present = presence((*ALPACA_CREDENTIALS, *TIINGO_CREDENTIALS))
    return ResolverConfig(
        alpaca_configured=all(present[name] for name in ALPACA_CREDENTIALS),
        tiingo_configured=all(present[name] for name in TIINGO_CREDENTIALS),
    )


def source_policy(config: ResolverConfig | None = None) -> SourcePolicy:
    """The default rules, with a personal-use feed on only once its token has been added and
    Coinbase only where its setting is on. The installed app has neither Coinbase nor Alpaca."""

    keyed = config or resolver_config()
    return SourcePolicy(
        enabled_overrides={
            "tiingo": keyed.tiingo_configured,
            "coinbase_exchange": coinbase_allowed(),
            "alpaca": alpaca_allowed(),
        }
    )


def make_query_service(session: AsyncSession, root: Path) -> MarketDataQueryService:
    policy = source_policy()
    resolver = MarketDataResolver(policy, resolver_config())
    return MarketDataQueryService(
        session,
        HistoricalBarStore(root),
        resolver,
        policy,
        deployment_mode=DeploymentMode.LOCAL_PERSONAL,
    )
