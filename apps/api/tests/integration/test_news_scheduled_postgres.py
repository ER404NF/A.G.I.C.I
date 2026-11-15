"""The scheduled-events calendar on real PostgreSQL (M9.22, M9.36).

The rules under test: an entry's time and firmness are revisions that are appended and never edited;
a revision is stamped when it was recorded and cannot be earlier than the one before it; a view
as of a moment shows the calendar as recorded by then, so a later move or cancellation never changes
what a past view saw; every recording is audited and refuses what it cannot make sense of; the API
pages by cursor and is owner-only; the doctor notices a broken history; and the commands do the
same.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from tests.integration.conftest import Factory
from tests.integration.test_news_doctor_postgres import doctor, sql
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform import cli as root_cli
from trading_platform.api.dependencies import get_db
from trading_platform.db.models.audit_event import AuditEvent
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.instruments.models import Issuer
from trading_platform.news import cli as news_cli
from trading_platform.news.doctor import State
from trading_platform.news.models import ScheduledEvent, ScheduledEventRevision
from trading_platform.news.schedule import (
    ScheduleError,
    create_scheduled_event,
    list_scheduled,
    revise_scheduled_event,
)

T0 = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)
FOMC = datetime(2026, 12, 16, 19, 0, tzinfo=UTC)
CPI = datetime(2026, 11, 12, 13, 30, tzinfo=UTC)
BASIS = "The Fed's published meeting calendar."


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


def z(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


async def add(  # type: ignore[no-untyped-def]
    factory: Factory,
    key: str = "fomc-2026-12",
    *,
    title: str = "FOMC meeting",
    start: datetime = FOMC,
    end: datetime | None = None,
    status: str = "CONFIRMED",
    event_type: str | None = "CENTRAL_BANK_RATE_DECISION",
    issuer_id: uuid.UUID | None = None,
    now: datetime = T0,
    **more,
):
    async with factory() as session:
        revision = await create_scheduled_event(
            session,
            calendar_key=key,
            title=title,
            expected_event_type=event_type,
            issuer_id=issuer_id,
            start=start,
            end=end,
            status=status,
            basis=more.pop("basis", BASIS),
            now=now,
            **more,
        )
        await session.commit()
        return revision


async def revise(  # type: ignore[no-untyped-def]
    factory: Factory,
    key: str = "fomc-2026-12",
    *,
    start: datetime = FOMC,
    end: datetime | None = None,
    status: str = "CONFIRMED",
    now: datetime = T0,
    **more,
):
    async with factory() as session:
        revision = await revise_scheduled_event(
            session,
            key,
            start=start,
            end=end,
            status=status,
            basis=more.pop("basis", BASIS),
            now=now,
            **more,
        )
        await session.commit()
        return revision


async def audit(factory: Factory) -> list[AuditEvent]:
    async with factory() as session:
        return list(
            (
                await session.execute(
                    select(AuditEvent)
                    .where(
                        AuditEvent.category == "news", AuditEvent.operation == "schedule_recorded"
                    )
                    .order_by(AuditEvent.occurred_at, AuditEvent.id)
                )
            ).scalars()
        )


async def listing(factory: Factory, **kwargs):  # type: ignore[no-untyped-def]
    async with factory() as session:
        return await list_scheduled(session, **kwargs)


# ---- recording -----------------------------------------------------------------------------


async def test_an_entry_starts_as_revision_one_stamped_when_it_was_recorded_and_is_audited(
    factory: Factory,
) -> None:
    async with factory() as session:
        issuer = Issuer(legal_name="Acme Robotics Inc.", normalized_name="acme robotics inc")
        session.add(issuer)
        await session.commit()
        issuer_id = issuer.issuer_id
    published = T0 - timedelta(days=100)
    revision = await add(
        factory,
        "acme-q3-earnings",
        title="Acme Q3 earnings",
        start=datetime(2026, 10, 28, 20, 0, tzinfo=UTC),
        end=datetime(2026, 10, 28, 23, 0, tzinfo=UTC),
        status="EXPECTED",
        event_type="EARNINGS",
        issuer_id=issuer_id,
        source_url="https://example.com/ir/calendar",
        source_published_at=published,
    )
    assert (revision.revision_number, revision.time_precision, revision.status) == (
        1,
        "WINDOW",
        "EXPECTED",
    )
    assert revision.observed_at == T0 and revision.source_published_at == published
    assert revision.source_url == "https://example.com/ir/calendar"
    async with factory() as session:
        event = (await session.execute(select(ScheduledEvent))).scalar_one()
    assert (event.calendar_key, event.expected_event_type, event.issuer_id) == (
        "acme-q3-earnings",
        "EARNINGS",
        issuer_id,
    )
    (entry,) = await audit(factory)
    assert entry.actor_type == "cli" and entry.resource_id == str(event.scheduled_event_id)
    assert entry.metadata_["calendar_key"] == "acme-q3-earnings"
    assert entry.metadata_["revision_number"] == 1 and entry.metadata_["basis"] == BASIS


async def test_an_exact_moment_has_no_end_and_a_window_must_have_one_after_its_start(
    factory: Factory,
) -> None:
    exact = await add(factory, "a")
    assert (exact.time_precision, exact.window_end) == ("EXACT", None)
    with pytest.raises(ScheduleError, match="end after it starts"):
        await add(factory, "b", end=FOMC)
    with pytest.raises(ScheduleError, match="end after it starts"):
        await add(factory, "c", end=FOMC - timedelta(hours=1))


async def test_every_refusal_writes_nothing(factory: Factory) -> None:
    async def refused(message: str, **kwargs: object) -> None:
        with pytest.raises(ScheduleError, match=message):
            await add(factory, **kwargs)  # type: ignore[arg-type]

    for key in ("", "Upper", "-lead", "a b", "x" * 101, "ü"):
        await refused("the key is", key=key)
    await refused("a title", title="   ")
    await refused("limit", title="x" * 201)
    await refused("status must be", status="MAYBE")
    await refused("cannot start out cancelled", status="CANCELLED")
    await refused("not an event type", event_type="SOMETHING")
    await refused("no issuer", issuer_id=uuid.uuid4())
    await refused("basis", basis="  ")  # type: ignore[arg-type]
    await refused("https", source_url="http://example.com/x")
    await refused("time zone", start=datetime(2026, 12, 16, 19, 0))
    await refused("time zone", end=datetime(2026, 12, 17, 19, 0))
    await refused("time zone", now=datetime(2026, 10, 19, 12, 0))
    async with factory() as session:
        assert await session.scalar(select(func.count()).select_from(ScheduledEvent)) == 0
        assert await session.scalar(select(func.count()).select_from(ScheduledEventRevision)) == 0
    assert await audit(factory) == []
    await add(factory)
    await refused("already on the calendar")


async def test_a_revision_is_appended_with_a_note_and_the_earlier_one_stays_as_it_was(
    factory: Factory,
) -> None:
    first = await add(factory)
    moved = await revise(
        factory,
        start=FOMC + timedelta(days=1),
        now=T0 + timedelta(days=3),
        note="The Fed moved the meeting a day.",
        basis="Press release of the change.",
        source_url="https://www.federalreserve.gov/newsevents/pressreleases/x.htm",
    )
    assert (moved.revision_number, moved.observed_at, moved.window_start) == (
        2,
        T0 + timedelta(days=3),
        FOMC + timedelta(days=1),
    )
    assert moved.note == "The Fed moved the meeting a day."
    async with factory() as session:
        rows = (
            (
                await session.execute(
                    select(ScheduledEventRevision).order_by(ScheduledEventRevision.revision_number)
                )
            )
            .scalars()
            .all()
        )
    assert [r.revision_number for r in rows] == [1, 2]
    assert rows[0].window_start == first.window_start == FOMC  # not edited
    assert rows[0].basis == BASIS and rows[1].basis == "Press release of the change."
    assert [e.metadata_["revision_number"] for e in await audit(factory)] == [1, 2]


async def test_a_revision_refuses_what_changes_nothing_or_claims_to_be_earlier(
    factory: Factory,
) -> None:
    await add(factory)
    with pytest.raises(ScheduleError, match="nothing changed"):
        await revise(factory, now=T0 + timedelta(hours=1))
    with pytest.raises(ScheduleError, match="cannot be recorded as earlier"):
        await revise(factory, start=FOMC + timedelta(days=1), now=T0 - timedelta(seconds=1))
    with pytest.raises(ScheduleError, match="not on the calendar"):
        await revise(factory, "no-such-entry", start=FOMC + timedelta(days=1))
    with pytest.raises(ScheduleError, match="basis"):
        await revise(factory, start=FOMC + timedelta(days=1), basis=" ")
    with pytest.raises(ScheduleError, match="status must be"):
        await revise(factory, status="MAYBE")
    with pytest.raises(ScheduleError, match="time zone"):
        await revise(factory, start=datetime(2026, 12, 17, 19, 0))
    with pytest.raises(ScheduleError, match="limit"):
        await revise(factory, start=FOMC + timedelta(days=1), note="x" * 1001)
    async with factory() as session:
        assert await session.scalar(select(func.count()).select_from(ScheduledEventRevision)) == 1
    assert len(await audit(factory)) == 1


async def test_an_entry_can_become_a_window_an_exact_time_and_come_back_after_a_cancellation(
    factory: Factory,
) -> None:
    await add(factory)
    window = await revise(
        factory, end=FOMC + timedelta(hours=4), status="EXPECTED", now=T0 + timedelta(hours=1)
    )
    assert (window.time_precision, window.status) == ("WINDOW", "EXPECTED")
    exact = await revise(factory, now=T0 + timedelta(hours=2))
    assert (exact.time_precision, exact.window_end) == ("EXACT", None)
    cancelled = await revise(factory, status="CANCELLED", now=T0 + timedelta(hours=3))
    assert cancelled.status == "CANCELLED"
    back = await revise(factory, start=FOMC + timedelta(days=7), now=T0 + timedelta(hours=4))
    assert (back.revision_number, back.status) == (5, "CONFIRMED")


# ---- point in time -------------------------------------------------------------------------


async def test_a_view_shows_the_calendar_as_recorded_by_then_whatever_happened_after(
    factory: Factory,
) -> None:
    await add(factory)
    moved_at = T0 + timedelta(days=3)
    await revise(factory, start=FOMC + timedelta(days=1), now=moved_at)
    cancelled_at = T0 + timedelta(days=5)
    await revise(factory, start=FOMC + timedelta(days=1), status="CANCELLED", now=cancelled_at)

    before = await listing(factory, as_of=T0 - timedelta(seconds=1), include_cancelled=True)
    assert before == []  # it was not on the calendar yet
    on_day_one = await listing(factory, as_of=T0)
    assert [v.current.window_start for v in on_day_one] == [FOMC]
    after_move = await listing(factory, as_of=moved_at)
    assert [v.current.window_start for v in after_move] == [FOMC + timedelta(days=1)]
    assert [r.revision_number for r in after_move[0].history] == [1, 2]
    assert await listing(factory, as_of=cancelled_at) == []  # cancelled: hidden by default
    shown = await listing(factory, as_of=cancelled_at, include_cancelled=True)
    assert [v.current.status for v in shown] == ["CANCELLED"]
    assert [r.revision_number for r in shown[0].history] == [1, 2, 3]
    # the move and the cancellation, recorded later, did not change what the early views saw
    assert [r.revision_number for r in on_day_one[0].history] == [1]
    assert [
        v.current.status for v in await listing(factory, as_of=cancelled_at - timedelta(seconds=1))
    ] == ["CONFIRMED"]


async def test_the_default_view_is_the_latest_revision_of_every_entry(factory: Factory) -> None:
    await add(factory)
    await revise(factory, start=FOMC + timedelta(days=1), now=T0 + timedelta(days=3))
    (view,) = await listing(factory)
    assert view.current.revision_number == 2 and len(view.history) == 2


async def test_a_window_keeps_the_entries_whose_time_overlaps_it_soonest_first(
    factory: Factory,
) -> None:
    await add(factory, "fomc", start=FOMC)
    await add(factory, "cpi", title="CPI", start=CPI, event_type="INFLATION_RELEASE")
    await add(
        factory,
        "earnings",
        title="Earnings window",
        start=CPI - timedelta(days=1),
        end=CPI + timedelta(days=2),
        status="EXPECTED",
        event_type="EARNINGS",
    )
    everything = await listing(factory)
    assert [v.event.calendar_key for v in everything] == ["earnings", "cpi", "fomc"]

    def keys(views) -> list[str]:  # type: ignore[no-untyped-def]
        return [v.event.calendar_key for v in views]

    # a window overlaps if any part of it falls inside: the earnings window reaches into the 13th
    assert keys(await listing(factory, window_from=CPI + timedelta(days=1))) == ["earnings", "fomc"]
    assert keys(await listing(factory, window_from=CPI + timedelta(days=2, seconds=1))) == ["fomc"]
    assert keys(await listing(factory, window_to=CPI)) == ["earnings", "cpi"]
    assert keys(await listing(factory, window_to=CPI - timedelta(days=1, seconds=-1))) == [
        "earnings"
    ]
    assert keys(await listing(factory, window_from=CPI, window_to=CPI)) == ["earnings", "cpi"]
    assert keys(await listing(factory, expected_event_type="INFLATION_RELEASE")) == ["cpi"]


async def test_paging_by_cursor_returns_every_entry_once_even_at_the_same_time(
    factory: Factory,
) -> None:
    for n in range(5):
        await add(factory, f"same-{n}", title=f"Same time {n}", start=FOMC)
    await add(factory, "earlier", start=CPI)
    seen: list[str] = []
    after = None
    for _ in range(10):
        page = await listing(factory, limit=2, after=after)
        seen.extend(v.event.calendar_key for v in page[:2])
        if len(page) <= 2:
            break
        last = page[1]
        after = (last.current.window_start, last.event.scheduled_event_id)
    assert seen[0] == "earlier" and sorted(seen[1:]) == [f"same-{n}" for n in range(5)]
    assert len(seen) == len(set(seen)) == 6


# ---- the API -------------------------------------------------------------------------------


async def test_the_route_serves_the_calendar_as_it_stood_and_pages_by_cursor(
    api: TestClient, factory: Factory
) -> None:
    await add(factory, "fomc", start=FOMC)
    await add(factory, "cpi", title="CPI", start=CPI, event_type="INFLATION_RELEASE")
    await revise(
        factory, "fomc", start=FOMC + timedelta(days=1), now=T0 + timedelta(days=3), note="Moved."
    )
    with api:
        now = api.get("/api/v1/scheduled-events").json()
        then = api.get(f"/api/v1/scheduled-events?as_of={z(T0 + timedelta(days=1))}").json()
        first = api.get("/api/v1/scheduled-events?limit=1").json()
        second = api.get(f"/api/v1/scheduled-events?limit=1&cursor={first['next_cursor']}").json()
        typed = api.get("/api/v1/scheduled-events?event_type=INFLATION_RELEASE").json()
        windowed = api.get(f"/api/v1/scheduled-events?from={z(FOMC)}").json()
    assert [e["calendar_key"] for e in now["scheduled_events"]] == ["cpi", "fomc"]
    fomc = now["scheduled_events"][1]
    assert fomc["current"]["revision_number"] == 2 and fomc["current"]["note"] == "Moved."
    assert fomc["current"]["window_start"] == z(FOMC + timedelta(days=1))
    assert [r["revision_number"] for r in fomc["history"]] == [1, 2]
    assert (
        fomc["first_recorded_at"] == z(T0)
        and fomc["expected_event_type"] == "CENTRAL_BANK_RATE_DECISION"
    )
    assert fomc["current"]["time_precision"] == "EXACT" and fomc["current"]["window_end"] is None
    assert "recorded" in now["note"] and now["as_of"] is None
    # a view from before the move shows the time it had then
    old = [e for e in then["scheduled_events"] if e["calendar_key"] == "fomc"][0]
    assert old["current"]["window_start"] == z(FOMC) and len(old["history"]) == 1
    assert then["as_of"] == z(T0 + timedelta(days=1))
    assert [e["calendar_key"] for e in first["scheduled_events"]] == ["cpi"]
    assert first["next_cursor"] and second["next_cursor"] is None
    assert [e["calendar_key"] for e in second["scheduled_events"]] == ["fomc"]
    assert [e["calendar_key"] for e in typed["scheduled_events"]] == ["cpi"]
    assert [e["calendar_key"] for e in windowed["scheduled_events"]] == ["fomc"]


async def test_the_route_refuses_bad_input_and_needs_the_owner(
    api: TestClient,
    factory: Factory,
    settings_factory,  # type: ignore[no-untyped-def]
) -> None:
    with api:
        for query in (
            "as_of=2026-10-19T12:00:00",
            "from=2026-10-19T12:00:00",
            "to=2026-10-19T12:00:00",
            f"from={z(FOMC)}&to={z(CPI)}",
            "cursor=not-a-cursor",
            "limit=0",
            "limit=201",
            "event_type=NOT_A_TYPE",
        ):
            assert api.get(f"/api/v1/scheduled-events?{query}").status_code == 422, query
    app, _, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )
    with TestClient(app) as anonymous:
        assert anonymous.get("/api/v1/scheduled-events").status_code == 401


async def test_the_cursor_of_a_longer_page_resumes_after_its_last_entry_and_a_naive_one_is_refused(
    api: TestClient, factory: Factory
) -> None:
    import base64

    for n in range(5):
        await add(factory, f"k{n}", start=FOMC + timedelta(days=n))
    with api:
        seen: list[str] = []
        cursor = None
        for _ in range(5):
            url = "/api/v1/scheduled-events?limit=2" + (f"&cursor={cursor}" if cursor else "")
            body = api.get(url).json()
            seen.extend(e["calendar_key"] for e in body["scheduled_events"])
            cursor = body["next_cursor"]
            if not cursor:
                break
        naive = (
            base64.urlsafe_b64encode(
                json.dumps(["2026-12-16T19:00:00", str(uuid.uuid4())]).encode()
            )
            .decode()
            .rstrip("=")
        )
        refused = api.get(f"/api/v1/scheduled-events?cursor={naive}")
    assert seen == [f"k{n}" for n in range(5)]
    assert refused.status_code == 422


async def test_cancelled_entries_are_hidden_unless_asked_for(
    api: TestClient, factory: Factory
) -> None:
    await add(factory, "gone")
    await revise(factory, "gone", status="CANCELLED", now=T0 + timedelta(hours=1))
    with api:
        hidden = api.get("/api/v1/scheduled-events").json()
        shown = api.get("/api/v1/scheduled-events?include_cancelled=true").json()
    assert hidden["scheduled_events"] == []
    assert [e["current"]["status"] for e in shown["scheduled_events"]] == ["CANCELLED"]


# ---- the doctor ----------------------------------------------------------------------------


async def test_the_doctor_says_an_empty_calendar_is_empty_and_passes_a_whole_one(
    factory: Factory, store: RawArtifactStore
) -> None:
    empty = (await doctor(factory, store))["scheduled events"]
    assert empty.state is State.WARN and "news schedule add" in empty.detail
    await add(factory)
    await revise(factory, start=FOMC + timedelta(days=1), now=T0 + timedelta(days=1))
    checks = await doctor(factory, store)
    assert checks["scheduled events"].state is State.PASS, checks["scheduled events"].detail
    assert "1 entr(ies), 2 revision(s)" in checks["scheduled events"].detail
    assert checks["REST API"].state is State.PASS  # the route the spec lists is served now
    from trading_platform.news.doctor import SERVED_ROUTES

    assert (
        "/scheduled-events" in SERVED_ROUTES and "11 route(s) served" in checks["REST API"].detail
    )


async def test_the_doctor_fails_a_history_that_cannot_be_trusted(
    factory: Factory, store: RawArtifactStore
) -> None:
    await add(factory)
    await revise(factory, start=FOMC + timedelta(days=1), now=T0 + timedelta(days=1))

    async def verdict() -> tuple[State, str]:
        check = (await doctor(factory, store))["scheduled events"]
        return check.state, check.detail

    assert (await verdict())[0] is State.PASS
    # a revision recorded before the one it follows
    await sql(
        factory,
        "UPDATE scheduled_event_revisions SET observed_at = :t WHERE revision_number = 2",
        t=T0 - timedelta(days=1),
    )
    state, detail = await verdict()
    assert state is State.FAIL and "recorded earlier than the one before" in detail
    await sql(
        factory,
        "UPDATE scheduled_event_revisions SET observed_at = :t WHERE revision_number = 2",
        t=T0 + timedelta(days=1),
    )
    # a revision that changed nothing
    await sql(
        factory,
        "UPDATE scheduled_event_revisions SET window_start = :s WHERE revision_number = 2",
        s=FOMC,
    )
    state, detail = await verdict()
    assert state is State.FAIL and "changed neither the time nor the status" in detail
    await sql(
        factory,
        "UPDATE scheduled_event_revisions SET window_start = :s WHERE revision_number = 2",
        s=FOMC + timedelta(days=1),
    )
    assert (await verdict())[0] is State.PASS
    # a gap in the numbering
    await sql(
        factory,
        "UPDATE scheduled_event_revisions SET revision_number = 3 WHERE revision_number = 2",
    )
    state, detail = await verdict()
    assert state is State.FAIL and "are not 1, 2, 3" in detail
    await sql(
        factory,
        "UPDATE scheduled_event_revisions SET revision_number = 2 WHERE revision_number = 3",
    )
    # and an entry whose revisions are all gone
    await sql(factory, "DELETE FROM scheduled_event_revisions")
    state, detail = await verdict()
    assert state is State.FAIL and "or that have none" in detail


async def test_a_revision_that_only_moves_the_end_or_only_the_status_is_a_change(
    factory: Factory, store: RawArtifactStore
) -> None:
    await add(factory)
    await revise(factory, end=FOMC + timedelta(hours=3), now=T0 + timedelta(hours=1))
    await revise(
        factory, end=FOMC + timedelta(hours=3), status="EXPECTED", now=T0 + timedelta(hours=2)
    )
    check = (await doctor(factory, store))["scheduled events"]
    assert check.state is State.PASS, check.detail


async def test_the_doctor_warns_about_a_revision_recorded_around_the_commands(
    factory: Factory, store: RawArtifactStore
) -> None:
    await add(factory)
    await sql(factory, "DELETE FROM audit_events WHERE category = 'news'")
    check = (await doctor(factory, store))["scheduled events"]
    assert check.state is State.WARN and "no audit event" in check.detail
    # a second revision that was audited does not excuse the first, and the reverse
    async with factory() as session:
        await session.execute(text("DELETE FROM scheduled_event_revisions"))
        await session.execute(text("DELETE FROM scheduled_events"))
        await session.commit()
    await add(factory)
    await revise(factory, start=FOMC + timedelta(days=1), now=T0 + timedelta(days=1))
    assert (await doctor(factory, store))["scheduled events"].state is State.PASS
    await sql(
        factory,
        "DELETE FROM audit_events WHERE category = 'news'"
        " AND (metadata->>'revision_number')::int = 2",
    )
    again = (await doctor(factory, store))["scheduled events"]
    assert again.state is State.WARN and "1 revision(s) with no audit event" in again.detail


# ---- the commands --------------------------------------------------------------------------


async def test_the_commands_add_revise_cancel_and_list_with_the_same_refusals(
    factory: Factory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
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

    soon = datetime.now(UTC) + timedelta(days=30)
    code, out = await cli(
        "--json", "schedule", "add", "--key", "fomc-next", "--title", "FOMC meeting",
        "--type", "CENTRAL_BANK_RATE_DECISION", "--start", z(soon), "--basis", BASIS,
    )  # fmt: skip
    assert code == 0 and json.loads(out)["revision_number"] == 1
    code, out = await cli("schedule", "list")
    assert code == 0 and "fomc-next" in out and "CONFIRMED" in out
    code, out = await cli(
        "schedule", "revise", "fomc-next", "--start", z(soon + timedelta(days=1)),
        "--basis", "Press release.", "--note", "Moved a day.",
    )  # fmt: skip
    assert code == 0 and "revision 2" in out
    code, out = await cli("--json", "schedule", "list")
    (row,) = json.loads(out)["scheduled_events"]
    assert row["revision_number"] == 2
    assert row["window_start"].startswith((soon + timedelta(days=1)).strftime("%Y-%m-%d"))
    code, out = await cli("schedule", "cancel", "fomc-next", "--basis", "Press release.")
    assert code == 0 and "CANCELLED" in out
    code, out = await cli("schedule", "list")
    assert code == 0 and "the calendar is empty" in out
    code, out = await cli("schedule", "list", "--all")
    assert code == 0 and "CANCELLED" in out and "(revision 3)" in out
    code, out = await cli("schedule", "list", "--as-of", z(datetime.now(UTC) - timedelta(days=1)))
    assert code == 0 and "the calendar is empty" in out  # it was not recorded yet

    # a window: revise to a window, then back to an exact moment
    code, out = await cli(
        "schedule", "add", "--key", "kap-window", "--title", "Expected report window",
        "--start", z(soon), "--end", z(soon + timedelta(days=2)), "--status", "EXPECTED",
        "--basis", "KAP's expected window.",
    )  # fmt: skip
    assert code == 0
    code, out = await cli("schedule", "revise", "kap-window", "--exact", "--basis", "Confirmed.")
    assert code == 0
    code, out = await cli("--json", "schedule", "list")
    (row,) = json.loads(out)["scheduled_events"]
    assert row["window_end"] is None

    # refusals
    def add_args(*extra: str) -> list[str]:
        return ["schedule", "add", "--key", "x", "--title", "t", "--basis", "b", *extra]

    assert (await cli(*add_args("--start", "tomorrow")))[0] == 2
    code, out = await cli(*add_args("--start", "2026-12-16T19:00:00"))
    assert code == 2 and "time zone" in out
    assert (await cli(*add_args("--start", z(soon), "--issuer", "nope")))[0] == 2
    assert (await cli(*add_args("--start", z(soon), "--type", "SOMETHING")))[0] == 2
    again = ["schedule", "add", "--key", "kap-window", "--title", "t", "--basis", "b"]
    assert (await cli(*again, "--start", z(soon)))[0] == 2  # the key is taken
    code, out = await cli("schedule", "revise", "kap-window", "--basis", "b")
    assert code == 2 and "nothing changed" in out
    code, out = await cli(
        "schedule", "revise", "kap-window", "--exact", "--end", z(soon), "--basis", "b"
    )
    assert code == 2 and "opposite" in out
    code, out = await cli("schedule", "revise", "nope", "--status", "EXPECTED", "--basis", "b")
    assert code == 2 and "not on the calendar" in out
    assert (await cli("schedule", "list", "--as-of", "yesterday"))[0] == 2
    for argv in (
        ["schedule", "add", "--title", "t", "--start", z(soon), "--basis", "b"],
        ["schedule", "add", "--key", "k", "--title", "t", "--start", z(soon)],
        ["schedule", "revise", "kap-window"],
        ["schedule", "cancel", "kap-window"],
    ):
        with pytest.raises(SystemExit):
            root_cli.build_parser().parse_args(["news", *argv])
    assert len(await audit(factory)) == 5  # add, revise, cancel, add, revise
