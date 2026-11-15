"""Correcting which company an event is about, on real PostgreSQL (M9.17, M9.19).

The rules under test: a person can add a link and retract one, always with a note, and each change
is audited; nothing is deleted, so a view from before a correction still shows what was believed
then; a retracted exact link is not recreated by the bridge; the right entity can be linked after
the wrong one is retracted; and the doctor notices a change that left no audit trail.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from tests.integration.conftest import Factory
from tests.integration.test_fundamentals_normalize_postgres import (
    ACC_Q2,
    ACCEPTED,
    SEEN_AFTER,
    load_world,
)
from tests.integration.test_news_doctor_postgres import CONFIG, doctor
from tests.integration.test_news_filing_events_postgres import add_instruments, bridge
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform import cli as root_cli
from trading_platform.api.dependencies import get_db
from trading_platform.db.models.audit_event import AuditEvent
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news import cli as news_cli
from trading_platform.news.corrections import record_status
from trading_platform.news.doctor import State
from trading_platform.news.event_typing import type_items
from trading_platform.news.filing_events import event_id_for
from trading_platform.news.ingestion import Fetch, IncomingItem, observe_item
from trading_platform.news.link_corrections import (
    MAX_NOTE,
    LinkChangeError,
    add_link,
    links_of,
    retract_link,
)
from trading_platform.news.models import EventEntityLink, NewsItem, NewsSource
from trading_platform.news.registry import sync_sources

SOON = datetime(2027, 6, 1, tzinfo=UTC)  # after every filing in the world below
MONETARY = "https://www.federalreserve.gov/feeds/press_monetary.xml"


def knowable(accession: str) -> datetime:
    return ACCEPTED[accession] + SEEN_AFTER


def z(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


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


async def world(factory: Factory, store: RawArtifactStore) -> uuid.UUID:
    issuer_id = await load_world(factory, store)
    await bridge(factory, store)
    return issuer_id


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


async def test_adding_a_link_is_audited_visible_only_from_then_and_reaches_the_instrument_view(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    # an instrument the issuer only had from 2030: the registry rule cannot link it to a 2026 event
    (instrument_id,) = await add_instruments(factory, issuer_id, (date(2030, 1, 1), None))
    await bridge(factory, store, now=SOON)
    event_id = event_id_for(ACC_Q2)
    async with factory() as session:
        link = await add_link(
            session,
            event_id,
            instrument_id=instrument_id,
            note="The company confirmed this share class was listed then.",
            now=SOON + timedelta(days=1),
        )
        await session.commit()
    assert (link.method, link.matched_value, link.created_at) == (
        "MANUAL_REVIEW",
        None,
        SOON + timedelta(days=1),
    )
    (entry,) = await audit(factory, "link_added")
    assert entry.actor_type == "cli" and entry.resource_id == str(event_id)
    assert entry.metadata_["link_id"] == str(link.link_id)
    assert entry.metadata_["note"].startswith("The company confirmed")

    with api:
        before = api.get(f"/api/v1/instruments/{instrument_id}/events?as_of={z(SOON)}").json()
        after = api.get(
            f"/api/v1/instruments/{instrument_id}/events?as_of={z(SOON + timedelta(days=2))}"
        ).json()
        now = api.get(f"/api/v1/instruments/{instrument_id}/events").json()
    assert before["events"] == []  # the link did not exist yet
    assert [(e["event_id"], e["scope"]) for e in after["events"]] == [(str(event_id), "INSTRUMENT")]
    assert [e["event_id"] for e in now["events"]] == [str(event_id)]


async def test_the_bridge_does_not_duplicate_a_link_a_person_already_made(
    factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    (instrument_id,) = await add_instruments(factory, issuer_id, (date(2030, 1, 1), None))
    await bridge(factory, store, now=SOON)
    event_id = event_id_for(ACC_Q2)
    async with factory() as session:
        manual = await add_link(
            session, event_id, instrument_id=instrument_id, note="Checked by hand.", now=SOON
        )
        await session.commit()
    # the registry later learns the instrument existed all along; the bridge now WOULD link it
    await _sql(factory, "UPDATE issuer_instrument_links SET valid_from = '2020-01-01'")
    result = await bridge(factory, store, now=SOON + timedelta(days=1))
    async with factory() as session:
        live = [
            v
            for v in await links_of(session, event_id)
            if v.entity_id == instrument_id and v.retracted_at is None
        ]
    assert [v.link_id for v in live] == [manual.link_id]  # the person's link stands, alone
    assert result.items_new == 0


async def test_a_change_without_a_reason_a_target_or_a_real_event_is_refused(
    factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    event_id = event_id_for(ACC_Q2)
    async with factory() as session:
        for note, why in (("", "say why"), ("   ", "say why"), ("x" * (MAX_NOTE + 1), "limit is")):
            with pytest.raises(LinkChangeError, match=why):
                await add_link(session, event_id, issuer_id=uuid.uuid4(), note=note, now=SOON)
            with pytest.raises(LinkChangeError, match=why):
                await retract_link(session, uuid.uuid4(), note=note, now=SOON)
        with pytest.raises(LinkChangeError, match="exactly one"):
            await add_link(session, event_id, note="why", now=SOON)
        with pytest.raises(LinkChangeError, match="exactly one"):
            await add_link(
                session,
                event_id,
                issuer_id=issuer_id,
                instrument_id=uuid.uuid4(),
                note="why",
                now=SOON,
            )
        with pytest.raises(LinkChangeError, match="no event"):
            await add_link(session, uuid.uuid4(), issuer_id=issuer_id, note="why", now=SOON)
        with pytest.raises(LinkChangeError, match="no issuer"):
            await add_link(session, event_id, issuer_id=uuid.uuid4(), note="why", now=SOON)
        with pytest.raises(LinkChangeError, match="no instrument"):
            await add_link(session, event_id, instrument_id=uuid.uuid4(), note="why", now=SOON)
        with pytest.raises(LinkChangeError, match="already linked"):
            await add_link(session, event_id, issuer_id=issuer_id, note="why", now=SOON)
        with pytest.raises(LinkChangeError, match="not yet known"):
            await add_link(
                session,
                event_id,
                issuer_id=issuer_id,
                note="why",
                now=knowable(ACC_Q2) - timedelta(days=1),
            )
        with pytest.raises(LinkChangeError, match="time zone"):
            await add_link(
                session, event_id, issuer_id=issuer_id, note="why", now=datetime(2027, 6, 1)
            )
        with pytest.raises(LinkChangeError, match="no link"):
            await retract_link(session, uuid.uuid4(), note="why", now=SOON)
    assert await audit(factory, "link_added") == [] and await audit(factory, "link_retracted") == []


async def test_a_retracted_link_leaves_the_present_stays_in_a_past_view_and_is_not_recreated(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    event_id = event_id_for(ACC_Q2)
    async with factory() as session:
        (link,) = [v for v in await links_of(session, event_id) if v.entity_type == "ISSUER"]
        retracted = await retract_link(
            session, link.link_id, note="The CIK mapping was wrong.", now=SOON + timedelta(days=1)
        )
        await session.commit()
        with pytest.raises(LinkChangeError, match="already retracted"):
            await retract_link(session, link.link_id, note="again", now=SOON + timedelta(days=2))
    assert retracted.retracted_at == SOON + timedelta(days=1)
    (entry,) = await audit(factory, "link_retracted")
    assert (
        entry.metadata_["link_id"] == str(link.link_id)
        and entry.metadata_["method"] == "EXPLICIT_SOURCE_ID"
    )

    await bridge(factory, store, now=SOON + timedelta(days=3))  # the bridge must not bring it back
    async with factory() as session:
        rows = (
            (
                await session.execute(
                    select(EventEntityLink).where(
                        EventEntityLink.event_id == event_id, EventEntityLink.issuer_id == issuer_id
                    )
                )
            )
            .scalars()
            .all()
        )
    assert [r.link_id for r in rows] == [link.link_id] and rows[0].retracted_at is not None

    with api:
        now_ = api.get(f"/api/v1/events/{event_id}").json()["event"]
        past = api.get(f"/api/v1/events/{event_id}?as_of={z(SOON)}").json()["event"]
        by_issuer_now = api.get(f"/api/v1/events?issuer_id={issuer_id}").json()["events"]
        by_issuer_past = api.get(f"/api/v1/events?issuer_id={issuer_id}&as_of={z(SOON)}").json()[
            "events"
        ]
    assert [e["entity_type"] for e in now_["entities"]] == []  # no other link was made for it
    assert [e["entity_type"] for e in past["entities"]] == ["ISSUER"]  # believed then
    assert event_id_for(ACC_Q2) not in {uuid.UUID(e["event_id"]) for e in by_issuer_now}
    assert str(event_id) in {e["event_id"] for e in by_issuer_past}


async def test_the_right_entity_can_be_linked_after_the_wrong_one_is_retracted(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    event_id = event_id_for(ACC_Q2)
    async with factory() as session:
        (wrong,) = [v for v in await links_of(session, event_id) if v.entity_type == "ISSUER"]
        await retract_link(session, wrong.link_id, note="wrong", now=SOON)
        again = await add_link(
            session,
            event_id,
            issuer_id=issuer_id,
            note="Checked the filing header.",
            now=SOON + timedelta(days=1),
        )
        await session.commit()
        views = await links_of(session, event_id)
    assert again.link_id != wrong.link_id
    assert [(v.method, v.retracted_at is not None) for v in views] == [
        ("EXPLICIT_SOURCE_ID", True),
        ("MANUAL_REVIEW", False),
    ]
    with api:
        gap = api.get(f"/api/v1/events/{event_id}?as_of={z(SOON + timedelta(hours=12))}").json()[
            "event"
        ]
        later = api.get(f"/api/v1/events/{event_id}?as_of={z(SOON + timedelta(days=2))}").json()[
            "event"
        ]
    assert gap["entities"] == []  # retracted, not yet re-linked: nothing was believed
    assert [e["method"] for e in later["entities"]] == ["MANUAL_REVIEW"]


async def test_a_link_cannot_be_retracted_before_it_existed(
    factory: Factory, store: RawArtifactStore
) -> None:
    await world(factory, store)
    event_id = event_id_for(ACC_Q2)
    async with factory() as session:
        (link,) = [v for v in await links_of(session, event_id) if v.entity_type == "ISSUER"]
        with pytest.raises(LinkChangeError, match="cannot be retracted before"):
            await retract_link(
                session, link.link_id, note="why", now=knowable(ACC_Q2) - timedelta(days=1)
            )


async def test_a_status_change_a_person_records_is_audited_too(
    factory: Factory, store: RawArtifactStore
) -> None:
    await setup_item(factory, store)
    async with factory() as session:
        news_id = (await session.execute(select(NewsItem.news_id))).scalar_one()
        await record_status(session, news_id, "CORRECTED", note="Wording fixed.", observed_at=SOON)
        await session.commit()
    (entry,) = await audit(factory, "status_recorded")
    assert entry.resource_type == "news_item" and entry.resource_id == str(news_id)
    assert entry.metadata_ == {
        "from": "ACTIVE",
        "to": "CORRECTED",
        "revision": 2,
        "note": "Wording fixed.",
    }


async def setup_item(factory: Factory, store: RawArtifactStore) -> None:
    async with factory() as session:
        await sync_sources(session, CONFIG)
        await observe_item(
            session,
            store,
            "fed_press",
            IncomingItem(title="FOMC statement", source_item_id="f-1"),
            Fetch(MONETARY, datetime(2026, 10, 18, tzinfo=UTC), 200, b"<x/>"),
        )
        await session.commit()


async def test_the_doctor_notices_a_change_that_left_no_trail_and_a_retraction_out_of_order(
    factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    await setup_item(factory, store)
    event_id = event_id_for(ACC_Q2)
    # a manual link written straight into the table, with no audit event
    (instrument_id,) = await add_instruments(factory, issuer_id, (date(2030, 1, 1), None))
    async with factory() as session:
        session.add(
            EventEntityLink(
                link_id=uuid.uuid4(),
                event_id=event_id,
                entity_type="INSTRUMENT",
                instrument_id=instrument_id,
                method="MANUAL_REVIEW",
                resolver_version="t",
                note="by hand",
                created_at=SOON,
            )
        )
        await session.commit()
    checks = await doctor(factory, store)
    assert checks["entity resolution"].state is State.WARN
    assert "no audit event" in checks["entity resolution"].detail

    # a retraction dated before the link existed is a failure
    async with factory() as session:
        (link,) = [v for v in await links_of(session, event_id) if v.entity_type == "ISSUER"]
    await _sql(
        factory,
        "UPDATE event_entity_links SET retracted_at = :t, retraction_note = 'x' WHERE link_id = :l",
        t=knowable(ACC_Q2) - timedelta(days=1),
        l=link.link_id,
    )
    checks = await doctor(factory, store)
    assert checks["entity resolution"].state is State.FAIL
    assert "retracted before they existed" in checks["entity resolution"].detail

    # a manual link with no note is a failure
    await _sql(factory, "UPDATE event_entity_links SET retracted_at = NULL, retraction_note = NULL")
    await _sql(factory, "UPDATE event_entity_links SET note = NULL WHERE method = 'MANUAL_REVIEW'")
    checks = await doctor(factory, store)
    assert checks["entity resolution"].state is State.FAIL
    assert "manual link(s) with no note" in checks["entity resolution"].detail


async def test_a_retracted_wrong_link_no_longer_counts_as_a_claim_and_audited_changes_pass(
    factory: Factory, store: RawArtifactStore
) -> None:
    await world(factory, store)
    event_id = event_id_for(ACC_Q2)
    await _sql(
        factory,
        "UPDATE event_entity_links SET matched_value = 'CIK 0000000001'"
        " WHERE method = 'EXPLICIT_SOURCE_ID' AND event_id = :e",
        e=event_id,
    )
    assert (await doctor(factory, store))["entity resolution"].state is State.FAIL
    async with factory() as session:
        (link,) = [v for v in await links_of(session, event_id) if v.entity_type == "ISSUER"]
        await retract_link(session, link.link_id, note="the CIK was wrong", now=SOON)
        await session.commit()
    checks = await doctor(factory, store)
    assert checks["entity resolution"].state is State.PASS
    assert "1 retracted" in checks["entity resolution"].detail


async def test_a_recorded_status_change_with_no_audit_event_is_a_warning(
    factory: Factory, store: RawArtifactStore
) -> None:
    await setup_item(factory, store)
    async with factory() as session:
        news_id = (await session.execute(select(NewsItem.news_id))).scalar_one()
        await record_status(session, news_id, "RETRACTED", note="Withdrawn.", observed_at=SOON)
        await session.commit()
    checks = await doctor(factory, store)
    assert checks["corrections/retractions"].state is State.PASS
    assert "audit event" in checks["corrections/retractions"].detail
    await _sql(factory, "DELETE FROM audit_events WHERE category = 'news'")
    checks = await doctor(factory, store)
    assert checks["corrections/retractions"].state is State.WARN
    assert "no audit event" in checks["corrections/retractions"].detail


async def _sql(factory: Factory, statement: str, **params: object) -> None:
    async with factory() as session:
        await session.execute(text(statement), params)
        await session.commit()


async def test_the_commands_list_add_and_retract_with_the_same_refusals(
    factory: Factory,
    store: RawArtifactStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    issuer_id = await load_world(factory, store)  # a company to link to
    # an event the real clock has already passed: a Fed decision seen yesterday, typed by its rule
    yesterday = datetime.now(UTC) - timedelta(days=1)
    async with factory() as session:
        session.add(
            NewsSource(
                source_id="fed_press", display_name="Fed", authority_class="PRIMARY_CENTRAL_BANK"
            )
        )
        await session.flush()
        result = await observe_item(
            session,
            store,
            "fed_press",
            IncomingItem(title="Federal Reserve issues FOMC statement", source_item_id="d-1"),
            Fetch(MONETARY, yesterday, 200, b"<x/>"),
        )
        await type_items(session, CONFIG)
        await session.commit()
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

    code, out = await run("--json", "link", "list", "--news", str(result.news_id))
    listed = json.loads(out)
    assert code == 0 and listed["links"] == []  # a rate decision names no company
    event_id = listed["event_id"]

    code, out = await run(
        "--json",
        "link",
        "add",
        event_id,
        "--issuer",
        str(issuer_id),
        "--note",
        "The statement names Apple.",
    )
    assert code == 0
    link_id = json.loads(out)["link_id"]
    code, out = await run("link", "list", "--event", event_id)
    assert code == 0 and link_id in out and "MANUAL_REVIEW" in out
    code, out = await run("link", "add", event_id, "--issuer", str(issuer_id), "--note", "again")
    assert code == 2 and "already linked" in out

    code, out = await run("link", "retract", link_id, "--note", "It does not; wrong event.")
    assert code == 0 and "retracted" in out
    code, out = await run("link", "retract", link_id, "--note", "twice")
    assert code == 2 and "already retracted" in out
    code, out = await run("link", "list", "--event", event_id)
    assert "RETRACTED" in out and "wrong event" in out

    assert (await run("link", "add", "nope", "--issuer", str(issuer_id), "--note", "x"))[0] == 2
    assert (await run("link", "add", event_id, "--issuer", "nope", "--note", "x"))[0] == 2
    assert (await run("link", "list", "--news", str(uuid.uuid4())))[0] == 2
    for argv in (
        ["link", "add", event_id, "--note", "no target"],
        ["link", "add", event_id, "--issuer", str(issuer_id)],
        ["link", "retract", link_id],
    ):
        with pytest.raises(SystemExit):
            root_cli.build_parser().parse_args(["news", *argv])
    async with factory() as session:
        assert (
            await session.execute(select(func.count()).select_from(EventEntityLink))
        ).scalar_one() == 1
    assert (
        len(await audit(factory, "link_added")) == 1
        and len(await audit(factory, "link_retracted")) == 1
    )
