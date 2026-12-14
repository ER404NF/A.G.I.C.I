"""Seed SYNTHETIC SEC fundamentals for one seeded instrument of a THROWAWAY database.

Usage (from apps/api, after ``scripts/e2e_seed.py`` has created the instruments):

    POSTGRES_DB=trading_platform_e2e DATA_ROOT=<the e2e data dir> \\
        uv run python ../../scripts/e2e_seed_fundamentals.py

It refuses to run unless ``POSTGRES_DB`` ends in ``_e2e``. Everything here is invented: the company
(Initech Software Inc., instrument INIT), its CIK and every number. It goes through the real
ingestion, normalization and event code, so the browser journey exercises the real API and UI
against rows the product itself wrote. Safe to run again: every step is idempotent.
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from trading_platform.core.config import get_settings
from trading_platform.db.engine import create_database_engine
from trading_platform.db.session import create_session_factory
from trading_platform.fundamentals.ingestion.jobs import ingest_companyfacts, ingest_submissions
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.fundamentals.normalization.service import normalize_issuer
from trading_platform.instruments.enums import RelationshipType
from trading_platform.instruments.models import Instrument, IssuerInstrumentLink
from trading_platform.news.filing_events import bridge_filing_events

CIK = "0009990001"
NAME = "Initech Software Inc."
SYMBOL = "INIT"

# (accession, form, accepted, report period end, 8-K items)
FILINGS = [
    ("0009990001-25-000001", "10-Q", "2025-05-06T20:00:00.000Z", "2025-03-31", ""),
    ("0009990001-25-000002", "10-Q", "2025-08-05T20:00:00.000Z", "2025-06-30", ""),
    ("0009990001-25-000003", "10-Q", "2025-11-05T21:00:00.000Z", "2025-09-30", ""),
    ("0009990001-26-000004", "10-K", "2026-02-20T21:00:00.000Z", "2025-12-31", ""),
    ("0009990001-26-000005", "10-Q", "2026-05-05T20:00:00.000Z", "2026-03-31", ""),
    ("0009990001-26-000006", "8-K", "2026-06-10T13:30:00.000Z", "2026-06-10", "2.02,9.01"),
]

# (start, end, revenue, net income, total assets) per quarter, in the filing that reports it
QUARTERS = [
    ("2025-01-01", "2025-03-31", 100_000_000, 10_000_000, 900_000_000, FILINGS[0]),
    ("2025-04-01", "2025-06-30", 110_000_000, 12_000_000, 920_000_000, FILINGS[1]),
    ("2025-07-01", "2025-09-30", 120_000_000, 13_000_000, 950_000_000, FILINGS[2]),
    ("2025-10-01", "2025-12-31", 130_000_000, 15_000_000, 990_000_000, FILINGS[3]),
    ("2026-01-01", "2026-03-31", 140_000_000, 16_000_000, 1_020_000_000, FILINGS[4]),
]


def submissions() -> bytes:
    filings = {
        "accessionNumber": [f[0] for f in FILINGS],
        "filingDate": [f[2][:10] for f in FILINGS],
        "acceptanceDateTime": [f[2] for f in FILINGS],
        "form": [f[1] for f in FILINGS],
        "reportDate": [f[3] for f in FILINGS],
        "primaryDocument": [f"{f[0]}.htm" for f in FILINGS],
        "items": [f[4] for f in FILINGS],
        "isXBRL": [0 if f[1] == "8-K" else 1 for f in FILINGS],
        "isInlineXBRL": [0 if f[1] == "8-K" else 1 for f in FILINGS],
    }
    return json.dumps({"cik": CIK, "name": NAME, "filings": {"recent": filings}}).encode()


def companyfacts() -> bytes:
    def entry(start: str | None, end: str, val: int, filing: tuple[str, ...]) -> dict:  # type: ignore[type-arg]
        body = {"end": end, "val": val, "accn": filing[0], "form": filing[1], "filed": filing[2][:10]}
        if start:
            body["start"] = start
        return body

    revenue = [entry(q[0], q[1], q[2], q[5]) for q in QUARTERS]
    revenue.append(entry("2025-01-01", "2025-12-31", 460_000_000, FILINGS[3]))  # the fiscal year
    income = [entry(q[0], q[1], q[3], q[5]) for q in QUARTERS]
    assets = [entry(None, q[1], q[4], q[5]) for q in QUARTERS]

    def concept(label: str, entries: list[dict]) -> dict:  # type: ignore[type-arg]
        return {"label": label, "units": {"USD": entries}}

    return json.dumps(
        {
            "cik": int(CIK),
            "entityName": NAME,
            "facts": {
                "us-gaap": {
                    "Revenues": concept("Revenues", revenue),
                    "NetIncomeLoss": concept("Net income", income),
                    "Assets": concept("Assets", assets),
                }
            },
        }
    ).encode()


async def main() -> int:
    settings = get_settings()
    if not settings.postgres_db.endswith("_e2e"):
        print(f"REFUSING: POSTGRES_DB is {settings.postgres_db!r}; it must end with '_e2e'.")
        return 2
    root = Path(settings.data.root)
    if root.resolve() == (Path(__file__).resolve().parents[1] / "data"):
        print("REFUSING: set DATA_ROOT to a scratch directory, not the repository data root.")
        return 2

    store_root = root / "raw" / "sec"
    store_root.mkdir(parents=True, exist_ok=True)
    store = RawArtifactStore(store_root)
    # Fixed synthetic observation time for repeatable point-in-time browser assertions.
    now = datetime(2026, 6, 11, 12, tzinfo=UTC)
    engine = create_database_engine(settings)
    try:
        factory = create_session_factory(engine)
        async with factory() as session:
            instrument_id = (
                await session.execute(
                    select(Instrument.instrument_id).where(Instrument.display_symbol == SYMBOL)
                )
            ).scalar_one_or_none()
            if instrument_id is None:
                print(f"REFUSING: instrument {SYMBOL} is not seeded: run scripts/e2e_seed.py first.")
                return 2
            sub = await ingest_submissions(
                session,
                store,
                content=submissions(),
                source_url=f"https://data.sec.gov/submissions/CIK{CIK}.json",
                retrieved_at=now,
            )
            await ingest_companyfacts(
                session,
                store,
                content=companyfacts(),
                source_url=f"https://data.sec.gov/api/xbrl/companyfacts/CIK{CIK}.json",
                retrieved_at=now,
                issuer_name=NAME,
            )
            linked = (
                await session.execute(
                    select(IssuerInstrumentLink.link_id).where(
                        IssuerInstrumentLink.issuer_id == sub.issuer_id,
                        IssuerInstrumentLink.instrument_id == instrument_id,
                    )
                )
            ).first()
            if linked is None:
                session.add(
                    IssuerInstrumentLink(
                        issuer_id=sub.issuer_id,
                        instrument_id=instrument_id,
                        relationship_type=RelationshipType.ISSUER.value,
                    )
                )
                await session.flush()
            run = await normalize_issuer(session, sub.issuer_id, now=now)
            # the same filings as news items and events tied to the company and the instrument,
            # made by the product's own bridge (M9.5), after the instrument link exists
            news_root = root / "raw" / "news"
            news_root.mkdir(parents=True, exist_ok=True)
            bridged = await bridge_filing_events(
                session, RawArtifactStore(news_root), now=now, issuer_id=sub.issuer_id
            )
            await session.commit()
            print(
                f"fundamentals seeded for {SYMBOL} (issuer {sub.issuer_id}): "
                f"{run.facts_total} normalized facts, {len(FILINGS)} filings, "
                f"{bridged.events_created} events"
            )
    finally:
        await engine.dispose()
    return 0


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    raise SystemExit(asyncio.run(main()))
