"""Recording news sightings on real PostgreSQL (M9.0, M9.9, M9.11, M9.15, M9.18).

The rules under test: evidence is never overwritten (a change adds a revision), first observation is
written once, an item is only ever the same item as one of its OWN source, nothing is guessed about
time or URLs, and the bytes of a publisher's article are kept only where rights permit.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from tests.integration.conftest import Factory
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news.ingestion import (
    OUT_OF_ORDER,
    Fetch,
    IncomingItem,
    InvalidItemError,
    Outcome,
    UnknownSourceError,
    observe_item,
)
from trading_platform.news.models import NewsItem, NewsRevision, NewsSource, RawNewsObservation

T0 = datetime(2026, 9, 18, 12, 0, tzinfo=UTC)


@pytest.fixture
def store(tmp_path: Path) -> RawArtifactStore:
    return RawArtifactStore(tmp_path / "raw")


async def add_source(
    factory: Factory,
    source_id: str = "fed",
    *,
    authority: str = "PRIMARY_CENTRAL_BANK",
    policy: str = "METADATA_ONLY",
    zone: str | None = None,
    enabled: bool = True,
) -> None:
    async with factory() as session:
        session.add(
            NewsSource(
                source_id=source_id,
                display_name=source_id.upper(),
                authority_class=authority,
                copyright_policy=policy,
                declared_timezone=zone,
                enabled=enabled,
            )
        )
        await session.commit()


def fetch(
    at: datetime = T0, payload: bytes = b"<item>v1</item>", url: str = "https://x.example/feed"
) -> Fetch:
    return Fetch(
        fetched_url=url, fetched_at=at, http_status=200, payload=payload, content_type="text/xml"
    )


async def observe(factory, store, source_id, item, got):  # type: ignore[no-untyped-def]
    async with factory() as session:
        result = await observe_item(session, store, source_id, item, got)
        await session.commit()
    return result


async def counts(factory: Factory) -> dict[str, int]:
    async with factory() as session:
        return {
            name: (await session.execute(select(func.count()).select_from(model))).scalar_one()
            for name, model in (
                ("items", NewsItem),
                ("revisions", NewsRevision),
                ("observations", RawNewsObservation),
            )
        }


ITEM = IncomingItem(
    title="Fed holds rates steady",
    source_item_id="A-1",
    url="https://www.fed.example/press/a1?utm_source=tw&id=7#top",
    summary="Officials left the range unchanged.",
    language="en",
    published_at="Fri, 18 Sep 2026 11:55:00 GMT",
)


async def test_a_new_item_is_stored_with_its_first_revision_and_its_sighting(
    factory: Factory, store: RawArtifactStore
) -> None:
    await add_source(factory)
    result = await observe(factory, store, "fed", ITEM, fetch())
    assert result.outcome is Outcome.NEW and result.revision_number == 1
    async with factory() as session:
        item = (await session.execute(select(NewsItem))).scalar_one()
        revision = (await session.execute(select(NewsRevision))).scalar_one()
        observation = (await session.execute(select(RawNewsObservation))).scalar_one()
    assert (
        item.canonical_url == "https://www.fed.example/press/a1?id=7"
    )  # tracking dropped, id kept
    assert item.published_at == datetime(2026, 9, 18, 11, 55, tzinfo=UTC)
    assert item.published_at_original == "Fri, 18 Sep 2026 11:55:00 GMT"
    assert item.published_at_confidence == "EXPLICIT_OFFSET"
    assert item.first_observed_at == item.last_observed_at == T0
    assert item.authority_class == "PRIMARY_CENTRAL_BANK" and item.status == "ACTIVE"
    assert "TRACKING_PARAMS_REMOVED" in item.flags
    assert (revision.revision_number, revision.title, revision.observed_at) == (1, ITEM.title, T0)
    assert revision.observation_id == observation.observation_id
    assert observation.payload_sha256 and observation.byte_length == len(b"<item>v1</item>")


async def test_the_bytes_are_kept_only_where_the_sources_rights_allow_it(
    factory: Factory, store: RawArtifactStore, tmp_path: Path
) -> None:
    await add_source(factory, "fed", policy="STORE_PAYLOAD")
    await add_source(factory, "paper", authority="NEWS_PUBLISHER")  # METADATA_ONLY by default
    await observe(factory, store, "fed", ITEM, fetch())
    await observe(
        factory, store, "paper", IncomingItem(title="Fed holds", source_item_id="P-1"), fetch()
    )
    async with factory() as session:
        rows = {
            o.source_id: o for o in (await session.execute(select(RawNewsObservation))).scalars()
        }
    assert rows["paper"].payload_ref is None and rows["paper"].payload_sha256  # hash, no text
    assert rows["fed"].payload_ref is not None
    stored = (tmp_path / "raw" / rows["fed"].payload_ref).read_bytes()
    assert stored == b"<item>v1</item>"


async def test_an_unchanged_refetch_only_moves_last_observed_forward(
    factory: Factory, store: RawArtifactStore
) -> None:
    await add_source(factory)
    first = await observe(factory, store, "fed", ITEM, fetch())
    later = await observe(factory, store, "fed", ITEM, fetch(T0 + timedelta(minutes=5)))
    assert later.outcome is Outcome.UNCHANGED and later.news_id == first.news_id
    assert await counts(factory) == {"items": 1, "revisions": 1, "observations": 2}
    async with factory() as session:
        item = (await session.execute(select(NewsItem))).scalar_one()
    assert item.first_observed_at == T0  # written once
    assert item.last_observed_at == T0 + timedelta(minutes=5)


async def test_the_same_sighting_twice_is_recorded_once(
    factory: Factory, store: RawArtifactStore
) -> None:
    await add_source(factory)
    await observe(factory, store, "fed", ITEM, fetch())
    await observe(factory, store, "fed", ITEM, fetch())  # a retry of the very same sighting
    assert (await counts(factory))["observations"] == 1


async def test_a_changed_title_adds_a_revision_and_the_original_claim_stays(
    factory: Factory, store: RawArtifactStore
) -> None:
    await add_source(factory)
    first = await observe(factory, store, "fed", ITEM, fetch())
    corrected = IncomingItem(
        title="Fed holds rates steady, 9-2",
        source_item_id="A-1",
        url=ITEM.url,
        summary=ITEM.summary,
        published_at=ITEM.published_at,
        source_updated_at="Fri, 18 Sep 2026 12:20:00 GMT",
    )
    result = await observe(
        factory, store, "fed", corrected, fetch(T0 + timedelta(minutes=30), b"<item>v2</item>")
    )
    assert result.outcome is Outcome.REVISED and result.revision_number == 2
    assert result.news_id == first.news_id
    async with factory() as session:
        item = (await session.execute(select(NewsItem))).scalar_one()
        revisions = (
            (await session.execute(select(NewsRevision).order_by(NewsRevision.revision_number)))
            .scalars()
            .all()
        )
    assert [(r.revision_number, r.title) for r in revisions] == [
        (1, "Fed holds rates steady"),  # the original claim is still on record
        (2, "Fed holds rates steady, 9-2"),
    ]
    assert revisions[0].observed_at == T0 and revisions[1].observed_at == T0 + timedelta(minutes=30)
    assert item.title == "Fed holds rates steady, 9-2" and item.status == "UPDATED"
    assert item.current_revision == 2 and item.first_observed_at == T0  # never moved
    assert item.source_updated_at == datetime(2026, 9, 18, 12, 20, tzinfo=UTC)


async def test_whitespace_and_case_of_unchanged_words_are_not_a_revision(
    factory: Factory, store: RawArtifactStore
) -> None:
    await add_source(factory)
    await observe(factory, store, "fed", ITEM, fetch())
    spaced = IncomingItem(
        title="  Fed holds rates steady  ",
        source_item_id="A-1",
        summary=" Officials left the  range unchanged. ",
    )
    result = await observe(factory, store, "fed", spaced, fetch(T0 + timedelta(minutes=1)))
    assert result.outcome is Outcome.UNCHANGED
    assert (await counts(factory))["revisions"] == 1


async def test_an_item_is_never_merged_with_another_sources_item(
    factory: Factory, store: RawArtifactStore
) -> None:
    await add_source(factory, "reuters", authority="NEWS_PUBLISHER")
    await add_source(factory, "ap", authority="NEWS_PUBLISHER")
    item = IncomingItem(title="Fed holds rates", source_item_id="A-1", url="https://x.example/a")
    a = await observe(factory, store, "reuters", item, fetch())
    b = await observe(factory, store, "ap", item, fetch())
    assert a.news_id != b.news_id  # syndication is evidence about an EVENT, not item identity
    assert (await counts(factory))["items"] == 2


async def test_an_item_without_an_id_is_matched_by_its_canonical_url(
    factory: Factory, store: RawArtifactStore
) -> None:
    await add_source(factory, "rss", authority="NEWS_PUBLISHER")
    first = await observe(
        factory,
        store,
        "rss",
        IncomingItem(title="Story", url="https://x.example/a?utm_medium=x"),
        fetch(),
    )
    again = await observe(
        factory,
        store,
        "rss",
        IncomingItem(title="Story", url="https://X.example/a?fbclid=1"),
        fetch(T0 + timedelta(minutes=1)),
    )
    assert again.news_id == first.news_id and again.outcome is Outcome.UNCHANGED


async def test_different_ids_at_one_url_stay_different_items(
    factory: Factory, store: RawArtifactStore
) -> None:
    await add_source(factory, "wire", authority="NEWS_PUBLISHER")
    a = await observe(
        factory,
        store,
        "wire",
        IncomingItem(title="Update 1", source_item_id="p1", url="https://x.example/live"),
        fetch(),
    )
    b = await observe(
        factory,
        store,
        "wire",
        IncomingItem(title="Update 2", source_item_id="p2", url="https://x.example/live"),
        fetch(T0 + timedelta(minutes=1)),
    )
    assert a.news_id != b.news_id


async def test_a_hostile_link_is_never_stored_but_the_item_still_is(
    factory: Factory, store: RawArtifactStore
) -> None:
    await add_source(factory)
    result = await observe(
        factory,
        store,
        "fed",
        IncomingItem(title="Story", source_item_id="A-9", url="javascript:alert(1)"),
        fetch(),
    )
    assert "URL_REFUSED" in result.flags
    async with factory() as session:
        item = (await session.execute(select(NewsItem))).scalar_one()
    assert item.canonical_url is None and "javascript" not in str(item.flags)


async def test_time_is_never_guessed(factory: Factory, store: RawArtifactStore) -> None:
    await add_source(factory, "fed")  # declares no zone
    await add_source(factory, "kap", authority="PRIMARY_REGULATOR", zone="Europe/Istanbul")
    bare = "2026-09-18 15:30:00"
    a = await observe(
        factory,
        store,
        "fed",
        IncomingItem(title="A", source_item_id="1", published_at=bare),
        fetch(),
    )
    b = await observe(
        factory,
        store,
        "kap",
        IncomingItem(title="B", source_item_id="1", published_at=bare),
        fetch(),
    )
    async with factory() as session:
        items = {i.news_id: i for i in (await session.execute(select(NewsItem))).scalars()}
    unknown, declared = items[a.news_id], items[b.news_id]
    assert unknown.published_at is None  # no zone anywhere: no UTC value is produced
    assert unknown.published_at_confidence == "UNKNOWN_ZONE"
    assert unknown.published_at_original == bare  # the text survives untouched
    assert declared.published_at == datetime(2026, 9, 18, 12, 30, tzinfo=UTC)
    assert declared.published_at_confidence == "DECLARED_ZONE"
    # and availability never depended on either: we first saw both at the fetch time
    assert unknown.first_observed_at == declared.first_observed_at == T0


async def test_a_late_arriving_older_sighting_cannot_move_the_item(
    factory: Factory, store: RawArtifactStore
) -> None:
    await add_source(factory)
    await observe(factory, store, "fed", ITEM, fetch(T0))
    older = IncomingItem(title="Fed holds rates (earlier wording)", source_item_id="A-1")
    result = await observe(factory, store, "fed", older, fetch(T0 - timedelta(hours=1)))
    assert result.outcome is Outcome.UNCHANGED and result.flags == (OUT_OF_ORDER,)
    async with factory() as session:
        item = (await session.execute(select(NewsItem))).scalar_one()
    assert item.title == ITEM.title and item.first_observed_at == T0 and item.current_revision == 1
    assert OUT_OF_ORDER in item.flags
    counted = await counts(factory)
    assert counted["observations"] == 2 and counted["revisions"] == 1  # seen, but changes nothing


async def test_an_unregistered_or_disabled_source_and_an_empty_title_are_refused(
    factory: Factory, store: RawArtifactStore
) -> None:
    await add_source(factory, "off", enabled=False)
    await add_source(factory, "fed")
    with pytest.raises(UnknownSourceError):
        await observe(factory, store, "nobody", ITEM, fetch())
    with pytest.raises(UnknownSourceError):
        await observe(factory, store, "off", ITEM, fetch())
    with pytest.raises(InvalidItemError):
        await observe(factory, store, "fed", IncomingItem(title="   "), fetch())
    with pytest.raises(ValueError, match="timezone-aware"):
        await observe(factory, store, "fed", ITEM, fetch(datetime(2026, 9, 18, 12, 0)))
    assert await counts(factory) == {"items": 0, "revisions": 0, "observations": 0}


async def test_the_database_itself_refuses_a_duplicate_item(factory: Factory) -> None:
    await add_source(factory)
    async with factory() as session:
        for news_id in (
            "00000000-0000-0000-0000-00000000000a",
            "00000000-0000-0000-0000-00000000000b",
        ):
            session.add(
                NewsItem(
                    news_id=uuid.UUID(news_id),
                    source_id="fed",
                    source_item_id="A-1",
                    title="t",
                    first_observed_at=T0,
                    last_observed_at=T0,
                    authority_class="PRIMARY_CENTRAL_BANK",
                    content_hash="h",
                    title_hash="h",
                )
            )
        with pytest.raises(IntegrityError):
            await session.commit()
