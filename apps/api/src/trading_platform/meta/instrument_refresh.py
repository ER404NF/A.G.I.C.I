"""``instruments.refresh``: load the instrument list as a background job (ADR-0103).

The same pipeline as ``trading-platform instrument-master refresh --all`` followed, when the
owner's Alpaca keys are set, by ``instrument-master alpaca-assets --execute`` (US charts need that
mapping). Each source stands alone: one that fails or needs a setting is reported, not fatal.
Running it twice is safe, so an interrupted job may simply run again.

Never in the installed app, whatever is saved there: its instruments are the built-in currency
pairs. Nasdaq's terms do not clearly allow this download, and the other lists give a user nothing
without it (ADR-0103). The API refuses the request there and this module refuses the job.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from trading_platform.jobs.handlers import JobContext

JOB_TYPE = "instruments.refresh"
_COINBASE_LIST = "coinbase_public_products"
_LOADED = frozenset({"OK", "NOT_MODIFIED"})

logger = logging.getLogger(__name__)


class NothingLoaded(RuntimeError):
    pass


async def handle(context: JobContext) -> dict[str, Any]:
    from trading_platform.core.config import get_settings
    from trading_platform.db.engine import create_database_engine
    from trading_platform.db.session import create_session_factory

    engine = create_database_engine(get_settings())
    try:
        return await refresh_instrument_list(create_session_factory(engine))
    finally:
        await engine.dispose()


async def refresh_instrument_list(factory: async_sessionmaker[AsyncSession]) -> dict[str, Any]:
    from trading_platform.data_sources.directory_fetch import HttpDirectoryFetcher
    from trading_platform.instruments.cli import _load_config, _user_agents
    from trading_platform.instruments.master_service import DEFAULT_SOURCE_ORDER, refresh_sources
    from trading_platform.instruments.sources.base import SnapshotStore

    settings, config = _load_config()
    if settings.desktop_mode:
        raise NothingLoaded("The installed app has a built-in list and downloads none.")
    sources = [
        source
        for source in DEFAULT_SOURCE_ORDER
        if source != _COINBASE_LIST or settings.market_data_coinbase_enabled
    ]
    async with HttpDirectoryFetcher(
        allowed_hosts=config.allowed_hosts(), user_agent="TradingResearchPlatform/0.1"
    ) as fetcher:
        outcomes = await refresh_sources(
            factory,
            SnapshotStore(settings.data.root),
            fetcher,
            config,
            sources,
            now=datetime.now(UTC),
            user_agents=_user_agents(),
        )
    loaded = [o.source_id for o in outcomes if o.status in _LOADED]
    skipped = [
        {"source": o.source_id, "reason": (o.detail or o.status)[:200]}
        for o in outcomes
        if o.status not in _LOADED
    ]
    if not loaded:
        raise NothingLoaded("No instrument list could be loaded. Check the internet connection.")
    return {"loaded": loaded, "skipped": skipped, "us_market_mapping": await _map_alpaca(factory)}


async def _map_alpaca(factory: async_sessionmaker[AsyncSession]) -> str:
    """``done``, ``no_keys`` or ``failed`` (the reason is in the log)."""

    from trading_platform.instruments.alpaca_mapping import refresh_alpaca_mapping
    from trading_platform.instruments.cli import _alpaca_assets_source

    source = _alpaca_assets_source()
    if source is None:
        return "no_keys"
    try:
        async with factory() as session:
            report = await refresh_alpaca_mapping(
                session, source, observed_at=datetime.now(UTC), execute=True
            )
            if report.error is not None:
                logger.warning("the Alpaca asset list was not loaded: %s", report.error)
                return "failed"
            await session.commit()
            return "done"
    except Exception:  # noqa: BLE001 - the lists that did load stay loaded
        logger.exception("the Alpaca asset list was not loaded")
        return "failed"
    finally:
        await source.aclose()
