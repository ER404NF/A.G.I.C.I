"""Recording a correction, retraction or deletion on real PostgreSQL (M9.18).

The rules under test: only a person records these statuses and always with a note; recording one
adds a version and removes nothing; the original claim and the moment each change became available
stay on record; the status survives a later edit by the publisher; a mistaken record is undone by
another record, not by erasing; and the database itself refuses a status it does not know.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from tests.integration.conftest import Factory
from trading_platform import cli as root_cli
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news import cli as news_cli
from trading_platform.news.corrections import (
    MAX_NOTE,
    StatusChangeError,
    record_status,
    restore_status,
)
from trading_platform.news.ingestion import Fetch, IncomingItem, observe_item
from trading_platform.news.models import NewsItem, NewsRevision, NewsSource

T0 = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)


@pytest.fixture
def store(tmp_path: Path) -> RawArtifactStore:
    return RawArtifactStore(tmp_path / "raw")


async def seed(
    factory: Factory, store: RawArtifactStore, *titles: tuple[str, datetime]
) -> uuid.UUID:
    """One item of one source, seen once per ``(title, time)`` (a new title is a new version)."""

    async with factory() as session:
        if await session.get(NewsSource, "fed") is None:
            session.add(
                NewsSource(
                    source_id="fed", display_name="Fed", authority_class="PRIMARY_CENTRAL_BANK"
                )
            )
            await session.commit()
    news_id: uuid.UUID | None = None
    for title, at in titles:
        async with factory() as session:
            result = await observe_item(
                session,
                store,
                "fed",
                IncomingItem(title=title, source_item_id="A-1"),
                Fetch("https://x.example/feed", at, 200, b"<x/>"),
            )
            await session.commit()
            news_id = result.news_id
    assert news_id is not None
    return news_id


async def revisions(factory: Factory, news_id: uuid.UUID) -> list[NewsRevision]:
    async with factory() as session:
        return list(
            (
                await session.execute(
                    select(NewsRevision)
                    .where(NewsRevision.news_id == news_id)
                    .order_by(NewsRevision.revision_number)
                )
            ).scalars()
        )


async def test_a_retraction_adds_a_version_and_keeps_the_original_claim(
    factory: Factory, store: RawArtifactStore
) -> None:
    news_id = await seed(factory, store, ("Central bank raises rates", T0))
    async with factory() as session:
        change = await record_status(
            session,
            news_id,
            "RETRACTED",
            note="The bank said the headline was issued in error.",
            observed_at=T0 + timedelta(minutes=40),
        )
        await session.commit()
    assert (change.previous_status, change.status, change.revision_number) == (
        "ACTIVE",
        "RETRACTED",
        2,
    )
    versions = await revisions(factory, news_id)
    first, second = versions
    # the original claim is untouched, with the moment it became available
    assert (first.title, first.status, first.basis, first.note) == (
        "Central bank raises rates",
        "ACTIVE",
        "PUBLISHER_FEED",
        None,
    )
    assert first.observed_at == T0
    # the retraction is its own version, with its own moment, carrying the same text
    assert (second.title, second.status, second.basis) == (
        "Central bank raises rates",
        "RETRACTED",
        "OPERATOR",
    )
    assert second.note == "The bank said the headline was issued in error."
    assert second.observed_at == T0 + timedelta(minutes=40)
    assert second.content_hash == first.content_hash and second.observation_id is None
    async with factory() as session:
        item = await session.get(NewsItem, news_id)
        assert item is not None
        assert (item.status, item.current_revision, item.first_observed_at) == ("RETRACTED", 2, T0)
        assert (
            item.title == "Central bank raises rates"
        )  # a retracted item is not deleted or blanked


async def test_the_status_survives_the_publisher_editing_the_text_afterwards(
    factory: Factory, store: RawArtifactStore
) -> None:
    news_id = await seed(factory, store, ("Bank raises rates", T0))
    async with factory() as session:
        await record_status(
            session,
            news_id,
            "CORRECTED",
            note="Figure fixed.",
            observed_at=T0 + timedelta(minutes=5),
        )
        await session.commit()
    # the publisher edits the headline after the correction was recorded
    await seed(factory, store, ("Bank raises rates by 25 points", T0 + timedelta(minutes=30)))
    versions = await revisions(factory, news_id)
    assert [(v.revision_number, v.status, v.basis) for v in versions] == [
        (1, "ACTIVE", "PUBLISHER_FEED"),
        (2, "CORRECTED", "OPERATOR"),
        (3, "CORRECTED", "PUBLISHER_FEED"),  # the edit is kept, and the recorded status holds
    ]
    async with factory() as session:
        item = await session.get(NewsItem, news_id)
        assert item is not None and item.status == "CORRECTED"


async def test_a_plain_publisher_edit_is_an_update_never_a_correction(
    factory: Factory, store: RawArtifactStore
) -> None:
    news_id = await seed(
        factory,
        store,
        ("Bank raises rates", T0),
        ("Bank raises rates by 25", T0 + timedelta(hours=1)),
    )
    versions = await revisions(factory, news_id)
    assert [(v.status, v.basis) for v in versions] == [
        ("ACTIVE", "PUBLISHER_FEED"),
        ("UPDATED", "PUBLISHER_FEED"),
    ]


async def test_nothing_is_recorded_without_a_reason_a_known_status_or_a_real_item(
    factory: Factory, store: RawArtifactStore
) -> None:
    news_id = await seed(factory, store, ("Bank raises rates", T0))
    later = T0 + timedelta(minutes=1)
    async with factory() as session:
        for note in ("", "   ", "x" * (MAX_NOTE + 1)):
            with pytest.raises(StatusChangeError):
                await record_status(session, news_id, "RETRACTED", note=note, observed_at=later)
        for status in ("ACTIVE", "UPDATED", "WITHDRAWN", ""):
            with pytest.raises(StatusChangeError, match="not a status a person records"):
                await record_status(session, news_id, status, note="why", observed_at=later)
        with pytest.raises(StatusChangeError, match="no news item"):
            await record_status(session, uuid.uuid4(), "RETRACTED", note="why", observed_at=later)
        with pytest.raises(StatusChangeError, match="time zone"):
            await record_status(
                session, news_id, "RETRACTED", note="why", observed_at=datetime(2026, 10, 19, 12, 5)
            )
    assert len(await revisions(factory, news_id)) == 1  # every refusal wrote nothing


async def test_history_only_grows_forward_and_the_same_status_is_not_recorded_twice(
    factory: Factory, store: RawArtifactStore
) -> None:
    news_id = await seed(factory, store, ("Bank raises rates", T0 + timedelta(hours=1)))
    async with factory() as session:
        with pytest.raises(StatusChangeError, match="earlier than that"):
            await record_status(session, news_id, "RETRACTED", note="why", observed_at=T0)
        await record_status(
            session, news_id, "RETRACTED", note="why", observed_at=T0 + timedelta(hours=2)
        )
        with pytest.raises(StatusChangeError, match="already RETRACTED"):
            await record_status(
                session, news_id, "RETRACTED", note="again", observed_at=T0 + timedelta(hours=3)
            )
        await session.commit()
    assert len(await revisions(factory, news_id)) == 2


async def test_a_mistaken_record_is_undone_by_another_record_not_by_erasing(
    factory: Factory, store: RawArtifactStore
) -> None:
    plain = await seed(factory, store, ("Never edited", T0))
    async with factory() as session:
        with pytest.raises(StatusChangeError, match="nothing to restore"):
            await restore_status(session, plain, note="why", observed_at=T0 + timedelta(minutes=1))
        await record_status(
            session,
            plain,
            "RETRACTED",
            note="entered by mistake",
            observed_at=T0 + timedelta(minutes=1),
        )
        undone = await restore_status(
            session, plain, note="that was the wrong item", observed_at=T0 + timedelta(minutes=2)
        )
        await session.commit()
    assert (undone.previous_status, undone.status) == ("RETRACTED", "ACTIVE")
    versions = await revisions(factory, plain)
    assert [(v.status, v.basis) for v in versions] == [
        ("ACTIVE", "PUBLISHER_FEED"),
        ("RETRACTED", "OPERATOR"),
        ("ACTIVE", "OPERATOR"),
    ]  # the mistake is still in the history

    # an item the publisher had edited goes back to "updated", not to "never changed"
    edited = await seed(
        factory, store, ("Edited once", T0), ("Edited once, again", T0 + timedelta(minutes=1))
    )
    async with factory() as session:
        await record_status(
            session,
            edited,
            "DELETED_AT_SOURCE",
            note="404 at the source",
            observed_at=T0 + timedelta(minutes=3),
        )
        back = await restore_status(
            session, edited, note="it is back", observed_at=T0 + timedelta(minutes=4)
        )
        await session.commit()
    assert back.status == "UPDATED"


async def test_the_database_refuses_a_status_it_does_not_know(
    factory: Factory, store: RawArtifactStore
) -> None:
    news_id = await seed(factory, store, ("Bank raises rates", T0))
    async with factory() as session:
        session.add(
            NewsRevision(
                news_revision_id=uuid.uuid4(),
                news_id=news_id,
                revision_number=9,
                observed_at=T0,
                title="x",
                content_hash="h",
                status="WITHDRAWN",
            )
        )
        with pytest.raises(IntegrityError):
            await session.flush()
        await session.rollback()
        session.add(
            NewsRevision(
                news_revision_id=uuid.uuid4(),
                news_id=news_id,
                revision_number=9,
                observed_at=T0,
                title="x",
                content_hash="h",
                basis="ROBOT",
            )
        )
        with pytest.raises(IntegrityError):
            await session.flush()


# -- the command line ----------------------------------------------------------------------------
async def run_cli(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    factory: Factory,
    tmp_path: Path,
    *argv: str,
) -> tuple[int, str]:
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(
        news_cli,
        "_with_factory",
        lambda work: asyncio.run_coroutine_threadsafe(work(factory, tmp_path), loop).result(),
    )
    args = root_cli.build_parser().parse_args(["news", *argv])
    code = await asyncio.to_thread(args.func, args)
    return code, capsys.readouterr().out


async def test_the_commands_find_an_item_and_record_and_undo_a_status(
    factory: Factory,
    store: RawArtifactStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # the command stamps the real clock, so the item must have been seen before now
    seen = datetime.now(UTC) - timedelta(hours=1)
    news_id = await seed(factory, store, ("Central bank raises rates 100% (sic)", seen))

    def run(*argv: str):  # type: ignore[no-untyped-def]
        return run_cli(monkeypatch, capsys, factory, tmp_path, *argv)

    code, out = await run("--json", "find", "--q", "100%")
    assert code == 0
    found = json.loads(out)["items"]
    assert [(i["news_id"], i["status"]) for i in found] == [(str(news_id), "ACTIVE")]
    assert (await run("find", "--q", "10_0%"))[
        1
    ].strip() == "no news items match"  # _ is not a wildcard
    assert (await run("find", "--source", "nobody"))[1].strip() == "no news items match"

    code, out = await run("mark", str(news_id), "retracted", "--note", "Withdrawn by the bank.")
    assert code == 0 and "ACTIVE -> RETRACTED" in out and "version 2" in out
    assert "every earlier version is kept" in out
    code, out = await run("--json", "find")
    assert json.loads(out)["items"][0]["status"] == "RETRACTED"

    code, out = await run("mark", str(news_id), "retracted", "--note", "again")
    assert code == 2 and "already RETRACTED" in out
    code, out = await run("--json", "mark", str(news_id), "restored", "--note", "wrong item")
    assert code == 0
    assert json.loads(out)["previous_status"] == "RETRACTED"
    assert json.loads(out)["status"] == "ACTIVE"
    assert [v.status for v in await revisions(factory, news_id)] == [
        "ACTIVE",
        "RETRACTED",
        "ACTIVE",
    ]


async def test_the_commands_refuse_bad_input_with_status_2(
    factory: Factory,
    store: RawArtifactStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    news_id = await seed(
        factory, store, ("Bank raises rates", datetime.now(UTC) - timedelta(hours=1))
    )

    def run(*argv: str):  # type: ignore[no-untyped-def]
        return run_cli(monkeypatch, capsys, factory, tmp_path, *argv)

    code, out = await run("mark", "not-an-id", "retracted", "--note", "why")
    assert code == 2 and "not an item id" in out
    code, out = await run("mark", str(uuid.uuid4()), "retracted", "--note", "why")
    assert code == 2 and "no news item" in out
    code, out = await run("mark", str(news_id), "retracted", "--note", "   ")
    assert code == 2 and "needs a note" in out
    code, out = await run("mark", str(news_id), "restored", "--note", "why")
    assert code == 2 and "nothing to restore" in out
    assert (await run("find", "--limit", "0"))[0] == 2
    # a status the command does not offer, or no note at all, never gets as far as the database
    with pytest.raises(SystemExit):
        root_cli.build_parser().parse_args(
            ["news", "mark", str(news_id), "withdrawn", "--note", "x"]
        )
    with pytest.raises(SystemExit):
        root_cli.build_parser().parse_args(["news", "mark", str(news_id), "retracted"])
    assert len(await revisions(factory, news_id)) == 1
