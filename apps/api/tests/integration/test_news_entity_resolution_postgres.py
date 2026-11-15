"""Tying events to the companies their text names, on real PostgreSQL (M9.19, M9.42 step 22).

The rules under test: a registered name or a symbol with its market named ties an event to a company
or instrument; a bare ticker, an ambiguous name on its own and a name outside its days tie nothing;
a tie read from text exists only from the moment it was written, so a name learned later never
changes what the past showed; people's decisions (a retracted link, their own link) are respected;
the registry refuses the CAT mistake; every change is audited; and the doctor checks all of it.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, text

from tests.integration.conftest import Factory
from tests.integration.test_fundamentals_normalize_postgres import load_world
from tests.integration.test_news_doctor_postgres import doctor, sql
from tests.integration.test_news_filing_events_postgres import bridge
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform import cli as root_cli
from trading_platform.api.dependencies import get_db
from trading_platform.db.models.audit_event import AuditEvent
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.instruments.enums import (
    AliasType,
    InstrumentType,
    LifecycleStatus,
    RelationshipType,
)
from trading_platform.instruments.models import (
    Instrument,
    InstrumentAlias,
    Issuer,
    IssuerInstrumentLink,
    Venue,
)
from trading_platform.news import cli as news_cli
from trading_platform.news.aliases import AliasError, add_alias, list_aliases, retire_alias
from trading_platform.news.doctor import State
from trading_platform.news.entity_linking import resolve_events
from trading_platform.news.entity_resolver import RESOLVER_VERSION, Resolution
from trading_platform.news.event_typing import type_items
from trading_platform.news.ingestion import Fetch, IncomingItem, observe_item
from trading_platform.news.link_corrections import add_link, retract_link
from trading_platform.news.models import EntityAlias, EventEntityLink, MarketEvent
from trading_platform.news.registry import NewsConfig, sync_sources

T0 = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)
LATER = T0 + timedelta(days=3)
DAY0 = T0.date()
MONETARY = "https://www.federalreserve.gov/feeds/press_monetary.xml"
CONFIG = NewsConfig.model_validate(
    {
        "version": 1,
        "user_agent": "agici-research/0.1 (test)",
        "sources": [
            {
                "source_id": "fed_press",
                "display_name": "Federal Reserve press releases",
                "authority_class": "PRIMARY_CENTRAL_BANK",
                "feeds": [{"url": MONETARY}],
            }
        ],
    }
)
ACTION = "Federal Reserve Board announces enforcement action"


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
    client = TestClient(app)
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})
    return client


@dataclass(frozen=True)
class Registry:
    acme_issuer: uuid.UUID
    acme_stock: uuid.UUID
    target_issuer: uuid.UUID
    target_stock: uuid.UUID
    cat_issuer: uuid.UUID
    cat_stock: uuid.UUID


async def registry(factory: Factory) -> Registry:
    """Three companies, each with one share listed on a named market."""

    ids = Registry(*(uuid.uuid4() for _ in range(6)))
    async with factory() as session:
        nasdaq = Venue(
            mic="XNAS",
            acronym="NASDAQ",
            name="NASDAQ Stock Market",
            lifecycle_status="ACTIVE",
            source_id="t",
            source_observed_at=T0,
        )
        nyse = Venue(
            mic="XNYS",
            acronym="NYSE",
            name="New York Stock Exchange",
            lifecycle_status="ACTIVE",
            source_id="t",
            source_observed_at=T0,
        )
        session.add_all([nasdaq, nyse])
        await session.flush()
        for issuer_id, stock_id, name, symbol, venue in (
            (ids.acme_issuer, ids.acme_stock, "Acme Robotics Inc.", "ACME", nasdaq),
            (ids.target_issuer, ids.target_stock, "Target Corporation", "TGT", nyse),
            (ids.cat_issuer, ids.cat_stock, "Caterpillar Inc.", "CAT", nyse),
        ):
            session.add(Issuer(issuer_id=issuer_id, legal_name=name, normalized_name=name.lower()))
            session.add(
                Instrument(
                    instrument_id=stock_id,
                    instrument_type=InstrumentType.EQUITY_COMMON.value,
                    display_symbol=symbol,
                    display_name=name,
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
                    instrument_id=stock_id,
                    relationship_type=RelationshipType.ISSUER.value,
                )
            )
            session.add(
                InstrumentAlias(
                    instrument_id=stock_id,
                    alias_type=AliasType.LISTING_SYMBOL.value,
                    alias_value=symbol,
                    normalized_alias=symbol.lower(),
                    venue_id=venue.venue_id,
                    source_id="t",
                )
            )
        await sync_sources(session, CONFIG)
        await session.commit()
    return ids


async def headline(
    factory: Factory,
    store: RawArtifactStore,
    title: str,
    n: int,
    *,
    at: datetime = T0,
    published: str = "Mon, 19 Oct 2026 11:55:00 GMT",
) -> uuid.UUID:
    """A Fed item, typed into an event by the enforcement-action rule; returns the event id."""

    async with factory() as session:
        await observe_item(
            session,
            store,
            "fed_press",
            IncomingItem(title=title, source_item_id=f"i-{n}", published_at=published),
            Fetch(MONETARY, at, 200, b"<x/>"),
        )
        await type_items(session, CONFIG)
        await session.commit()
        return (
            (
                await session.execute(
                    select(MarketEvent.event_id).order_by(
                        MarketEvent.first_public_observed_at.desc()
                    )
                )
            )
            .scalars()
            .first()
        )  # type: ignore[return-value]


async def register(
    factory: Factory,
    *,
    issuer: uuid.UUID | None = None,
    instrument: uuid.UUID | None = None,
    name: str,
    start: date = date(2020, 1, 1),
    end: date | None = None,
    ambiguous: bool = False,
    now: datetime = T0 - timedelta(days=30),
) -> uuid.UUID:
    async with factory() as session:
        row = await add_alias(
            session,
            issuer_id=issuer,
            instrument_id=instrument,
            alias=name,
            kind="TRADE_NAME",
            valid_from=start,
            valid_to=end,
            ambiguous=ambiguous,
            basis="Its own press releases.",
            now=now,
        )
        await session.commit()
        return row.alias_id


async def run(
    factory: Factory, now: datetime = T0 + timedelta(minutes=1), limit: int | None = None
):  # type: ignore[no-untyped-def]
    async with factory() as session:
        report = await resolve_events(session, now=now, limit=limit)
        await session.commit()
    return report


async def links(factory: Factory, event_id: uuid.UUID | None = None) -> list[EventEntityLink]:
    async with factory() as session:
        statement = select(EventEntityLink).order_by(
            EventEntityLink.created_at, EventEntityLink.link_id
        )
        if event_id is not None:
            statement = statement.where(EventEntityLink.event_id == event_id)
        return list((await session.execute(statement)).scalars())


async def audit(factory: Factory, operation: str) -> list[AuditEvent]:
    async with factory() as session:
        return list(
            (
                await session.execute(
                    select(AuditEvent)
                    .where(AuditEvent.category == "news", AuditEvent.operation == operation)
                    .order_by(AuditEvent.occurred_at)
                )
            ).scalars()
        )


def z(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


# ---- resolving -----------------------------------------------------------------------------


async def test_a_registered_name_ties_the_event_to_its_company_from_the_moment_it_was_written(
    factory: Factory, store: RawArtifactStore
) -> None:
    ids = await registry(factory)
    await register(factory, issuer=ids.acme_issuer, name="Acme Robotics Inc.")
    event_id = await headline(factory, store, f"{ACTION} against Acme Robotics Inc.", 1)
    now = T0 + timedelta(minutes=1)
    report = await run(factory, now)
    assert (report.scanned, report.links_added, report.already_linked) == (1, 1, 0)
    (link,) = await links(factory, event_id)
    assert (link.method, link.entity_type, link.issuer_id, link.matched_value) == (
        "ALIAS_REGISTRY",
        "ISSUER",
        ids.acme_issuer,
        "Acme Robotics Inc.",
    )
    assert link.resolver_version == RESOLVER_VERSION
    assert link.created_at == now  # not the event's own time
    assert link.note is None and link.retracted_at is None


async def test_a_symbol_with_its_market_named_ties_the_instrument_and_a_bare_ticker_ties_nothing(
    factory: Factory, store: RawArtifactStore
) -> None:
    ids = await registry(factory)
    qualified = await headline(factory, store, f"{ACTION} against Acme (NASDAQ: ACME)", 1)
    bare = await headline(
        factory, store, f"{ACTION}; CAT shares fall, $CAT slides", 2, at=T0 + timedelta(minutes=5)
    )
    report = await run(factory)
    (found,) = await links(factory, qualified)
    assert (found.method, found.instrument_id, found.matched_value) == (
        "CONTEXT_QUALIFIED_SYMBOL",
        ids.acme_stock,
        "NASDAQ: ACME",
    )
    assert await links(factory, bare) == []
    assert report.rejections["BARE_SYMBOL"] == 1  # CAT, with or without the $, reported once


async def test_a_market_may_be_named_by_its_acronym_its_mic_or_its_full_name(
    factory: Factory, store: RawArtifactStore
) -> None:
    ids = await registry(factory)
    spellings = ("NASDAQ: ACME", "XNAS: ACME", "NASDAQ Stock Market: ACME")
    events = [
        await headline(factory, store, f"{ACTION} ({spelling})", n, at=T0 + timedelta(minutes=n))
        for n, spelling in enumerate(spellings, start=1)
    ]
    await run(factory)
    for event_id, spelling in zip(events, spellings, strict=True):
        (link,) = await links(factory, event_id)
        assert (link.instrument_id, link.matched_value) == (ids.acme_stock, spelling)


async def test_an_ambiguous_name_alone_ties_nothing_and_with_its_symbol_it_ties(
    factory: Factory, store: RawArtifactStore
) -> None:
    ids = await registry(factory)
    await register(factory, issuer=ids.target_issuer, name="Target", ambiguous=True)
    alone = await headline(factory, store, f"{ACTION} on the price Target", 1)
    backed = await headline(
        factory, store, f"{ACTION} against Target (NYSE: TGT)", 2, at=T0 + timedelta(minutes=5)
    )
    report = await run(factory)
    assert await links(factory, alone) == []
    assert report.rejections["AMBIGUOUS_NAME_ALONE"] == 1
    assert {(link.method, link.entity_type) for link in await links(factory, backed)} == {
        ("ALIAS_REGISTRY", "ISSUER"),
        ("CONTEXT_QUALIFIED_SYMBOL", "INSTRUMENT"),
    }


async def test_a_name_applies_on_the_day_the_event_happened_not_the_day_it_is_read(
    factory: Factory, store: RawArtifactStore
) -> None:
    ids = await registry(factory)
    # the name applied until the day before the first event, and from the day of the second
    await register(
        factory, issuer=ids.acme_issuer, name="Old Acme Holdings", end=DAY0 - timedelta(days=1)
    )
    await register(
        factory, issuer=ids.acme_issuer, name="New Acme Group", start=DAY0 + timedelta(days=1)
    )
    older = await headline(factory, store, f"{ACTION} against Old Acme Holdings", 1)
    newer = await headline(
        factory,
        store,
        f"{ACTION} against New Acme Group",
        2,
        at=T0 + timedelta(days=1),
        published="Tue, 20 Oct 2026 11:55:00 GMT",
    )
    await run(factory, T0 + timedelta(days=5))
    assert await links(factory, older) == []  # the name had ended
    assert [lk.issuer_id for lk in await links(factory, newer)] == [ids.acme_issuer]
    # and the same names on their own days do match
    before = await headline(
        factory,
        store,
        f"{ACTION} against Old Acme Holdings again",
        3,
        at=T0 - timedelta(days=10),
        published="Fri, 09 Oct 2026 11:55:00 GMT",
    )
    await run(factory, T0 + timedelta(days=6))
    assert [lk.issuer_id for lk in await links(factory, before)] == [ids.acme_issuer]


async def test_the_day_of_a_name_is_the_day_the_event_happened_not_the_day_it_was_first_seen(
    factory: Factory, store: RawArtifactStore
) -> None:
    ids = await registry(factory)
    await register(
        factory, issuer=ids.acme_issuer, name="Old Acme Holdings", end=date(2026, 10, 18)
    )
    # published on the 18th at 23:50 and first seen here on the 19th at 00:30: it happened on the
    # 18th, when the name still applied
    event_id = await headline(
        factory,
        store,
        f"{ACTION} against Old Acme Holdings",
        1,
        at=datetime(2026, 10, 19, 0, 30, tzinfo=UTC),
        published="Sun, 18 Oct 2026 23:50:00 GMT",
    )
    await run(factory, T0)
    assert [lk.issuer_id for lk in await links(factory, event_id)] == [ids.acme_issuer]


async def test_a_tie_is_never_dated_before_its_event_even_if_the_clock_is_behind(
    factory: Factory, store: RawArtifactStore
) -> None:
    ids = await registry(factory)
    await register(factory, issuer=ids.acme_issuer, name="Acme Robotics Inc.")
    event_id = await headline(factory, store, f"{ACTION} against Acme Robotics Inc.", 1)
    await run(factory, T0 - timedelta(hours=1))
    (link,) = await links(factory, event_id)
    assert link.created_at == T0


async def test_only_the_first_version_of_the_item_is_read(
    factory: Factory, store: RawArtifactStore
) -> None:
    ids = await registry(factory)
    await register(factory, issuer=ids.acme_issuer, name="Acme Robotics Inc.")
    event_id = await headline(factory, store, f"{ACTION} against someone", 1)
    # the publisher later edits the headline to name the company: the event was not about it when
    # it became available, and a later edit does not change what it was
    async with factory() as session:
        await observe_item(
            session,
            store,
            "fed_press",
            IncomingItem(
                title=f"{ACTION} against Acme Robotics Inc.",
                source_item_id="i-1",
                published_at="Mon, 19 Oct 2026 11:55:00 GMT",
            ),
            Fetch(MONETARY, T0 + timedelta(minutes=30), 200, b"<x/>"),
        )
        await session.commit()
    await run(factory, T0 + timedelta(hours=1))
    assert await links(factory, event_id) == []


async def test_resolving_again_changes_nothing(factory: Factory, store: RawArtifactStore) -> None:
    ids = await registry(factory)
    await register(factory, issuer=ids.acme_issuer, name="Acme Robotics Inc.")
    await headline(factory, store, f"{ACTION} against Acme Robotics Inc.", 1)
    await run(factory)
    again = await run(factory, T0 + timedelta(hours=1))
    assert (again.links_added, again.already_linked) == (0, 1)
    assert len(await links(factory)) == 1


async def test_a_retracted_link_is_never_recreated_and_a_persons_own_link_is_not_doubled(
    factory: Factory, store: RawArtifactStore
) -> None:
    ids = await registry(factory)
    await register(factory, issuer=ids.acme_issuer, name="Acme Robotics Inc.")
    await register(factory, issuer=ids.target_issuer, name="Target Corporation")
    event_id = await headline(
        factory, store, f"{ACTION} against Acme Robotics Inc. and Target Corporation", 1
    )
    async with factory() as session:
        await add_link(
            session,
            event_id,
            issuer_id=ids.target_issuer,
            note="Checked the order: Target is named.",
            now=T0 + timedelta(minutes=1),
        )
        await session.commit()
    await run(factory, T0 + timedelta(minutes=2))
    by_issuer = {lk.issuer_id: lk for lk in await links(factory, event_id)}
    assert by_issuer[ids.target_issuer].method == "MANUAL_REVIEW"  # not doubled
    assert by_issuer[ids.acme_issuer].method == "ALIAS_REGISTRY"
    async with factory() as session:
        await retract_link(
            session,
            by_issuer[ids.acme_issuer].link_id,
            note="Not that Acme: a different company with the same name.",
            now=T0 + timedelta(minutes=3),
        )
        await session.commit()
    report = await run(factory, T0 + timedelta(hours=1))
    assert report.links_added == 0
    assert len(await links(factory, event_id)) == 2  # the retracted row stays, nothing new


async def test_the_filing_bridges_events_are_not_read_for_names(
    factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await load_world(factory, store)
    await bridge(factory, store)
    async with factory() as session:
        before = await session.scalar(select(func.count()).select_from(EventEntityLink))
        legal = await session.scalar(select(Issuer.legal_name).where(Issuer.issuer_id == issuer_id))
        await add_alias(
            session,
            issuer_id=issuer_id,
            alias=str(legal),
            kind="LEGAL_NAME",
            valid_from=date(2000, 1, 1),
            basis="Its registered name.",
            now=T0,
        )
        await session.commit()
    report = await run(factory, T0 + timedelta(days=1000))
    assert report.scanned == 0 and report.links_added == 0
    async with factory() as session:
        assert await session.scalar(select(func.count()).select_from(EventEntityLink)) == before


async def test_the_time_must_carry_a_zone(factory: Factory) -> None:
    async with factory() as session:
        with pytest.raises(ValueError, match="time zone"):
            await resolve_events(session, now=datetime(2026, 10, 19, 12, 0))


async def test_limit_reads_only_the_newest_events(
    factory: Factory, store: RawArtifactStore
) -> None:
    ids = await registry(factory)
    await register(factory, issuer=ids.acme_issuer, name="Acme Robotics Inc.")
    old = await headline(factory, store, f"{ACTION} against Acme Robotics Inc.", 1)
    new = await headline(
        factory, store, f"{ACTION} against Acme Robotics Inc. again", 2, at=T0 + timedelta(hours=2)
    )
    report = await run(factory, T0 + timedelta(days=1), limit=1)
    assert report.scanned == 1
    assert await links(factory, old) == [] and len(await links(factory, new)) == 1


# ---- point in time -------------------------------------------------------------------------


async def test_a_name_learned_later_ties_the_old_event_only_from_when_it_was_learned(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    ids = await registry(factory)
    event_id = await headline(factory, store, f"{ACTION} against Acme Robotics Inc.", 1)
    # the registry learns the name three days after the event, though the name applied long before
    await register(factory, issuer=ids.acme_issuer, name="Acme Robotics Inc.", now=LATER)
    await run(factory, LATER)
    (link,) = await links(factory, event_id)
    assert link.created_at == LATER
    path = f"/api/v1/instruments/{ids.acme_stock}/events"
    with api:
        at_event = api.get(f"{path}?as_of={z(T0 + timedelta(hours=1))}").json()
        just_before = api.get(f"{path}?as_of={z(LATER - timedelta(seconds=1))}").json()
        at_link = api.get(f"{path}?as_of={z(LATER)}").json()
        now = api.get(path).json()
        stream = api.get("/api/v1/replay?limit=100").json()
    assert at_event["events"] == [] and just_before["events"] == []
    assert [e["event_id"] for e in at_link["events"]] == [str(event_id)]
    assert [e["event_id"] for e in now["events"]] == [str(event_id)]
    assert at_link["events"][0]["scope"] == "ISSUER"
    # the replay says so too: the event was known at T0 and the tie came three days later
    kinds = [(e["kind"], e["available_at"]) for e in stream["entries"]]
    assert kinds == [("EVENT_KNOWN", z(T0)), ("LINK_ADDED", z(LATER))]
    known = stream["entries"][0]
    assert known["entities"] == []  # nothing was tied when it became known
    assert stream["entries"][1]["link"]["method"] == "ALIAS_REGISTRY"


async def test_a_tie_made_when_the_event_is_new_is_part_of_what_was_known_a_moment_later(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    ids = await registry(factory)
    await register(factory, issuer=ids.acme_issuer, name="Acme Robotics Inc.")
    event_id = await headline(factory, store, f"{ACTION} against Acme Robotics Inc.", 1)
    stamp = T0 + timedelta(seconds=2)
    await run(factory, stamp)
    path = f"/api/v1/events/{event_id}"
    with api:
        early = api.get(f"{path}?as_of={z(T0 + timedelta(seconds=1))}").json()
        late = api.get(f"{path}?as_of={z(stamp)}").json()
    assert early["event"]["entities"] == []
    assert [(e["name"], e["method"], e["matched_value"]) for e in late["event"]["entities"]] == [
        ("Acme Robotics Inc.", "ALIAS_REGISTRY", "Acme Robotics Inc.")
    ]


# ---- the registry --------------------------------------------------------------------------


async def test_adding_a_name_is_audited_and_every_refusal_writes_nothing(
    factory: Factory,
) -> None:
    ids = await registry(factory)

    async def attempt(**kwargs: object) -> str:
        base: dict[str, object] = {
            "issuer_id": ids.acme_issuer,
            "alias": "Acme Robotics",
            "kind": "TRADE_NAME",
            "valid_from": date(2020, 1, 1),
            "basis": "Its own releases.",
            "now": T0,
        }
        base.update(kwargs)
        async with factory() as session:
            with pytest.raises(AliasError) as caught:
                await add_alias(session, **base)  # type: ignore[arg-type]
            await session.rollback()
        return str(caught.value)

    assert "ticker" in await attempt(alias="CAT")
    assert "ticker" in await attempt(alias="BRK.B")
    assert "basis" in await attempt(basis="  ")
    assert "exactly one" in await attempt(issuer_id=None)
    assert "exactly one" in await attempt(instrument_id=ids.acme_stock)
    assert "no issuer" in await attempt(issuer_id=uuid.uuid4())
    assert "no instrument" in await attempt(issuer_id=None, instrument_id=uuid.uuid4())
    assert "kind" in await attempt(kind="NICKNAME")
    assert "at least" in await attempt(alias="  - ")
    assert "before the first" in await attempt(valid_to=date(2019, 12, 31))
    assert "time zone" in await attempt(now=datetime(2026, 1, 1))
    assert "limit" in await attempt(alias="x" * 201)
    async with factory() as session:
        assert await session.scalar(select(func.count()).select_from(EntityAlias)) == 0
    assert await audit(factory, "alias_added") == []

    alias_id = await register(factory, issuer=ids.acme_issuer, name="Acme Robotics")
    assert "already registered" in await attempt()
    (entry,) = await audit(factory, "alias_added")
    assert entry.actor_type == "cli" and entry.resource_id == str(alias_id)
    assert entry.metadata_["alias"] == "Acme Robotics"
    assert entry.metadata_["basis"] == "Its own press releases."


async def test_a_short_capitals_name_may_be_registered_only_as_ambiguous(
    factory: Factory,
) -> None:
    ids = await registry(factory)
    await register(factory, issuer=ids.cat_issuer, name="CAT", ambiguous=True)
    async with factory() as session:
        (row,) = await list_aliases(session)
    assert (row.alias, row.ambiguous) == ("CAT", True)


async def test_ending_a_name_stops_it_matching_later_events_and_is_audited(
    factory: Factory, store: RawArtifactStore
) -> None:
    ids = await registry(factory)
    alias_id = await register(factory, issuer=ids.acme_issuer, name="Acme Robotics Inc.")
    async with factory() as session:
        row = await retire_alias(
            session,
            alias_id,
            last_day=DAY0 - timedelta(days=1),
            note="The company renamed itself.",
            now=T0,
        )
        await session.commit()
        assert row.valid_to == DAY0 - timedelta(days=1)
    (entry,) = await audit(factory, "alias_retired")
    assert entry.metadata_["note"] == "The company renamed itself."
    event_id = await headline(factory, store, f"{ACTION} against Acme Robotics Inc.", 1)
    await run(factory)
    assert await links(factory, event_id) == []
    async with factory() as session:
        for last_day, note, message in ((DAY0, "again", "already ended"),):
            with pytest.raises(AliasError, match=message):
                await retire_alias(session, alias_id, last_day=last_day, note=note, now=T0)
        fresh = await register(factory, issuer=ids.acme_issuer, name="Acme Robotics Group")
        with pytest.raises(AliasError, match="before"):
            await retire_alias(session, fresh, last_day=date(2019, 1, 1), note="too early", now=T0)
        with pytest.raises(AliasError, match="note|basis"):
            await retire_alias(session, fresh, last_day=DAY0, note=" ", now=T0)
        with pytest.raises(AliasError, match="no alias"):
            await retire_alias(session, uuid.uuid4(), last_day=DAY0, note="x", now=T0)
        await session.rollback()


# ---- the doctor ----------------------------------------------------------------------------


async def explained_world(factory: Factory, store: RawArtifactStore) -> tuple[Registry, uuid.UUID]:
    ids = await registry(factory)
    await register(factory, issuer=ids.acme_issuer, name="Acme Robotics Inc.")
    event_id = await headline(
        factory, store, f"{ACTION} against Acme Robotics Inc. (NASDAQ: ACME)", 1
    )
    await run(factory)
    return ids, event_id


async def test_the_doctor_passes_when_every_text_link_is_explained(
    factory: Factory, store: RawArtifactStore
) -> None:
    await explained_world(factory, store)
    check = (await doctor(factory, store))["entity resolution"]
    assert check.state is State.PASS, check.detail
    assert "1 registered name(s)" in check.detail and "bare ticker" in check.detail


async def test_the_doctor_fails_a_name_link_that_no_name_explains(
    factory: Factory, store: RawArtifactStore
) -> None:
    await explained_world(factory, store)
    async with factory() as session:
        await session.execute(delete(EntityAlias))
        await session.commit()
    check = (await doctor(factory, store))["entity resolution"]
    assert check.state is State.FAIL and "no name registered by then explains" in check.detail


async def test_the_doctor_fails_a_link_made_before_its_name_existed(
    factory: Factory, store: RawArtifactStore
) -> None:
    await explained_world(factory, store)
    await sql(factory, "UPDATE entity_aliases SET created_at = created_at + interval '400 days'")
    check = (await doctor(factory, store))["entity resolution"]
    assert check.state is State.FAIL and "no name registered by then explains" in check.detail


async def test_the_doctor_fails_a_symbol_link_the_instrument_records_do_not_support(
    factory: Factory, store: RawArtifactStore
) -> None:
    await explained_world(factory, store)
    await sql(factory, "UPDATE instrument_aliases SET alias_value = 'ZZZZ'")
    check = (await doctor(factory, store))["entity resolution"]
    assert (
        check.state is State.FAIL and "symbol link(s) the instrument records do not" in check.detail
    )


async def test_the_doctor_fails_a_link_read_from_text_before_its_event_was_known(
    factory: Factory, store: RawArtifactStore
) -> None:
    await explained_world(factory, store)
    await sql(factory, "UPDATE event_entity_links SET created_at = created_at - interval '1 day'")
    check = (await doctor(factory, store))["entity resolution"]
    assert check.state is State.FAIL and "before their event was known" in check.detail


async def test_the_doctor_warns_about_a_name_registered_to_two_entities_at_once(
    factory: Factory, store: RawArtifactStore
) -> None:
    ids = await registry(factory)
    await register(factory, issuer=ids.acme_issuer, name="Shared Name Holdings")
    await register(factory, issuer=ids.target_issuer, name="Shared Name Holdings")
    check = (await doctor(factory, store))["entity resolution"]
    assert check.state is State.WARN and "more than one entity" in check.detail

    async def days(issuer: uuid.UUID, start: str, end: str | None) -> None:
        await sql(
            factory,
            "UPDATE entity_aliases SET valid_from = :s, valid_to = :e WHERE issuer_id = :i",
            s=date.fromisoformat(start),
            e=date.fromisoformat(end) if end else None,
            i=issuer,
        )

    # one after the other, in either order (which row is "first" is not the order they began in),
    # they never apply on the same day; where they share a day they do
    for early, late in ((ids.acme_issuer, ids.target_issuer), (ids.target_issuer, ids.acme_issuer)):
        await days(early, "2020-01-01", "2021-12-31")
        await days(late, "2022-01-01", None)
        assert (await doctor(factory, store))["entity resolution"].state is State.PASS
        await days(early, "2020-01-01", "2022-01-01")  # they share one day
        assert (await doctor(factory, store))["entity resolution"].state is State.WARN


async def test_the_doctor_fails_when_the_resolver_links_a_bare_ticker(
    factory: Factory, store: RawArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.news import doctor as doctor_module
    from trading_platform.news.entity_resolver import Candidate

    def wrong(text, aliases, symbols, on):  # type: ignore[no-untyped-def]
        return Resolution(
            (Candidate("INSTRUMENT", uuid.uuid4(), "CONTEXT_QUALIFIED_SYMBOL", "x"),), ()
        )

    monkeypatch.setattr(doctor_module, "resolve", wrong)
    check = (await doctor(factory, store))["entity resolution"]
    assert check.state is State.FAIL and "a bare ticker was linked" in check.detail
    assert "an ambiguous name linked on its own" in check.detail
    assert "a name matched before its first day" in check.detail
    assert "a symbol with its market named was not linked" not in check.detail


async def test_the_doctor_fails_when_the_resolver_links_nothing(
    factory: Factory, store: RawArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.news import doctor as doctor_module

    monkeypatch.setattr(doctor_module, "resolve", lambda *_args: Resolution((), ()))
    check = (await doctor(factory, store))["entity resolution"]
    assert check.state is State.FAIL
    assert "a symbol with its market named was not linked" in check.detail
    assert "a registered name was not linked" in check.detail
    assert "a bare ticker was linked" not in check.detail


# ---- the commands --------------------------------------------------------------------------


async def test_the_commands_register_list_resolve_and_end_a_name(
    factory: Factory,
    store: RawArtifactStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ids = await registry(factory)
    yesterday = datetime.now(UTC) - timedelta(days=1)
    event_id = await headline(
        factory,
        store,
        f"{ACTION} against Acme Robotics Inc.",
        1,
        at=yesterday,
        published=yesterday.strftime("%a, %d %b %Y %H:%M:%S GMT"),
    )
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(
        news_cli,
        "_with_factory",
        lambda work: asyncio.run_coroutine_threadsafe(work(factory, tmp_path), loop).result(),
    )

    async def cli(*argv: str) -> tuple[int, str]:
        args = root_cli.build_parser().parse_args(["news", *argv])
        code = await asyncio.to_thread(args.func, args)
        return code, capsys.readouterr().out

    def add(issuer: str, alias: str, first: str) -> list[str]:
        return [
            "aliases",
            "add",
            "--issuer",
            issuer,
            "--alias",
            alias,
            "--from",
            first,
            "--basis",
            "b",
        ]

    code, out = await cli(
        "--json",
        *add(str(ids.acme_issuer), "Acme Robotics Inc.", "2020-01-01"),
    )
    assert code == 0
    alias_id = json.loads(out)["alias_id"]
    code, out = await cli("aliases", "list", "--issuer", str(ids.acme_issuer))
    assert (
        code == 0 and alias_id in out and "Acme Robotics Inc." in out and "2020-01-01..now" in out
    )

    code, out = await cli("--json", "resolve")
    report = json.loads(out)
    assert code == 0 and (report["scanned"], report["links_added"]) == (1, 1)
    assert report["added"][0]["method"] == "ALIAS_REGISTRY"
    assert report["added"][0]["event_id"] == str(event_id)
    code, out = await cli("link", "list", "--event", str(event_id))
    assert "ALIAS_REGISTRY" in out
    code, out = await cli("resolve")
    assert code == 0 and "0 link(s) added, 1 already there" in out

    last = (yesterday.date() - timedelta(days=1)).isoformat()
    code, out = await cli("aliases", "retire", alias_id, "--last-day", last, "--note", "Renamed.")
    assert code == 0 and "ended" in out
    code, out = await cli("aliases", "list", "--on", yesterday.date().isoformat())
    assert code == 0 and "no names are registered" in out
    code, out = await cli("aliases", "retire", alias_id, "--last-day", last, "--note", "twice")
    assert code == 2 and "already ended" in out

    # refusals
    assert (await cli(*add("nope", "x y", "2020-01-01")))[0] == 2
    assert (await cli(*add(str(ids.acme_issuer), "x y", "soon")))[0] == 2
    code, out = await cli(*add(str(ids.cat_issuer), "CAT", "2020-01-01"))
    assert code == 2 and "ticker" in out
    assert (await cli("resolve", "--limit", "0"))[0] == 2
    for argv in (
        ["aliases", "add", "--alias", "x y", "--from", "2020-01-01", "--basis", "b"],
        [
            "aliases",
            "add",
            "--issuer",
            str(ids.acme_issuer),
            "--alias",
            "x y",
            "--from",
            "2020-01-01",
        ],
        ["aliases", "retire", alias_id, "--last-day", last],
    ):
        with pytest.raises(SystemExit):
            root_cli.build_parser().parse_args(["news", *argv])
    assert len(await audit(factory, "alias_added")) == 1
    assert len(await audit(factory, "alias_retired")) == 1
    async with factory() as session:
        assert (
            await session.execute(text("SELECT count(*) FROM entity_aliases"))
        ).scalar_one() == 1
