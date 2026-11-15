"""Macro release values on real PostgreSQL (M9.23): recording, refusals, the database's own
limits, revisions as of a moment, surprises across a whole series, the API, the commands and the
doctor.

The rules under test: a value is recorded NOW and audited; what cannot be true (a number from the
future, a model's consensus, an official number that says nowhere where it is published) is
refused by the code and again by the database; a revised value is a new row and the past keeps the
old one; a consensus is compared only with an actual it was on record before; and a surprise that
cannot be said is a reason, never a zero.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from tests.integration.conftest import Factory
from tests.integration.test_news_doctor_postgres import doctor, sql
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform import cli as root_cli
from trading_platform.api.dependencies import get_db
from trading_platform.db.models.audit_event import AuditEvent
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news import cli as news_cli
from trading_platform.news.doctor import State
from trading_platform.news.ingestion import Fetch, IncomingItem, observe_item
from trading_platform.news.macro import (
    MacroError,
    MacroReason,
    Standardized,
    Surprise,
    add_value,
    releases,
    series_keys,
)
from trading_platform.news.models import MacroReleaseValue, NewsSource, ScheduledEvent
from trading_platform.news.schedule import create_scheduled_event

T0 = datetime(2026, 10, 14, 12, 30, tzinfo=UTC)  # a release
NOW = T0 + timedelta(minutes=3)  # when it was written down
URL = "https://www.bls.gov/news.release/cpi.nr0.htm"


@pytest.fixture
def store(tmp_path: Path) -> RawArtifactStore:
    return RawArtifactStore(tmp_path / "raw")


def args(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "series_key": "us.cpi.yoy",
        "kind": "ACTUAL",
        "period": "2026-09",
        "value": "3.1",
        "unit": "PERCENT",
        "seasonal_adjustment": "SA",
        "release_time": T0,
        "source_name": "US Bureau of Labor Statistics",
        "basis": "Table A of the release",
        "source_url": URL,
        "now": NOW,
    }
    return {**base, **over}


async def record(factory: Factory, **over: Any) -> MacroReleaseValue:
    async with factory() as session:
        row = await add_value(session, **args(**over))
        await session.commit()
        return row


async def audit(factory: Factory) -> list[AuditEvent]:
    async with factory() as session:
        return list(
            (
                await session.execute(
                    select(AuditEvent).where(
                        AuditEvent.category == "news",
                        AuditEvent.operation == "macro_value_recorded",
                    )
                )
            ).scalars()
        )


async def count(factory: Factory) -> int:
    async with factory() as session:
        return (
            await session.execute(select(func.count()).select_from(MacroReleaseValue))
        ).scalar_one()


def consensus(**over: Any) -> dict[str, Any]:
    """A provider's forecast: taken the day before the release, written down two hours before."""

    return args(
        **{
            "kind": "CONSENSUS",
            "value": "3.0",
            "source_name": "A consensus provider",
            "basis": "Provider's survey of 40 economists, taken the day before",
            "source_url": None,
            "release_time": T0 - timedelta(days=1),
            "now": T0 - timedelta(hours=2),
            **over,
        }
    )


# ---- recording -----------------------------------------------------------------------------


async def test_a_value_is_recorded_now_exactly_with_its_period_and_audited(
    factory: Factory,
) -> None:
    row = await record(factory, value="3.10")
    assert row.value == Decimal("3.1000000000") and row.observed_at == NOW
    assert (row.period, str(row.period_start), str(row.period_end)) == (
        "2026-09",
        "2026-09-01",
        "2026-09-30",
    )
    assert row.release_period == "2026-09" and row.source_kind == "OFFICIAL_RELEASE"
    (event,) = await audit(factory)
    assert event.resource_id == str(row.value_id)
    assert event.metadata_["series_key"] == "us.cpi.yoy" and event.metadata_["revision"] is False
    assert event.metadata_["value"] == "3.10" and event.metadata_["origin"] == "PERSON"


async def test_a_previous_and_its_revision_are_about_the_period_before_the_release(
    factory: Factory,
) -> None:
    await record(factory, kind="ACTUAL", period="2026-09")
    previous = await record(
        factory, kind="PREVIOUS", period="2026-08", release_period="2026-09", value="2.9"
    )
    revised = await record(
        factory, kind="REVISED_PREVIOUS", period="2026-08", release_period="2026-09", value="3.0"
    )
    assert (previous.period, previous.release_period) == ("2026-08", "2026-09")
    assert (revised.period, revised.release_period) == ("2026-08", "2026-09")
    async with factory() as session:
        (release,) = await releases(session, "us.cpi.yoy")
    assert release.previous is not None and release.previous.value == Decimal("2.9")
    assert release.revised_previous is not None and release.revised_previous.value == Decimal("3.0")


async def test_an_official_value_can_name_the_release_item_and_the_calendar_entry(
    factory: Factory, store: RawArtifactStore
) -> None:
    async with factory() as session:
        session.add(
            NewsSource(source_id="bls", display_name="BLS", authority_class="PRIMARY_STATISTICS")
        )
        await session.flush()
        result = await observe_item(
            session,
            store,
            "bls",
            IncomingItem(title="The Consumer Price Index for September", source_item_id="cpi"),
            Fetch(URL, T0, 200, b"<x/>"),
        )
        await create_scheduled_event(
            session,
            calendar_key="us.cpi.2026-09",
            title="CPI for September",
            start=T0,
            status="CONFIRMED",
            basis="BLS release calendar",
            now=T0 - timedelta(days=30),
        )
        await session.commit()
        news_id = result.news_id
    row = await record(factory, source_url=None, news_id=news_id, calendar_key="us.cpi.2026-09")
    async with factory() as session:
        entry = (await session.execute(select(ScheduledEvent))).scalars().one()
    assert row.news_id == news_id and row.scheduled_event_id == entry.scheduled_event_id


async def test_a_consensus_is_a_separate_sources_forecast_by_a_person(
    factory: Factory,
) -> None:
    row = await record(factory, **consensus())
    assert row.source_kind == "CONSENSUS_PROVIDER" and row.origin == "PERSON"
    assert row.release_time == T0 - timedelta(days=1) and row.observed_at == T0 - timedelta(hours=2)
    assert row.source_name == "A consensus provider" and row.source_url is None


# ---- refusals ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("over", "message"),
    [
        ({"series_key": "US CPI"}, "series key"),
        ({"series_key": ""}, "series key"),
        ({"kind": "FORECAST"}, "the kind is one of"),
        ({"unit": "PERCENTS"}, "the unit is one of"),
        ({"seasonal_adjustment": "ADJUSTED"}, "seasonal adjustment"),
        ({"origin": "ROBOT"}, "the origin is one of"),
        ({"value": "abc"}, "not a number"),
        ({"value": "NaN"}, "finite number"),
        ({"value": "Infinity"}, "finite number"),
        ({"value": "1e30"}, "finite number"),
        ({"value": "10000000000000000000"}, "finite number"),
        ({"value": "1.12345678901"}, "at most 10 decimal places"),
        ({"series_key": "us.cpi\n"}, "series key"),
        ({"period": "2026-13"}, "not a period"),
        ({"period": "September"}, "not a period"),
        ({"kind": "PREVIOUS"}, "name the release's period"),
        (
            {"kind": "PREVIOUS", "period": "2026-10", "release_period": "2026-09"},
            "must come before",
        ),
        (
            {"kind": "REVISED_PREVIOUS", "period": "2026-09", "release_period": "2026-09"},
            "must come before",
        ),
        ({"release_period": "2026-08"}, "for the period of its own release"),
        ({"release_time": NOW + timedelta(hours=1)}, "has not happened yet"),
        ({"source_name": "  "}, "say the source"),
        ({"basis": ""}, "say where it was read"),
        ({"source_name": "x" * 201}, "at most 200"),
        ({"note": "x" * 501}, "at most 500"),
        ({"source_url": "http://www.bls.gov/x"}, "https address"),
        ({"source_url": None}, "says where it is published"),
        ({"source_url": None, "news_id": uuid.uuid4()}, "no news item"),
        ({"calendar_key": "nope"}, "no calendar entry"),
        ({"release_time": datetime(2026, 10, 14, 12, 30)}, "time zone"),  # noqa: DTZ001
        ({"now": datetime(2026, 10, 14, 12, 30)}, "time zone"),  # noqa: DTZ001
    ],
)
async def test_what_cannot_be_true_is_refused_and_writes_nothing(
    factory: Factory, over: dict[str, Any], message: str
) -> None:
    async with factory() as session:
        with pytest.raises(MacroError, match=message):
            await add_value(session, **args(**over))
        await session.rollback()
    assert await count(factory) == 0 and await audit(factory) == []


async def test_a_model_never_writes_a_consensus_and_a_forecast_is_not_from_the_future(
    factory: Factory,
) -> None:
    async with factory() as session:
        with pytest.raises(MacroError, match="a model never invents one"):
            await add_value(session, **consensus(origin="AI"))
        with pytest.raises(MacroError, match="cannot be taken in the future"):
            await add_value(session, **consensus(release_time=NOW + timedelta(days=1)))
        # a model may read an official number off a release when it says where
        row = await add_value(session, **args(origin="AI"))
        assert row.origin == "AI"
        await session.rollback()
    assert await count(factory) == 0


async def test_the_same_value_twice_is_refused_and_a_changed_one_is_a_revision(
    factory: Factory,
) -> None:
    await record(factory)
    async with factory() as session:
        with pytest.raises(MacroError, match="already recorded"):
            await add_value(session, **args(now=NOW + timedelta(hours=1)))
        await session.rollback()
    revised = await record(factory, value="3.2", now=NOW + timedelta(days=2))
    assert revised.observed_at == NOW + timedelta(days=2) and await count(factory) == 2
    events = await audit(factory)
    assert sorted(e.metadata_["revision"] for e in events) == [False, True]
    # a different source for the same number is its own record, not a duplicate
    await record(factory, source_name="Another publisher", now=NOW + timedelta(days=3))
    assert await count(factory) == 3


@pytest.mark.parametrize(
    ("over", "stored"),
    [
        ({"value": "9999999999999999999"}, Decimal("9999999999999999999")),
        ({"value": "-9999999999999999999.5"}, Decimal("-9999999999999999999.5")),
        ({"value": "1.1234567891"}, Decimal("1.1234567891")),
        ({"value": "3.100000000000000"}, Decimal("3.1")),  # trailing zeros are not places
        ({"value": 3}, Decimal(3)),
        ({"release_time": NOW}, None),  # published the moment it was written down
        ({"source_name": "s" * 200}, None),
        ({"basis": "b" * 500}, None),
        ({"note": "n" * 500}, None),
        ({"basis": "  Table   A,\n row 1 "}, None),
    ],
)
async def test_what_is_at_the_limit_is_accepted_exactly(
    factory: Factory, over: dict[str, Any], stored: Decimal | None
) -> None:
    row = await record(factory, **over)
    if stored is not None:
        assert row.value == stored
    if "basis" in over and over["basis"].startswith("  Table"):
        assert row.basis == "Table A, row 1"  # whitespace runs are one space
    assert await count(factory) == 1


async def test_a_view_needs_a_time_zone(factory: Factory) -> None:
    async with factory() as session:
        with pytest.raises(MacroError, match="time zone"):
            await releases(session, "us.cpi.yoy", datetime(2026, 10, 14))  # noqa: DTZ001


# ---- the same number again ------------------------------------------------------------------


async def test_the_same_number_from_another_source_is_its_own_record(factory: Factory) -> None:
    await record(factory)
    other = await record(factory, source_name="Another publisher", now=NOW + timedelta(hours=1))
    assert other.source_name == "Another publisher"
    flags = {e.metadata_["source"]: e.metadata_["revision"] for e in await audit(factory)}
    assert flags == {"US Bureau of Labor Statistics": False, "Another publisher": False}


async def test_the_same_number_for_another_period_or_release_is_not_a_duplicate(
    factory: Factory,
) -> None:
    await record(factory, kind="PREVIOUS", period="2026-08", release_period="2026-09", value="2.9")
    await record(factory, kind="PREVIOUS", period="2026-07", release_period="2026-09", value="2.9")
    await record(factory, kind="PREVIOUS", period="2026-08", release_period="2026-10", value="2.9")
    assert await count(factory) == 3
    async with factory() as session:
        with pytest.raises(MacroError, match="already recorded"):
            await add_value(
                session,
                **args(kind="PREVIOUS", period="2026-08", release_period="2026-09", value="2.9"),
            )
        await session.rollback()


@pytest.mark.parametrize(
    "changed",
    [
        {"unit": "BASIS_POINTS"},
        {"seasonal_adjustment": "NSA"},
        {"release_time": T0 - timedelta(minutes=30)},
    ],
)
async def test_a_changed_unit_adjustment_or_time_is_a_revision_not_a_duplicate(
    factory: Factory, changed: dict[str, Any]
) -> None:
    await record(factory)
    revised = await record(factory, now=NOW + timedelta(days=1), **changed)
    assert revised.observed_at == NOW + timedelta(days=1)
    assert [e.metadata_["revision"] for e in await audit(factory)].count(True) == 1


async def test_repeating_the_latest_value_is_refused_even_after_a_revision(
    factory: Factory,
) -> None:
    await record(factory, value="3.1")
    await record(factory, value="3.2", now=NOW + timedelta(days=1))
    async with factory() as session:
        with pytest.raises(MacroError, match="already recorded"):
            await add_value(session, **args(value="3.2", now=NOW + timedelta(days=2)))
        await session.rollback()
    # going back to the first number is a change, and is recorded as one
    back = await record(factory, value="3.1", now=NOW + timedelta(days=3))
    assert back.value == Decimal("3.1") and await count(factory) == 3


async def test_a_release_recorded_late_is_in_its_place_with_the_right_history(
    factory: Factory,
) -> None:
    months = [
        (n, datetime(2025, 1, 14, 12, 30, tzinfo=UTC) + timedelta(days=31 * n)) for n in (3, 1, 2)
    ]
    for (
        n,
        released,
    ) in months:  # the third release is written down first, then the first, then the second
        for kind, value, taken, written in (
            ("ACTUAL", "3.1", released, released + timedelta(minutes=2)),
            ("CONSENSUS", "3.0", released - timedelta(days=1), released - timedelta(hours=3)),
        ):
            await record(
                factory,
                kind=kind,
                value=value,
                period=f"2025-{n:02d}",
                release_time=taken,
                now=written + timedelta(days=100 - n),
                **({} if kind == "ACTUAL" else consensus_fields()),
            )
    async with factory() as session:
        found = await releases(session, "us.cpi.yoy")
    assert [r.release_period for r in found] == ["2025-03", "2025-02", "2025-01"]
    # recorded days after their releases, so none of the forecasts was on record in time
    assert all(r.surprise.reason is MacroReason.CONSENSUS_AFTER_RELEASE for r in found)


def consensus_fields() -> dict[str, Any]:
    return {"source_name": "A consensus provider", "basis": "Survey", "source_url": None}


# ---- the database says the same -----------------------------------------------------------


def row(**over: Any) -> MacroReleaseValue:
    fields: dict[str, Any] = {
        "value_id": uuid.uuid4(),
        "series_key": "us.cpi.yoy",
        "release_period": "2026-09",
        "period": "2026-09",
        "period_start": datetime(2026, 9, 1).date(),
        "period_end": datetime(2026, 9, 30).date(),
        "kind": "ACTUAL",
        "value": Decimal("3.1"),
        "unit": "PERCENT",
        "seasonal_adjustment": "SA",
        "release_time": T0,
        "observed_at": NOW,
        "source_kind": "OFFICIAL_RELEASE",
        "source_name": "BLS",
        "source_url": URL,
        "basis": "Table A",
        "origin": "PERSON",
    }
    return MacroReleaseValue(**{**fields, **over})


@pytest.mark.parametrize(
    "bad",
    [
        {"kind": "CONSENSUS", "source_kind": "CONSENSUS_PROVIDER", "origin": "AI"},
        {"kind": "CONSENSUS"},  # a consensus from an official release
        {"source_kind": "CONSENSUS_PROVIDER"},  # an actual from a provider
        {"source_url": None},  # an official number with nowhere it is published
        {"source_url": "http://www.bls.gov/x"},
        {"unit": "DOLLARS"},
        {"seasonal_adjustment": "ADJUSTED"},
        {"kind": "FORECAST"},
        {"origin": "ROBOT"},
        {"series_key": "Bad Key"},
        {"period_end": datetime(2026, 8, 31).date()},
        {"release_period": "2026-08"},  # an actual is about its own release
        {
            "kind": "CONSENSUS",
            "source_kind": "CONSENSUS_PROVIDER",
            "release_period": "2026-10",
            "source_url": None,
        },
        {"basis": "  "},
        {"source_name": ""},
    ],
)
async def test_the_database_refuses_what_the_code_refuses(
    factory: Factory, bad: dict[str, Any]
) -> None:
    async with factory() as session:
        session.add(row(**bad))
        with pytest.raises(IntegrityError):
            await session.commit()


async def test_the_database_keeps_one_row_per_record(factory: Factory) -> None:
    async with factory() as session:
        session.add(row())
        await session.commit()
        session.add(row())  # the same series, kind, period, source and moment
        with pytest.raises(IntegrityError):
            await session.commit()


# ---- as known at a moment -------------------------------------------------------------------


async def test_a_view_from_before_a_revision_shows_the_value_that_was_known_then(
    factory: Factory,
) -> None:
    await record(factory, value="3.1")
    await record(factory, value="3.2", now=NOW + timedelta(days=2))
    await record(factory, **consensus())
    async with factory() as session:
        now_view = await releases(session, "us.cpi.yoy")
        then = await releases(session, "us.cpi.yoy", NOW + timedelta(days=1))
        before = await releases(session, "us.cpi.yoy", NOW - timedelta(minutes=1))
    assert now_view[0].actual is not None and now_view[0].actual.value == Decimal("3.2")
    assert now_view[0].surprise.value == Decimal("0.2")
    assert then[0].actual is not None and then[0].actual.value == Decimal("3.1")
    assert then[0].surprise.value == Decimal("0.1")
    assert before == []  # not yet written down


async def test_a_consensus_written_after_the_release_is_shown_but_gives_no_surprise(
    factory: Factory,
) -> None:
    await record(factory)
    await record(
        factory,
        **{**consensus(), "release_time": T0 - timedelta(hours=1), "now": NOW + timedelta(hours=4)},
    )
    async with factory() as session:
        (release,) = await releases(session, "us.cpi.yoy")
    assert release.consensus is not None
    assert (
        release.surprise.value is None
        and release.surprise.reason is MacroReason.CONSENSUS_AFTER_RELEASE
    )


async def test_a_series_gets_a_standardized_surprise_after_eight_earlier_ones(
    factory: Factory,
) -> None:
    for n in range(1, 11):
        released = datetime(2025, 1, 14, 12, 30, tzinfo=UTC) + timedelta(days=31 * n)
        period = f"2025-{n:02d}" if n <= 12 else f"2026-{n - 12:02d}"
        await record(
            factory,
            period=period,
            value="3.1" if n % 2 else "2.9",
            release_time=released,
            now=released + timedelta(minutes=2),
        )
        await record(
            factory,
            **{
                **consensus(period=period),
                "release_time": released - timedelta(days=1),
                "now": released - timedelta(hours=3),
            },
        )
    async with factory() as session:
        found = await releases(session, "us.cpi.yoy")
        assert await series_keys(session) == ["us.cpi.yoy"]
    assert [r.standardized.history for r in reversed(found)] == list(range(10))
    assert all(r.standardized.reason is MacroReason.TOO_LITTLE_HISTORY for r in found[-8:])
    assert found[1].standardized.value == Decimal("0.9354") and found[0].standardized.history == 9


# ---- the API --------------------------------------------------------------------------------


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


async def test_the_api_serves_decimals_as_text_with_the_reason_for_a_missing_number(
    api: TestClient,  # type: ignore[type-arg]
    factory: Factory,
) -> None:
    await record(factory, value="3.10")
    await record(factory, **consensus())
    await record(factory, kind="PREVIOUS", period="2026-08", release_period="2026-09", value="2.9")
    await record(
        factory, kind="REVISED_PREVIOUS", period="2026-08", release_period="2026-09", value="3.0"
    )
    await record(factory, series_key="eu.hicp.yoy", value="2.0", period="2026-09")
    with api:
        series = api.get("/api/v1/macro-series").json()
        body = api.get("/api/v1/macro-releases", params={"series_key": "us.cpi.yoy"}).json()
        no_consensus = api.get(
            "/api/v1/macro-releases", params={"series_key": "eu.hicp.yoy"}
        ).json()
    assert series == {"series": ["eu.hicp.yoy", "us.cpi.yoy"]}
    (release,) = body["releases"]
    assert release["actual"]["value"] == "3.1" and release["actual"]["origin"] == "PERSON"
    assert release["actual"]["source_url"] == URL
    assert release["previous"]["value"] == "2.9" and release["previous"]["period"] == "2026-08"
    assert release["revised_previous"]["value"] == "3"
    assert release["revised_previous"]["period"] == "2026-08"
    assert release["actual"]["period"] == "2026-09" and release["release_period"] == "2026-09"
    assert release["actual"]["news_id"] is None and release["series_key"] == "us.cpi.yoy"
    assert release["release_time"] == z(T0) and release["actual"]["observed_at"] == z(NOW)
    assert release["consensus"]["release_time"] == z(T0 - timedelta(days=1))
    assert release["consensus"]["observed_at"] == z(T0 - timedelta(hours=2))
    assert release["consensus"]["value"] == "3"  # a decimal as text, normalized
    assert release["consensus"]["source_name"] == "A consensus provider"
    assert release["surprise"] == {"value": "0.1", "reason": None}
    assert release["standardized"] == {"value": None, "reason": "TOO_LITTLE_HISTORY", "history": 0}
    assert (release["unit"], release["seasonal_adjustment"]) == ("PERCENT", "SA")
    assert "never invents" not in body["note"] and "separate source" in body["note"]
    (other,) = no_consensus["releases"]
    assert other["consensus"] is None
    assert other["surprise"] == {"value": None, "reason": "NO_CONSENSUS"}  # not a zero


async def test_the_api_says_the_unit_the_adjustment_and_how_much_history_a_z_has(
    api: TestClient,  # type: ignore[type-arg]
    factory: Factory,
) -> None:
    for n in range(1, 11):
        released = datetime(2025, 1, 14, 12, 30, tzinfo=UTC) + timedelta(days=31 * n)
        period = f"2025-{n:02d}" if n <= 12 else f"2026-{n - 12:02d}"
        unit = {"unit": "BASIS_POINTS", "seasonal_adjustment": "NSA"}
        await record(
            factory,
            period=period,
            value="310" if n % 2 else "290",
            release_time=released,
            now=released + timedelta(minutes=2),
            **unit,
        )
        await record(
            factory,
            **{
                **consensus(period=period, value="300", **unit),
                "release_time": released - timedelta(days=1),
                "now": released - timedelta(hours=3),
            },
        )
    with api:
        body = api.get("/api/v1/macro-releases", params={"series_key": "us.cpi.yoy"}).json()
    newest, ninth = body["releases"][0], body["releases"][1]
    assert (newest["unit"], newest["seasonal_adjustment"]) == ("BASIS_POINTS", "NSA")
    assert newest["standardized"]["history"] == 9 and newest["standardized"]["value"] is not None
    assert ninth["standardized"] == {"value": "0.9354", "reason": None, "history": 8}
    assert newest["surprise"]["value"] == "-10"
    assert body["releases"][-1]["standardized"]["history"] == 0


async def test_the_api_says_who_wrote_a_value_and_which_news_item_it_came_from(
    api: TestClient,  # type: ignore[type-arg]
    factory: Factory,
    store: RawArtifactStore,
) -> None:
    async with factory() as session:
        session.add(
            NewsSource(source_id="bls", display_name="BLS", authority_class="PRIMARY_STATISTICS")
        )
        await session.flush()
        item = await observe_item(
            session,
            store,
            "bls",
            IncomingItem(title="The Consumer Price Index for September", source_item_id="cpi"),
            Fetch(URL, T0, 200, b"<x/>"),
        )
        await session.commit()
    await record(factory, source_url=None, news_id=item.news_id, origin="AI")
    with api:
        body = api.get("/api/v1/macro-releases", params={"series_key": "us.cpi.yoy"}).json()
    actual = body["releases"][0]["actual"]
    assert actual["origin"] == "AI" and actual["news_id"] == str(item.news_id)
    assert actual["source_url"] is None


async def test_the_api_is_for_the_signed_in_owner_only(
    api: TestClient,  # type: ignore[type-arg]
    settings_factory,  # type: ignore[no-untyped-def]
    factory: Factory,
) -> None:
    await record(factory)
    app, _, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )

    async def real_session() -> AsyncIterator:  # type: ignore[type-arg]
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = real_session
    with TestClient(app) as anonymous:
        assert anonymous.get("/api/v1/macro-series").status_code == 401
        denied = anonymous.get("/api/v1/macro-releases", params={"series_key": "us.cpi.yoy"})
        assert denied.status_code == 401 and "releases" not in denied.json()
    with api:
        assert api.get("/api/v1/macro-series").status_code == 200


async def test_the_api_limits_the_page_and_says_how_many_it_will_give(
    api: TestClient,  # type: ignore[type-arg]
    factory: Factory,
) -> None:
    for n in range(1, 27):
        year, month = 2023 + (n - 1) // 12, (n - 1) % 12 + 1
        await record(
            factory,
            period=f"{year}-{month:02d}",
            release_time=T0 + timedelta(days=31 * n),
            now=NOW + timedelta(days=31 * n),
        )
    with api:
        default = api.get("/api/v1/macro-releases", params={"series_key": "us.cpi.yoy"}).json()
        assert len(default["releases"]) == 24  # the default page
        most = api.get("/api/v1/macro-releases", params={"series_key": "us.cpi.yoy", "limit": 120})
        assert most.status_code == 200 and len(most.json()["releases"]) == 26
        for refused in (0, 121, -1):
            response = api.get(
                "/api/v1/macro-releases", params={"series_key": "us.cpi.yoy", "limit": refused}
            )
            assert response.status_code == 422, refused
        long_key = api.get("/api/v1/macro-releases", params={"series_key": "x" * 101})
        assert long_key.status_code == 422
        assert api.get("/api/v1/macro-releases", params={"series_key": ""}).status_code == 422


async def test_the_api_is_a_point_in_time_view_and_refuses_what_is_not_valid(
    api: TestClient,  # type: ignore[type-arg]
    factory: Factory,
) -> None:
    await record(factory, value="3.1")
    await record(factory, value="3.2", now=NOW + timedelta(days=2))
    with api:
        first = api.get(
            "/api/v1/macro-releases",
            params={"series_key": "us.cpi.yoy", "as_of": z(NOW + timedelta(days=1))},
        ).json()
        assert first["releases"][0]["actual"]["value"] == "3.1" and first["as_of"] is not None
        empty = api.get(
            "/api/v1/macro-releases",
            params={"series_key": "us.cpi.yoy", "as_of": z(NOW - timedelta(days=1))},
        )
        assert (
            empty.status_code == 200 and empty.json()["releases"] == []
        )  # known series, nothing yet
        unknown = api.get("/api/v1/macro-releases", params={"series_key": "nope"})
        assert unknown.status_code == 404
        naive = api.get(
            "/api/v1/macro-releases",
            params={"series_key": "us.cpi.yoy", "as_of": "2026-10-14T12:30:00"},
        )
        assert naive.status_code == 422
        assert api.get("/api/v1/macro-releases").status_code == 422
        too_many = api.get("/api/v1/macro-releases", params={"series_key": "x", "limit": 1000})
        assert too_many.status_code == 422


async def test_the_api_cuts_a_long_series_to_the_limit_newest_first(
    api: TestClient,  # type: ignore[type-arg]
    factory: Factory,
) -> None:
    for n in range(1, 6):
        await record(
            factory,
            period=f"2025-{n:02d}",
            release_time=T0 + timedelta(days=31 * n),
            now=NOW + timedelta(days=31 * n),
        )
    with api:
        body = api.get(
            "/api/v1/macro-releases", params={"series_key": "us.cpi.yoy", "limit": 2}
        ).json()
    assert [r["release_period"] for r in body["releases"]] == ["2025-05", "2025-04"]


# ---- the commands ---------------------------------------------------------------------------


async def test_the_commands_record_list_and_refuse(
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
        parsed = root_cli.build_parser().parse_args(["news", *argv])
        code = await asyncio.to_thread(parsed.func, parsed)
        return code, capsys.readouterr().out

    released = (datetime.now(UTC) - timedelta(hours=1)).replace(microsecond=0)
    common = [
        "--series", "us.cpi.yoy", "--period", "2026-09", "--unit", "PERCENT",
        "--adjustment", "SA", "--release-time", z(released),
    ]  # fmt: skip
    code, out = await cli("macro", "list", "--series", "us.cpi.yoy")
    assert code == 0 and "no releases of us.cpi.yoy are recorded" in out
    code, out = await cli("macro", "series")
    assert code == 0 and "no macro values are recorded" in out

    code, out = await cli(
        "--json", "macro", "add", "--kind", "ACTUAL", "--value", "3.10", *common,
        "--source", "BLS", "--basis", "Table A", "--url", URL,
    )  # fmt: skip
    assert code == 0
    added = json.loads(out)
    assert (added["kind"], added["value"], added["period"], added["unit"]) == (
        "ACTUAL",
        "3.1",
        "2026-09",
        "PERCENT",
    )
    code, out = await cli(
        "macro", "add", "--kind", "CONSENSUS", "--value", "3.0", *common[:-2],
        "--release-time", z(released - timedelta(days=1)),
        "--source", "A provider", "--basis", "Survey of 40 economists",
    )  # fmt: skip
    assert code == 0 and "recorded: CONSENSUS us.cpi.yoy 2026-09 = 3 PERCENT" in out
    # the command records at the moment it runs, which is after the release: the forecast is shown
    # and gives no surprise
    code, out = await cli("macro", "list", "--series", "us.cpi.yoy")
    assert code == 0 and "actual 3.1" in out and "consensus 3  surprise none" in out
    assert "CONSENSUS_AFTER_RELEASE" in out

    for argv, message in (
        (("--kind", "ACTUAL", "--value", "abc"), "not a number"),
        (("--kind", "ACTUAL", "--value", "1", "--url", "http://x.example"), "https address"),
        (("--kind", "CONSENSUS", "--value", "1", "--origin", "AI"), "never invents"),
        (("--kind", "PREVIOUS", "--value", "1"), "name the release's period"),
    ):
        code, out = await cli(
            "macro", "add", *argv, *common, "--source", "BLS", "--basis", "x",
            *(["--url", URL] if "--url" not in argv else []),
        )  # fmt: skip
        assert code == 2 and message in out, (argv, out)
    code, out = await cli(
        "macro", "add", "--kind", "ACTUAL", "--value", "1", *common, "--source", "BLS",
        "--basis", "x", "--url", URL, "--news-id", "not-a-uuid",
    )  # fmt: skip
    assert code == 2
    code, out = await cli("--json", "macro", "series")
    assert json.loads(out) == {"series": ["us.cpi.yoy"]}
    code, out = await cli(
        "macro", "list", "--series", "us.cpi.yoy", "--as-of", "2026-01-01T00:00:00"
    )
    assert code == 2 and "time zone" in out
    code, out = await cli("--json", "macro", "list", "--series", "us.cpi.yoy")
    listed = json.loads(out)["releases"][0]
    assert listed["actual"] == "3.1" and listed["surprise"] is None
    assert listed["surprise_reason"] == "CONSENSUS_AFTER_RELEASE"


# ---- the doctor -----------------------------------------------------------------------------


async def test_the_gate_warns_with_nothing_recorded_and_passes_with_honest_values(
    factory: Factory, store: RawArtifactStore
) -> None:
    empty = await doctor(factory, store)
    assert empty["macro release values"].state is State.WARN
    await record(factory)
    await record(factory, **consensus())
    gate = (await doctor(factory, store))["macro release values"]
    assert gate.state is State.PASS, gate
    assert "2 value(s) in 1 series" in gate.detail


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        (
            "ALTER TABLE macro_release_values"
            " DROP CONSTRAINT ck_macro_release_values_consensus_is_a_persons;"
            " UPDATE macro_release_values SET origin = 'AI' WHERE kind = 'CONSENSUS'",
            "not written by a person",
        ),
        (
            "UPDATE macro_release_values SET observed_at = release_time - interval '1 minute'"
            " WHERE kind = 'ACTUAL'",
            "recorded before they were published",
        ),
        (
            "ALTER TABLE macro_release_values"
            " DROP CONSTRAINT ck_macro_release_values_official_value_says_where;"
            " UPDATE macro_release_values SET source_url = NULL WHERE kind = 'ACTUAL'",
            "say nowhere where they are published",
        ),
    ],
)
async def test_the_gate_fails_when_a_rule_is_broken_in_the_data(
    factory: Factory, store: RawArtifactStore, damage: str, message: str
) -> None:
    await record(factory)
    await record(factory, **consensus())
    for statement in damage.split(";"):
        await sql(factory, statement)
    gate = (await doctor(factory, store))["macro release values"]
    assert gate.state is State.FAIL and message in gate.detail, gate


async def test_the_gate_warns_about_mixed_units_and_values_with_no_audit(
    factory: Factory, store: RawArtifactStore
) -> None:
    await record(factory)
    await record(
        factory,
        kind="PREVIOUS",
        period="2026-08",
        release_period="2026-09",
        unit="BASIS_POINTS",
        value="290",
    )
    await sql(factory, "DELETE FROM audit_events WHERE operation = 'macro_value_recorded'")
    gate = (await doctor(factory, store))["macro release values"]
    assert gate.state is State.WARN
    assert "series that mix units" in gate.detail and "no audit event" in gate.detail


async def test_the_gate_fails_when_a_surprise_is_said_that_the_rules_forbid(
    factory: Factory, store: RawArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.news import doctor as module

    monkeypatch.setattr(module, "surprise", lambda actual, consensus: Surprise(Decimal("0"), None))
    gate = (await doctor(factory, store))["macro release values"]
    assert gate.state is State.FAIL and "did not give actual minus consensus" in gate.detail, gate


async def test_the_gate_fails_when_a_standardized_surprise_is_said_with_too_little_history(
    factory: Factory, store: RawArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.news import doctor as module

    monkeypatch.setattr(
        module,
        "standardized",
        lambda current, history: Standardized(Decimal("1"), None, len(history)),
    )
    gate = (await doctor(factory, store))["macro release values"]
    assert gate.state is State.FAIL and "too little history" in gate.detail, gate
