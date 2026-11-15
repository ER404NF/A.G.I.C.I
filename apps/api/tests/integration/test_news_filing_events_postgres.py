"""SEC filings as news items, events and entity links on real PostgreSQL (M9.5, M9.19).

The world is the three-filing story from the M8 tests (Apple's CIK, two 10-Qs and a 10-K, each seen
thirty seconds after the regulator stamped it). The rules under test: a filing becomes exactly one
item and one event; the issuer is tied by the CIK the filing carries and the instrument only when
the issuer had exactly one on the day; availability is when this system first knew, not when the
bridge ran; running again changes nothing; a correction is a new version, never a new item; and the
database refuses a type or a method nobody listed.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from tests.integration.conftest import Factory
from tests.integration.test_fundamentals_normalize_postgres import (
    ACC_K,
    ACC_Q1,
    ACC_Q2,
    ACCEPTED,
    SEEN_AFTER,
    load_world,
)
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform import cli as root_cli
from trading_platform.api.dependencies import get_db
from trading_platform.api.routes.news import get_news_config
from trading_platform.fundamentals.events import sync_filing_events
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.fundamentals.models import CompanyEventRow, RegulatoryFiling
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus, RelationshipType
from trading_platform.instruments.models import Instrument, Issuer, IssuerInstrumentLink, Venue
from trading_platform.news import cli as news_cli
from trading_platform.news.derived import DERIVED_SOURCES
from trading_platform.news.filing_events import (
    RESOLVER_VERSION,
    bridge_filing_events,
    event_id_for,
)
from trading_platform.news.models import (
    EventEntityLink,
    MarketEvent,
    MarketEventNews,
    NewsItem,
    NewsRevision,
    NewsSource,
)
from trading_platform.news.registry import NewsConfig, sync_sources

BRIDGED_AT = datetime(2027, 6, 1, tzinfo=UTC)  # long after the filings: the bridge's own clock


def knowable(accession: str) -> datetime:
    return ACCEPTED[accession] + SEEN_AFTER


@pytest.fixture
def store(tmp_path: Path) -> RawArtifactStore:
    return RawArtifactStore(tmp_path / "raw")


@pytest.fixture
def api(settings_factory, factory: Factory):  # type: ignore[no-untyped-def]
    app, _, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )

    async def real_session() -> AsyncIterator:  # type: ignore[type-arg]
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = real_session
    app.dependency_overrides[get_news_config] = lambda: NewsConfig.model_validate(
        {"version": 1, "user_agent": "agici-research/0.1 (test)", "sources": []}
    )
    client = TestClient(app)
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})
    return client


async def bridge(factory: Factory, store: RawArtifactStore, *, now: datetime = BRIDGED_AT):  # type: ignore[no-untyped-def]
    async with factory() as session:
        result = await bridge_filing_events(session, store, now=now)
        await session.commit()
    return result


async def add_instruments(
    factory: Factory,
    issuer_id: uuid.UUID,
    *links: tuple[date | None, date | None],
) -> list[uuid.UUID]:
    """One instrument per ``(valid_from, valid_to)`` given, each issued by the issuer."""

    ids: list[uuid.UUID] = []
    async with factory() as session:
        venue = (
            await session.execute(select(Venue).where(Venue.mic == "XNAS"))
        ).scalar_one_or_none()
        if venue is None:
            venue = Venue(
                mic="XNAS",
                name="NASDAQ",
                country_code="US",
                lifecycle_status="ACTIVE",
                source_id="t",
                source_observed_at=BRIDGED_AT,
            )
            session.add(venue)
            await session.flush()
        for i, (valid_from, valid_to) in enumerate(links):
            instrument_id = uuid.uuid4()
            ids.append(instrument_id)
            session.add(
                Instrument(
                    instrument_id=instrument_id,
                    instrument_type=InstrumentType.EQUITY_COMMON.value,
                    display_symbol=f"AAPL{i}",
                    display_name="Apple",
                    primary_venue_id=venue.venue_id,
                    lifecycle_status=LifecycleStatus.ACTIVE.value,
                    classification_source="t",
                    classification_confidence=Decimal("1"),
                )
            )
            await session.flush()
            session.add(
                IssuerInstrumentLink(
                    issuer_id=issuer_id,
                    instrument_id=instrument_id,
                    relationship_type=RelationshipType.ISSUER.value,
                    valid_from=valid_from,
                    valid_to=valid_to,
                )
            )
        await session.commit()
    return ids


async def count(factory: Factory, model) -> int:  # type: ignore[no-untyped-def]
    async with factory() as session:
        return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def last_seen(factory: Factory) -> dict[str, datetime]:
    async with factory() as session:
        rows = (await session.execute(select(NewsItem))).scalars().all()
    return {r.source_item_id: r.last_observed_at for r in rows if r.source_item_id}


async def test_each_filing_becomes_one_item_one_event_and_an_issuer_link_by_cik(
    factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await load_world(factory, store)
    result = await bridge(factory, store)
    assert (result.items_new, result.events_created, result.links_created) == (3, 3, 3)

    async with factory() as session:
        source = await session.get(NewsSource, "sec_filings")
        assert source is not None
        assert (source.authority_class, source.copyright_policy) == (
            "PRIMARY_REGULATOR",
            "METADATA_ONLY",
        )
        items = {
            i.source_item_id: i for i in (await session.execute(select(NewsItem))).scalars().all()
        }
        q1 = items[ACC_Q1]
        assert q1.title == "Apple Inc. filed 10-Q" and q1.source_id == "sec_filings"
        assert (
            q1.published_at == ACCEPTED[ACC_Q1] and q1.published_at_confidence == "EXPLICIT_OFFSET"
        )
        assert q1.canonical_url is not None and q1.canonical_url.startswith("https://www.sec.gov/")
        # available when this system first knew of the filing, not when the bridge ran
        assert q1.first_observed_at == knowable(ACC_Q1) and q1.first_observed_at < BRIDGED_AT
        assert items[ACC_K].title == "Apple Inc. filed 10-K"

        event = await session.get(MarketEvent, event_id_for(ACC_K))
        assert event is not None
        assert (event.event_type, event.confidence) == ("REGULATORY_FILING", "STRUCTURED_PRIMARY")
        assert event.event_time == ACCEPTED[ACC_K]
        assert event.first_public_observed_at == knowable(ACC_K)
        assert event.primary_source_news_id == items[ACC_K].news_id
        joined = (
            await session.execute(
                select(MarketEventNews).where(MarketEventNews.event_id == event.event_id)
            )
        ).scalar_one()
        assert joined.news_id == items[ACC_K].news_id

        link = (
            await session.execute(
                select(EventEntityLink).where(EventEntityLink.event_id == event.event_id)
            )
        ).scalar_one()
        assert (link.entity_type, link.issuer_id, link.instrument_id) == ("ISSUER", issuer_id, None)
        assert link.method == "EXPLICIT_SOURCE_ID" and link.matched_value == "CIK 0000320193"
        assert link.resolver_version == RESOLVER_VERSION


async def test_running_again_changes_nothing(factory: Factory, store: RawArtifactStore) -> None:
    await load_world(factory, store)
    await bridge(factory, store)
    before = {
        m: await count(factory, m) for m in (NewsItem, NewsRevision, MarketEvent, EventEntityLink)
    }
    seen_before = await last_seen(factory)
    again = await bridge(factory, store, now=BRIDGED_AT + timedelta(days=1))
    assert (again.items_new, again.items_revised, again.events_created, again.links_created) == (
        0,
        0,
        0,
        0,
    )
    assert again.items_unchanged == 3
    assert {m: await count(factory, m) for m in before} == before
    # the bridge is not an observation of the SEC: a no-op run does not claim a fresh sighting
    assert await last_seen(factory) == seen_before


async def test_the_instrument_is_linked_only_when_there_was_exactly_one_that_day(
    factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await load_world(factory, store)
    # the issuer had one instrument from 2026-06-01 on: after Q1 (May 5) and before Q2 (Aug 5)
    (only,) = await add_instruments(factory, issuer_id, (date(2026, 6, 1), None))
    await bridge(factory, store)
    async with factory() as session:
        rows = (
            (
                await session.execute(
                    select(EventEntityLink).where(EventEntityLink.entity_type == "INSTRUMENT")
                )
            )
            .scalars()
            .all()
        )
    linked = {r.event_id for r in rows}
    assert linked == {event_id_for(ACC_Q2), event_id_for(ACC_K)}  # effective dating: not Q1
    assert {r.instrument_id for r in rows} == {only}
    assert {r.method for r in rows} == {"CANONICAL_REGISTRY"}

    # a second live instrument makes the choice dishonest: new events link the issuer only
    async with factory() as session:
        session.add(
            CompanyEventRow(
                event_id=uuid.uuid4(),
                issuer_id=issuer_id,
                source="SEC",
                source_event_id="0000320193-27-000099",
                event_type="REGULATORY_FILING",
                occurred_at=datetime(2027, 3, 1, 15, 0, tzinfo=UTC),
                observed_at=datetime(2027, 3, 1, 15, 1, tzinfo=UTC),
                title="8-K filed",
                source_url="https://www.sec.gov/Archives/edgar/data/320193/x/",
                payload={"form": "8-K"},
            )
        )
        await session.commit()
    await add_instruments(factory, issuer_id, (None, None))
    await bridge(factory, store)
    async with factory() as session:
        extra = event_id_for("0000320193-27-000099")
        links = (
            (
                await session.execute(
                    select(EventEntityLink).where(EventEntityLink.event_id == extra)
                )
            )
            .scalars()
            .all()
        )
    assert [(link.entity_type, link.instrument_id) for link in links] == [("ISSUER", None)]


async def test_a_correction_is_a_new_version_of_the_same_item_and_never_moves_first_sight(
    factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await load_world(factory, store)
    await bridge(factory, store)
    async with factory() as session:  # the regulator corrects the 10-K's items and acceptance time
        filing = (
            await session.execute(
                select(RegulatoryFiling).where(RegulatoryFiling.source_filing_id == ACC_K)
            )
        ).scalar_one()
        filing.items = "5.02"
        filing.accepted_at = ACCEPTED[ACC_K] + timedelta(minutes=1)
        await sync_filing_events(session, issuer_id)
        await session.commit()
    corrected_at = BRIDGED_AT + timedelta(days=2)
    result = await bridge(factory, store, now=corrected_at)
    assert (result.items_new, result.items_revised, result.events_created) == (0, 1, 0)
    async with factory() as session:
        item = (
            await session.execute(select(NewsItem).where(NewsItem.source_item_id == ACC_K))
        ).scalar_one()
        versions = (
            (
                await session.execute(
                    select(NewsRevision)
                    .where(NewsRevision.news_id == item.news_id)
                    .order_by(NewsRevision.revision_number)
                )
            )
            .scalars()
            .all()
        )
        event = await session.get(MarketEvent, event_id_for(ACC_K))
    assert item.summary == "Items: 5.02" and item.status == "UPDATED"
    assert item.first_observed_at == knowable(ACC_K)  # the first sight does not move
    assert [(v.revision_number, v.observed_at) for v in versions] == [
        (1, knowable(ACC_K)),
        (2, corrected_at),
    ]
    assert event is not None
    assert event.first_public_observed_at == knowable(ACC_K)
    assert event.event_time == ACCEPTED[ACC_K] + timedelta(minutes=1)  # the corrected time
    assert await count(factory, MarketEvent) == 3 and await count(factory, NewsItem) == 3


async def test_an_issuer_without_a_cik_is_not_tied_by_guesswork(
    factory: Factory, store: RawArtifactStore
) -> None:
    async with factory() as session:
        stranger = Issuer(
            issuer_id=uuid.uuid4(),
            legal_name="No Identifier Corp",
            normalized_name="no identifier corp",
            lifecycle_status="ACTIVE",
        )
        session.add(stranger)
        await session.flush()
        session.add(
            CompanyEventRow(
                event_id=uuid.uuid4(),
                issuer_id=stranger.issuer_id,
                source="SEC",
                source_event_id="0000000000-26-000001",
                event_type="REGULATORY_FILING",
                occurred_at=datetime(2026, 5, 5, 20, 0, tzinfo=UTC),
                observed_at=datetime(2026, 5, 5, 20, 1, tzinfo=UTC),
                title="8-K filed",
                source_url="https://www.sec.gov/Archives/edgar/data/1/x/",
            )
        )
        await session.commit()
    result = await bridge(factory, store)
    assert (result.items_new, result.events_created, result.links_created) == (0, 0, 0)
    assert await count(factory, NewsItem) == 0 and await count(factory, EventEntityLink) == 0


async def test_a_point_in_time_read_cannot_see_a_filing_before_it_was_known(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await load_world(factory, store)
    await bridge(factory, store)  # the bridge ran long after: that must not make anything late

    def at(moment: datetime) -> str:
        return moment.isoformat().replace("+00:00", "Z")

    with api:
        before_q1 = api.get(f"/api/v1/news?as_of={at(knowable(ACC_Q1) - timedelta(seconds=1))}")
        after_q1 = api.get(f"/api/v1/news?as_of={at(knowable(ACC_Q1))}")
        before_k = api.get(f"/api/v1/news?as_of={at(knowable(ACC_K) - timedelta(seconds=1))}")
        everything = api.get("/api/v1/news")
    assert before_q1.json()["items"] == []
    assert [i["title"] for i in after_q1.json()["items"]] == ["Apple Inc. filed 10-Q"]
    assert len(before_k.json()["items"]) == 2 and len(everything.json()["items"]) == 3
    top = everything.json()["items"][0]
    assert top["is_official"] is True and top["source_name"] == "SEC filings"


async def test_syncing_the_registry_never_switches_the_built_in_source_off(
    factory: Factory, store: RawArtifactStore
) -> None:
    await load_world(factory, store)
    await bridge(factory, store)
    empty = NewsConfig.model_validate(
        {"version": 1, "user_agent": "agici-research/0.1 (test)", "sources": []}
    )
    async with factory() as session:
        result = await sync_sources(session, empty)
        await session.commit()
        source = await session.get(NewsSource, "sec_filings")
    assert result.disabled == () and source is not None and source.enabled
    # and a config file cannot claim the built-in id
    with pytest.raises(ValueError, match="built in"):
        NewsConfig.model_validate(
            {
                "version": 1,
                "user_agent": "agici-research/0.1 (test)",
                "sources": [
                    {
                        "source_id": "sec_filings",
                        "display_name": "x",
                        "authority_class": "OTHER",
                        "feeds": [{"url": "https://x.example/feed.xml"}],
                    }
                ],
            }
        )
    assert "sec_filings" in DERIVED_SOURCES


async def test_the_database_refuses_a_type_a_confidence_a_method_and_a_two_headed_link(
    factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await load_world(factory, store)
    await bridge(factory, store)
    event_id = event_id_for(ACC_Q1)

    async def refused(row) -> None:  # type: ignore[no-untyped-def]
        async with factory() as session:
            session.add(row)
            with pytest.raises(IntegrityError):
                await session.flush()
            await session.rollback()

    base = {"event_time": None, "first_public_observed_at": BRIDGED_AT}
    await refused(
        MarketEvent(event_id=uuid.uuid4(), event_type="WORLD_ENDS", confidence="REPORTED", **base)
    )
    await refused(
        MarketEvent(event_id=uuid.uuid4(), event_type="OTHER", confidence="CERTAIN", **base)
    )
    link = {"event_id": event_id, "resolver_version": "t"}
    await refused(
        EventEntityLink(
            link_id=uuid.uuid4(),
            entity_type="ISSUER",
            issuer_id=issuer_id,
            method="HUNCH",
            **link,
        )
    )
    await refused(  # an issuer link that names no issuer
        EventEntityLink(link_id=uuid.uuid4(), entity_type="ISSUER", method="MANUAL_REVIEW", **link)
    )
    await refused(  # the same company twice on one event
        EventEntityLink(
            link_id=uuid.uuid4(),
            entity_type="ISSUER",
            issuer_id=issuer_id,
            method="MANUAL_REVIEW",
            **link,
        )
    )


async def test_the_command_bridges_one_issuer_or_all_and_refuses_a_bad_id(
    factory: Factory,
    store: RawArtifactStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    issuer_id = await load_world(factory, store)
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(
        news_cli,
        "_with_factory",
        lambda work: asyncio.run_coroutine_threadsafe(work(factory, tmp_path), loop).result(),
    )

    async def run(*argv: str) -> tuple[int, str]:
        args = root_cli.build_parser().parse_args(["news", *argv])
        code = await asyncio.to_thread(args.func, args)
        return code, capsys.readouterr().out

    code, out = await run("filings", "--issuer-id", str(uuid.uuid4()))
    assert code == 0 and "0 new item(s)" in out  # an issuer with no filings: nothing to do
    code, out = await run("--json", "filings", "--issuer-id", str(issuer_id))
    report = json.loads(out)
    assert code == 0
    assert (report["items_new"], report["events_created"], report["links_created"]) == (3, 3, 3)
    code, out = await run("filings")
    assert code == 0 and "0 new item(s), 0 revised, 3 unchanged" in out
    code, out = await run("filings", "--issuer-id", "nope")
    assert code == 2 and "not an issuer id" in out
