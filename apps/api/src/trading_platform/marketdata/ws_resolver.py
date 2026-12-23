"""Server-side resolution of browser subscriptions (M4.69-M4.70).

A browser names only ``(instrument_id, channels)``. Everything else is decided here from data
the SERVER holds: the instrument master row, the deterministic provider resolver and the source
policy. The result is either a source (provider/feed/quality) or one of the explicit rejection
reasons of M4.70; a browser can never influence which provider or URL is used.

Instrument lookups are asynchronous but the bus resolves synchronously, so the WebSocket handler
first PREFETCHES the instruments a request mentions (``load_instruments``) and then hands the bus
a resolver over that snapshot.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import Instrument, Venue
from trading_platform.marketdata.bus import Channel, RejectReason, Resolution
from trading_platform.marketdata.providers.policy import (
    DeploymentMode,
    MarketDataPurpose,
    SourcePolicy,
)
from trading_platform.marketdata.providers.resolver import (
    DataKind,
    InstrumentContext,
    MarketDataResolver,
)

# Providers that can stream live data (M4.10, M4.20); reference/manual/unofficial ones cannot.
LIVE_PROVIDERS = frozenset({"alpaca", "coinbase_exchange", "tiingo"})


@dataclass(frozen=True)
class InstrumentSnapshot:
    context: InstrumentContext
    active: bool


async def load_instruments(
    session: AsyncSession, instrument_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, InstrumentSnapshot]:
    ids = list(dict.fromkeys(instrument_ids))
    if not ids:
        return {}
    rows = (
        await session.execute(
            select(Instrument, Venue.mic, Venue.country_code)
            .outerjoin(Venue, Venue.venue_id == Instrument.primary_venue_id)
            .where(Instrument.instrument_id.in_(ids))
        )
    ).all()
    return {
        instrument.instrument_id: InstrumentSnapshot(
            InstrumentContext(InstrumentType(instrument.instrument_type), mic, country),
            instrument.lifecycle_status == LifecycleStatus.ACTIVE.value,
        )
        for instrument, mic, country in rows
    }


class PrefetchedResolver:
    def __init__(
        self,
        snapshots: dict[uuid.UUID, InstrumentSnapshot],
        resolver: MarketDataResolver,
        *,
        deployment_mode: DeploymentMode,
        policy: SourcePolicy,
    ) -> None:
        self._snapshots = snapshots
        self._resolver = resolver
        self._mode = deployment_mode
        self._policy = policy

    def resolve(self, instrument_id: uuid.UUID, channel: Channel) -> Resolution:
        snapshot = self._snapshots.get(instrument_id)
        if snapshot is None:
            return Resolution(rejected=RejectReason.NO_PROVIDER_MAPPING)
        if not snapshot.active:
            return Resolution(rejected=RejectReason.INSTRUMENT_INACTIVE)
        purpose = (
            MarketDataPurpose.LATEST_UI
            if channel is not Channel.BAR_1M
            else MarketDataPurpose.CHART
        )
        decision = self._resolver.resolve(
            snapshot.context,
            data_kind=DataKind.LATEST,
            purpose=purpose,
            deployment_mode=self._mode,
        )
        if not decision.available or decision.provider_id is None:
            reason = decision.reason.lower()
            if "not configured" in reason:
                return Resolution(rejected=RejectReason.SOURCE_NOT_CONFIGURED)
            if decision.requested_provider is None:
                return Resolution(rejected=RejectReason.NO_PROVIDER_MAPPING)
            return Resolution(rejected=RejectReason.SOURCE_UNAVAILABLE)
        if decision.provider_id not in LIVE_PROVIDERS:
            # e.g. an unofficial/delayed or reference source: fine for snapshots, not for a stream
            return Resolution(rejected=RejectReason.UNSUPPORTED_CHANNEL)
        return Resolution(decision.provider_id, decision.feed_id, decision.quality)
