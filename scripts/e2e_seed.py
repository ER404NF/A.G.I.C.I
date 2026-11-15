"""Seed a THROWAWAY database for browser E2E runs (never the development database).

Usage (from apps/api, so the project environment is used):

    POSTGRES_DB=trading_platform_e2e DATA_ROOT=<empty dir> \\
        uv run alembic upgrade head
    POSTGRES_DB=trading_platform_e2e DATA_ROOT=<empty dir> \\
        uv run python ../../scripts/e2e_seed.py

It refuses to run unless ``POSTGRES_DB`` ends in ``_e2e``, so it cannot pollute real
data. It creates the E2E owner (``E2E_OWNER_EMAIL`` / ``E2E_OWNER_PASSWORD``) and imports
SYNTHETIC listing files (invented company names, documented Nasdaq Trader format) through
the real import -> reconcile -> search-index pipeline, so the UI is exercised against real
backend behaviour without any market data being fabricated or downloaded.
"""

from __future__ import annotations

import asyncio
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from trading_platform.cli import _create_owner
from trading_platform.core.clock import SystemClock
from trading_platform.core.config import get_settings
from trading_platform.db.engine import create_database_engine
from trading_platform.db.session import create_session_factory
from trading_platform.instruments.master_service import refresh_from_snapshot
from trading_platform.instruments.sources.base import RawSnapshot, SnapshotStore

_LISTED = "Symbol|Security Name|Market Category|Test Issue|Financial Status|Round Lot Size|ETF|NextShares"
_OTHER = "ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Round Lot Size|Test Issue|NASDAQ Symbol"
_FOOTER = "File Creation Time: 0910202623:00|||||||"

# Invented issuers only (nothing here is real market data).
_NASDAQ = [
    ("ACME", "Acme Robotics Inc. - Common Stock", "N"),
    ("GLOBX", "Globex Holdings Corp - Common Stock", "N"),
    ("INIT", "Initech Software Inc. - Common Stock", "N"),
    ("HOOLI", "Hooli Networks Inc. - Common Stock", "N"),
    ("QQQX", "Example Growth ETF Trust", "Y"),
    ("WAYNE", "Wayne Industries Ltd - Common Stock", "N"),
    ("STARK", "Stark Dynamics Inc. - Common Stock", "N"),
    ("UMBR", "Umbrella Biotech Inc. - Common Stock", "N"),
]
_OTHER_LISTED = [
    ("DUPL", "Duplicate Ticker Co Common Stock", "N"),  # NYSE
    ("SPYX", "Example S&P Index ETF Trust", "P"),  # NYSE Arca
    ("BRK.X", "Berkline Group Class B Common Stock", "N"),
]


def _other_file() -> bytes:
    rows = "".join(
        f"{s}|{n}|{ex}|{s}|{'Y' if 'ETF' in n else 'N'}|100|N|{s.replace('.', '/')}\n"
        for s, n, ex in _OTHER_LISTED
    )
    # DUPL also exists on Nasdaq under a different issuer: same ticker, two markets
    return f"{_OTHER}\n{rows}{_FOOTER}\n".encode()


def _dupl_on_nasdaq() -> bytes:
    rows = "".join(f"{s}|{n}|Q|N|N|100|{etf}|N\n" for s, n, etf in _NASDAQ)
    rows += "DUPL|Duplicate Ticker Holdings Ltd - Common Stock|Q|N|N|100|N|N\n"
    return f"{_LISTED}\n{rows}{_FOOTER}\n".encode()


async def main() -> int:
    settings = get_settings()
    if not settings.postgres_db.endswith("_e2e"):
        print(f"REFUSING: POSTGRES_DB is {settings.postgres_db!r}; it must end with '_e2e'.")
        return 2
    if Path(settings.data.root).resolve() == (Path(__file__).resolve().parents[1] / "data"):
        print("REFUSING: set DATA_ROOT to a scratch directory, not the repository data root.")
        return 2

    email = os.environ.get("E2E_OWNER_EMAIL", "owner@example.com")
    password = os.environ.get("E2E_OWNER_PASSWORD", "devpassword123")
    engine = create_database_engine(settings)
    try:
        factory = create_session_factory(engine)
        ok, detail = await _create_owner(
            factory, email=email, password=password, recover=True, clock=SystemClock()
        )
        print(f"owner: {'ok' if ok else 'FAILED'} - {detail}")
        store = SnapshotStore(settings.data.root)
        now = datetime.now(UTC)
        for source_id, name, content in (
            ("nasdaq_listed", "nasdaqlisted.txt", _dupl_on_nasdaq()),
            ("nasdaq_other_listed", "otherlisted.txt", _other_file()),
        ):
            snapshot = RawSnapshot(source_id, f"file:///{name}", content, now, name)
            result = await refresh_from_snapshot(factory, store, source_id, snapshot, now=now)
            print(f"{source_id}: {result.outcome} applied={result.applied} plan={result.plan}")
            if result.outcome == "REJECTED":
                return 1
    finally:
        await engine.dispose()
    print("seeded. Symbols: ACME GLOBX INIT HOOLI QQQX WAYNE STARK UMBR DUPL(x2) SPYX BRK.X")
    return 0


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    raise SystemExit(asyncio.run(main()))
