"""The market-data query service as the CLI and the worker build it (not the API: that one is a
FastAPI dependency).

The resolver learns whether Alpaca is configured from the same place everything else does (the two
key variables, as booleans), the policy is the default one, and the deployment mode is the personal
local one this project runs in. Nothing here reads a secret value."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.core.config import provider_credentials_present
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.providers.policy import DeploymentMode, SourcePolicy
from trading_platform.marketdata.providers.registry import ALPACA_CREDENTIALS
from trading_platform.marketdata.providers.resolver import MarketDataResolver, ResolverConfig
from trading_platform.marketdata.query_service import MarketDataQueryService


def make_query_service(session: AsyncSession, root: Path) -> MarketDataQueryService:
    present = provider_credentials_present(ALPACA_CREDENTIALS)
    policy = SourcePolicy()
    resolver = MarketDataResolver(policy, ResolverConfig(alpaca_configured=all(present.values())))
    return MarketDataQueryService(
        session,
        HistoricalBarStore(root),
        resolver,
        policy,
        deployment_mode=DeploymentMode.LOCAL_PERSONAL,
    )
