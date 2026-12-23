"""Seed physical exposure for a THROWAWAY database (never the development database).

Usage (from apps/api, after the migrations have run on the e2e database):

    POSTGRES_DB=trading_platform_e2e DATA_ROOT=<the e2e data dir> \\
        uv run python ../../scripts/e2e_seed_exposure.py

It refuses to run unless ``POSTGRES_DB`` ends in ``_e2e``. The records are the small saved pieces of
real EPA and USGS data the tests use, taken in by the product's own collector. Nothing is downloaded
and the feature stays off. Safe to run again: the collector saves nothing twice.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from tests.unit.exposure.pretend import pretend_internet  # noqa: E402
from trading_platform.core.clock import SystemClock  # noqa: E402
from trading_platform.core.config import get_settings  # noqa: E402
from trading_platform.data_sources.config_loader import load_registry_from_yaml  # noqa: E402
from trading_platform.db.engine import create_database_engine  # noqa: E402
from trading_platform.db.session import create_session_factory  # noqa: E402
from trading_platform.exposure.collector import Collector  # noqa: E402


async def main() -> int:
    settings = get_settings()
    if not settings.postgres_db.endswith("_e2e"):
        print("refusing: POSTGRES_DB must end in _e2e", file=sys.stderr)
        return 2
    engine = create_database_engine(settings)
    try:
        collector = Collector(
            create_session_factory(engine),
            SystemClock(),
            pretend_internet(),
            load_registry_from_yaml(settings.data_source_config),
        )
        for year, event in ((2017, "ci38457511"), (2021, "tx2022wmmd")):
            print(await collector.collect_facilities(year))
            print(await collector.collect_one_quake(event))
    finally:
        await engine.dispose()
    return 0


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    raise SystemExit(asyncio.run(main()))
