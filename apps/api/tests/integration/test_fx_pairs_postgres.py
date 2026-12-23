"""ADR-0102: the pairs are added once, are searchable, and resolve to the forex feed."""

from __future__ import annotations

from datetime import UTC, datetime

from tests.integration.conftest import Factory
from trading_platform.instruments.enums import InstrumentType
from trading_platform.instruments.fx_pairs import PAIRS, ensure_fx_pairs, pair_id
from trading_platform.instruments.models import Instrument, InstrumentSearchDocument
from trading_platform.marketdata.providers.policy import DeploymentMode, SourcePolicy
from trading_platform.marketdata.providers.resolver import (
    DataKind,
    InstrumentContext,
    MarketDataPurpose,
    MarketDataResolver,
    ResolverConfig,
)

NOW = datetime(2026, 12, 13, 9, tzinfo=UTC)


async def test_pairs_are_added_once_with_stable_ids(factory: Factory) -> None:
    async with factory() as session, session.begin():
        assert await ensure_fx_pairs(session, now=NOW) == len(PAIRS)
    async with factory() as session, session.begin():
        assert await ensure_fx_pairs(session, now=NOW) == 0
        euro = await session.get(Instrument, pair_id("EUR/USD"))
        assert euro is not None and (euro.base_currency, euro.quote_currency) == ("EUR", "USD")
        document = await session.get(InstrumentSearchDocument, pair_id("EUR/USD"))
        assert document is not None and document.primary_symbol == "EUR/USD"


def test_a_spot_pair_needs_the_token_and_is_personal_use_only() -> None:
    context = InstrumentContext(InstrumentType.FX_SPOT_PAIR, None, None)

    def resolve(configured: bool, mode: DeploymentMode):  # type: ignore[no-untyped-def]
        policy = SourcePolicy(enabled_overrides={"tiingo": configured})
        resolver = MarketDataResolver(policy, ResolverConfig(tiingo_configured=configured))
        return resolver.resolve(
            context,
            data_kind=DataKind.LATEST,
            purpose=MarketDataPurpose.LATEST_UI,
            deployment_mode=mode,
        )

    ready = resolve(True, DeploymentMode.LOCAL_PERSONAL)
    assert (ready.available, ready.provider_id, ready.feed_id) == (True, "tiingo", "fx")
    assert not resolve(False, DeploymentMode.LOCAL_PERSONAL).available
    assert not resolve(True, DeploymentMode.PUBLIC).available
