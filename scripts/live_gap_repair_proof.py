"""live_gap_repair_proof.py: record one WS_DISCONNECT gap for an instrument in a recent window of the
database named by the environment, so that ``market-data repair-gaps --execute`` can be run against the
REAL provider (CLOSEOUT 04-04). It writes one ``market_data_gaps`` row (the same row the live manager
writes on a drop) and nothing else; the repair itself is the product's own command.

    POSTGRES_DB=trading_platform_e2e DATA_ROOT=... uv run python ../../scripts/live_gap_repair_proof.py \
        --instrument <uuid> --minutes-ago 90 --length-minutes 20
"""

from __future__ import annotations

import argparse
import asyncio
import selectors
import sys
import uuid
from datetime import UTC, datetime, timedelta

from trading_platform.core.config import get_settings
from trading_platform.db.engine import create_database_engine
from trading_platform.db.session import create_session_factory
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.enums import GapReason
from trading_platform.marketdata.gaps import DetectedGap
from trading_platform.marketdata.models import NS_PER_SECOND


async def main(args: argparse.Namespace) -> int:
    engine = create_database_engine(get_settings())
    try:
        factory = create_session_factory(engine)
        end = (datetime.now(UTC) - timedelta(minutes=args.minutes_ago)).replace(second=0, microsecond=0)
        start = end - timedelta(minutes=args.length_minutes)
        start_ns, end_ns = int(start.timestamp()) * NS_PER_SECOND, int(end.timestamp()) * NS_PER_SECOND
        async with factory() as session:
            created = await repo.record_gaps(
                session,
                [DetectedGap(start_ns, end_ns, args.length_minutes, GapReason.WS_DISCONNECT)],
                instrument_id=uuid.UUID(args.instrument),
                provider_id="coinbase_exchange",
                feed_id="ws",
                data_kind="bars",
                timeframe_seconds=60,
                detected_at=datetime.now(UTC),
            )
            await session.commit()
        print(f"gap [{start.isoformat()}, {end.isoformat()}) recorded: new={created}")
        return 0
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--instrument", required=True)
    parser.add_argument("--minutes-ago", type=int, default=90)
    parser.add_argument("--length-minutes", type=int, default=20)
    arguments = parser.parse_args()
    if sys.platform == "win32":  # psycopg needs the selector loop
        sys.exit(asyncio.run(main(arguments), loop_factory=asyncio.SelectorEventLoop))
    sys.exit(asyncio.run(main(arguments)))
