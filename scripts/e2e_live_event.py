"""Create or remove ONE synthetic market event in a THROWAWAY database, for the live-delivery browser
test (``apps/web/e2e/live-events.spec.ts``), which needs an event to appear while a page is open.

Usage (from apps/api):

    POSTGRES_DB=trading_platform_e2e uv run python ../../scripts/e2e_live_event.py create
    POSTGRES_DB=trading_platform_e2e uv run python ../../scripts/e2e_live_event.py delete <event id>

``create`` prints the new event's id and nothing else. It refuses to run unless ``POSTGRES_DB`` ends
in ``_e2e``. The event has no item behind it (the events feed shows its type), is typed CREDIT_RATING
(which no other e2e data uses) and is removed again by ``delete``.
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import UTC, datetime

from sqlalchemy import delete

from trading_platform.core.config import get_settings
from trading_platform.db.engine import create_database_engine
from trading_platform.db.session import create_session_factory
from trading_platform.news.models import MarketEvent
from trading_platform.news.taxonomy import TAXONOMY_VERSION

RULE = "e2e.live"


async def main(argv: list[str]) -> int:
    settings = get_settings()
    if not settings.postgres_db.endswith("_e2e"):
        print(f"REFUSING: POSTGRES_DB is {settings.postgres_db!r}; it must end with '_e2e'.")
        return 2
    if not argv or argv[0] not in ("create", "delete") or (argv[0] == "delete" and len(argv) != 2):
        print("usage: e2e_live_event.py create | delete <event id>")
        return 2
    engine = create_database_engine(settings)
    try:
        factory = create_session_factory(engine)
        async with factory() as session:
            if argv[0] == "create":
                event_id = uuid.uuid4()
                session.add(
                    MarketEvent(
                        event_id=event_id,
                        event_type="CREDIT_RATING",
                        first_public_observed_at=datetime.now(UTC),
                        confidence="REPORTED",
                        classification_rule=RULE,
                        taxonomy_version=TAXONOMY_VERSION,
                    )
                )
                await session.commit()
                print(event_id)
            else:
                await session.execute(
                    delete(MarketEvent).where(
                        MarketEvent.event_id == uuid.UUID(argv[1]),
                        MarketEvent.classification_rule == RULE,
                    )
                )
                await session.commit()
    finally:
        await engine.dispose()
    return 0


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    raise SystemExit(asyncio.run(main(sys.argv[1:])))
