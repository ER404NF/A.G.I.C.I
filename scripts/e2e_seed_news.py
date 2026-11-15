"""Seed SYNTHETIC news for a THROWAWAY database (never the development database).

Usage (from apps/api, after the migrations have run on the e2e database):

    POSTGRES_DB=trading_platform_e2e DATA_ROOT=<the e2e data dir> \\
        uv run python ../../scripts/e2e_seed_news.py

It refuses to run unless ``POSTGRES_DB`` ends in ``_e2e``. The two sources ("Example Central Bank" and
"Example Daily") and every headline are invented and say so: no real publisher's name is attached to
text it never published. The items go through the real ``observe_item`` pipeline, including a
correction (a second version of one headline), a retraction recorded the way the ``news mark``
command records one, a timestamp with no zone and a hostile link, so the browser journey exercises
what the product itself wrote. Safe to run again: it does nothing if the
synthetic sources already have items.
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select

from trading_platform.core.config import get_settings
from trading_platform.db.engine import create_database_engine
from trading_platform.db.session import create_session_factory
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news.corrections import record_status
from trading_platform.news.link_corrections import add_link
from trading_platform.news.macro import add_value
from trading_platform.news.ingestion import Fetch, IncomingItem, observe_item
from trading_platform.instruments.models import Instrument
from trading_platform.news.models import (
    MarketEvent,
    MarketEventNews,
    NewsItem,
    NewsSource,
    MacroReleaseValue,
    ScheduledEvent,
)
from trading_platform.news.schedule import create_scheduled_event, revise_scheduled_event
from trading_platform.news.taxonomy import TAXONOMY_VERSION

BANK = "example_central_bank"
DAILY = "example_daily"


def rfc822(moment: datetime) -> str:
    return moment.strftime("%a, %d %b %Y %H:%M:%S GMT")


CHART_RULE = "e2e.chart_marker"
# (item id, headline, event type, days ago, hour of that day): the first two land on one daily bar, so
# the chart shows them as ONE marker with a count; the third is a lone marker on another bar
CHART_EVENTS = (
    ("cm-001", "Example Central Bank publishes its meeting minutes", "CENTRAL_BANK_MINUTES", 45, 9),
    ("cm-002", "Example Central Bank releases a policy statement", "CENTRAL_BANK_RATE_DECISION", 45, 15),
    ("cm-003", "Example Central Bank announces a speaking calendar", "CENTRAL_BANK_SPEECH", 33, 12),
)


async def seed_chart_events(session, store: RawArtifactStore, now: datetime) -> str:  # type: ignore[no-untyped-def]
    """Three invented events tied by hand to the BTC-USD instrument (the one the e2e charts draw),
    well inside its stored history, so the chart's event markers and its list can be checked against
    the real API. Idempotent: does nothing once they exist or when there is no BTC-USD."""

    done = (
        await session.execute(
            select(func.count())
            .select_from(MarketEvent)
            .where(MarketEvent.classification_rule == CHART_RULE)
        )
    ).scalar_one()
    if done:
        return f"chart events already seeded ({done})"
    instrument_id = (
        await session.execute(
            select(Instrument.instrument_id).where(Instrument.display_symbol == "BTC-USD")
        )
    ).scalar_one_or_none()
    if instrument_id is None:
        return "no BTC-USD instrument: chart events skipped"
    if await session.get(NewsSource, BANK) is None:
        session.add(
            NewsSource(
                source_id=BANK,
                display_name="Example Central Bank (synthetic)",
                authority_class="PRIMARY_CENTRAL_BANK",
            )
        )
        await session.flush()
    for item_id, title, kind, days_ago, hour in CHART_EVENTS:
        seen = (now - timedelta(days=days_ago)).replace(hour=hour, minute=0, second=0, microsecond=0)
        result = await observe_item(
            session,
            store,
            BANK,
            IncomingItem(
                title=title, source_item_id=item_id, published_at=rfc822(seen - timedelta(minutes=1))
            ),
            Fetch("https://feeds.example.invalid/feed.xml", seen, 200, b"<synthetic/>"),
        )
        event_id = uuid.uuid5(uuid.NAMESPACE_URL, f"agici-e2e-chart-event/{item_id}")
        session.add(
            MarketEvent(
                event_id=event_id,
                event_type=kind,
                event_time=seen - timedelta(minutes=1),
                first_public_observed_at=seen,
                confidence="REPORTED",
                primary_source_news_id=result.news_id,
                classification_rule=CHART_RULE,
                taxonomy_version=TAXONOMY_VERSION,
            )
        )
        await session.flush()
        session.add(MarketEventNews(event_id=event_id, news_id=result.news_id))
        await session.flush()
        await add_link(
            session,
            event_id,
            instrument_id=instrument_id,
            note="Synthetic test link, made the way a person would make one.",
            now=now,
        )
    return f"chart events seeded: {len(CHART_EVENTS)} events tied to BTC-USD"


async def seed_calendar(session, now: datetime) -> str:  # type: ignore[no-untyped-def]
    """Three invented calendar entries, so the Scheduled tab can be checked against the real API: a
    meeting that was moved a day after it was first recorded, a window that is only expected, and a
    release that was cancelled. Recorded through the product's own functions (so each carries its
    audit event), three years ahead so they stay "upcoming" however long this database lives.
    Idempotent: does nothing once the first one exists."""

    taken = await session.scalar(
        select(func.count())
        .select_from(ScheduledEvent)
        .where(ScheduledEvent.calendar_key.like("example-%"))
    )
    if taken:
        return f"calendar already seeded ({taken} entries)"
    meeting = (now + timedelta(days=3 * 365)).replace(hour=19, minute=0, second=0, microsecond=0)
    basis = "Invented for the end-to-end tests (synthetic)."
    await create_scheduled_event(
        session,
        calendar_key="example-meeting",
        title="Example Central Bank policy meeting (synthetic)",
        expected_event_type="CENTRAL_BANK_RATE_DECISION",
        start=meeting,
        status="CONFIRMED",
        basis=basis,
        now=now - timedelta(minutes=30),
    )
    await revise_scheduled_event(
        session,
        "example-meeting",
        start=meeting + timedelta(days=1),
        end=None,
        status="CONFIRMED",
        basis="The invented bank announced a change (synthetic).",
        note="Moved a day, invented for the tests.",
        now=now - timedelta(minutes=10),
    )
    await create_scheduled_event(
        session,
        calendar_key="example-earnings-window",
        title="Example Co. quarterly report window (synthetic)",
        expected_event_type="EARNINGS",
        start=meeting + timedelta(days=20),
        end=meeting + timedelta(days=22),
        status="EXPECTED",
        basis=basis,
        now=now - timedelta(minutes=20),
    )
    await create_scheduled_event(
        session,
        calendar_key="example-cancelled-release",
        title="Example inflation release (synthetic)",
        expected_event_type="INFLATION_RELEASE",
        start=meeting + timedelta(days=10),
        status="CONFIRMED",
        basis=basis,
        now=now - timedelta(minutes=15),
    )
    await revise_scheduled_event(
        session,
        "example-cancelled-release",
        start=meeting + timedelta(days=10),
        end=None,
        status="CANCELLED",
        basis="The invented statistics office cancelled it (synthetic).",
        now=now - timedelta(minutes=5),
    )
    return "calendar seeded: 3 entries (one moved, one a window, one cancelled)"


async def seed_macro(session, now: datetime) -> str:  # type: ignore[no-untyped-def]
    """Two invented macro series, so the Macro tab can be checked against the real API: ten monthly
    releases of one (each with a consensus a person wrote down before it came out, beating or missing
    it by 0.1, so the later ones have a standardized surprise) and one release of another with no
    consensus at all (so its surprise says why it is missing). Recorded through the product's own
    function, with the moments they would have had. Idempotent."""

    taken = await session.scalar(
        select(func.count())
        .select_from(MacroReleaseValue)
        .where(MacroReleaseValue.series_key.like("example.%"))
    )
    if taken:
        return f"macro values already seeded ({taken} rows)"
    office = "Example Statistics Office (synthetic)"
    link = "https://stats.example.invalid/release"
    first = now.replace(hour=13, minute=30, second=0, microsecond=0) - timedelta(days=30 * 10)
    for n in range(10):
        released = first + timedelta(days=30 * n)
        month = (released - timedelta(days=30)).strftime("%Y-%m")
        await add_value(
            session,
            series_key="example.cpi.yoy",
            kind="ACTUAL",
            period=month,
            value="3.1" if n % 2 == 0 else "2.9",
            unit="PERCENT",
            seasonal_adjustment="SA",
            release_time=released,
            source_name=office,
            basis="Invented for the end-to-end tests (synthetic).",
            source_url=link,
            now=released + timedelta(minutes=3),
        )
        await add_value(
            session,
            series_key="example.cpi.yoy",
            kind="CONSENSUS",
            period=month,
            value="3.0",
            unit="PERCENT",
            seasonal_adjustment="SA",
            release_time=released - timedelta(days=1),
            source_name="Example Consensus Provider (synthetic)",
            basis="Invented survey of invented economists (synthetic).",
            now=released - timedelta(hours=2),
        )
    released = now - timedelta(days=2)
    await add_value(
        session,
        series_key="example.jobs.level",
        kind="ACTUAL",
        period=(released - timedelta(days=30)).strftime("%Y-%m"),
        value="151",
        unit="THOUSANDS",
        seasonal_adjustment="SA",
        release_time=released,
        source_name=office,
        basis="Invented for the end-to-end tests (synthetic).",
        source_url=link,
        now=released + timedelta(minutes=3),
    )
    return "macro seeded: example.cpi.yoy (10 releases with a consensus), example.jobs.level (none)"


async def main() -> int:
    settings = get_settings()
    if not settings.postgres_db.endswith("_e2e"):
        print(f"REFUSING: POSTGRES_DB is {settings.postgres_db!r}; it must end with '_e2e'.")
        return 2
    root = Path(settings.data.root)
    if root.resolve() == (Path(__file__).resolve().parents[1] / "data"):
        print("REFUSING: set DATA_ROOT to a scratch directory, not the repository data root.")
        return 2

    store_root = root / "raw" / "news"
    store_root.mkdir(parents=True, exist_ok=True)
    store = RawArtifactStore(store_root)
    now = datetime.now(UTC)
    engine = create_database_engine(settings)
    try:
        factory = create_session_factory(engine)
        async with factory() as session:
            existing = (
                await session.execute(
                    select(func.count())
                    .select_from(NewsItem)
                    .where(NewsItem.source_id.in_((BANK, DAILY)))
                )
            ).scalar_one()
            if existing:
                print(f"synthetic news already seeded ({existing} items)")
                print(await seed_chart_events(session, store, now))
                print(await seed_calendar(session, now))
                print(await seed_macro(session, now))
                await session.commit()
                return 0
            for source_id, name, authority in (
                (BANK, "Example Central Bank (synthetic)", "PRIMARY_CENTRAL_BANK"),
                (DAILY, "Example Daily (synthetic)", "NEWS_PUBLISHER"),
            ):
                if await session.get(NewsSource, source_id) is None:
                    session.add(
                        NewsSource(
                            source_id=source_id, display_name=name, authority_class=authority
                        )
                    )
            await session.flush()

            async def put(source: str, item: IncomingItem, seen: datetime) -> None:
                await observe_item(
                    session,
                    store,
                    source,
                    item,
                    Fetch("https://feeds.example.invalid/feed.xml", seen, 200, b"<synthetic/>"),
                )

            await put(
                BANK,
                IncomingItem(
                    title="Example Central Bank holds its policy rate (synthetic)",
                    source_item_id="ecb-001",
                    url="https://www.example.org/press/2026/policy-decision?utm_source=feed",
                    summary="The Governing Council left the rate unchanged. This text is invented.",
                    language="en",
                    published_at=rfc822(now - timedelta(hours=2, minutes=1)),
                ),
                now - timedelta(hours=2),
            )
            await put(
                DAILY,
                IncomingItem(
                    title="Example Daily: markets steady after the decision (synthetic)",
                    source_item_id="ed-001",
                    url="https://daily.example.org/markets/steady",
                    summary="An invented summary of an invented story.",
                    language="en",
                    published_at=(now - timedelta(hours=1, minutes=40))
                    .astimezone(timezone(timedelta(hours=3)))
                    .isoformat(timespec="seconds"),
                ),
                now - timedelta(hours=1, minutes=30),
            )
            await put(
                DAILY,
                IncomingItem(
                    title="Example Daily: quarterly output rises (synthetic)",
                    source_item_id="ed-002",
                    url="https://daily.example.org/economy/output",
                    published_at=rfc822(now - timedelta(hours=1)),
                ),
                now - timedelta(hours=1),
            )
            # the publisher corrects the headline: a second version, the first one kept
            await put(
                DAILY,
                IncomingItem(
                    title="Example Daily: quarterly output rises 2.1% (synthetic)",
                    source_item_id="ed-002",
                    url="https://daily.example.org/economy/output",
                    published_at=rfc822(now - timedelta(hours=1)),
                    source_updated_at=rfc822(now - timedelta(minutes=25)),
                ),
                now - timedelta(minutes=20),
            )
            await put(
                DAILY,
                IncomingItem(
                    title="Example Daily: a story whose time has no zone (synthetic)",
                    source_item_id="ed-003",
                    url="https://daily.example.org/odd/no-zone",
                    published_at=(now - timedelta(minutes=50)).strftime("%Y-%m-%d %H:%M:%S"),
                ),
                now - timedelta(minutes=45),
            )
            await put(
                DAILY,
                IncomingItem(
                    title="Example Daily: a story with an unsafe link (synthetic)",
                    source_item_id="ed-004",
                    url="javascript:alert(1)",
                    published_at=rfc822(now - timedelta(minutes=30)),
                ),
                now - timedelta(minutes=10),
            )
            # a person records that the publisher withdrew a story: one more version, nothing erased
            retracted = (
                await session.execute(
                    select(NewsItem.news_id).where(
                        NewsItem.source_id == DAILY, NewsItem.source_item_id == "ed-001"
                    )
                )
            ).scalar_one()
            await record_status(
                session,
                retracted,
                "RETRACTED",
                note="Withdrawn by the publisher (synthetic test data).",
                observed_at=now - timedelta(minutes=55),
            )
            print(await seed_chart_events(session, store, now))
            print(await seed_calendar(session, now))
            print(await seed_macro(session, now))
            await session.commit()
            print(
                "synthetic news seeded: 5 items (one with 2 versions, one retracted) "
                "from 2 invented sources"
            )
    finally:
        await engine.dispose()
    return 0


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    raise SystemExit(asyncio.run(main()))
