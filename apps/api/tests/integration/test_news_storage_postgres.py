"""The News storage setting: old articles are SHOWN short; the stored text never changes."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.integration.conftest import Factory
from tests.integration.test_news_api_postgres import CONFIG, add_sources, put
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.api.dependencies import get_clock, get_db
from trading_platform.api.routes.news import get_news_config
from trading_platform.core.clock import FrozenClock
from trading_platform.db.models.user import User
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news.models import NewsItem

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
LONG = "First sentence here. Second sentence follows. A third one that would be cut away."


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
    app.dependency_overrides[get_news_config] = lambda: CONFIG
    app.dependency_overrides[get_clock] = lambda: FrozenClock(NOW)
    client = TestClient(app)
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})
    client.headers["X-CSRF-Token"] = client.cookies["trading_csrf"]
    return client


def _stamp(days: float) -> str:
    return (NOW - timedelta(days=days)).strftime("%a, %d %b %Y %H:%M:%S GMT")


async def _seed(factory: Factory, store: RawArtifactStore, api: TestClient) -> None:
    # the setting row points at the owner, so the owner must exist in the database
    owner = api.get("/api/v1/auth/me").json()
    async with factory() as session:
        session.add(User(id=owner["id"], email=owner["email"], password_hash="x", updated_at=NOW))
        await session.commit()
    await add_sources(factory)
    await put(
        factory,
        store,
        "paper",
        "Old",
        at=NOW - timedelta(days=5),
        published=_stamp(5),
        summary=LONG,
    )
    await put(
        factory,
        store,
        "paper",
        "Fresh",
        at=NOW - timedelta(hours=1),
        published=_stamp(0.04),
        summary=LONG,
    )


def _by_title(api: TestClient) -> dict[str, dict]:  # type: ignore[type-arg]
    items = api.get("/api/v1/news").json()["items"]
    return {item["title"]: item for item in items}


async def test_by_default_articles_older_than_two_days_are_shown_short(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await _seed(factory, store, api)
    items = _by_title(api)
    assert items["Old"]["display_summary"] == "First sentence here. Second sentence follows."
    assert items["Old"]["summary_shortened"] is True
    assert items["Old"]["summary"] == LONG  # the stored text is untouched
    assert (
        items["Fresh"]["display_summary"] == LONG and items["Fresh"]["summary_shortened"] is False
    )
    status = api.get("/api/v1/news/storage").json()
    assert (status["shrink_after_days"], status["articles"], status["shown_short"]) == (2, 2, 1)
    assert status["choices"] == [1, 2, 7, 30, 90, 365]


async def test_changing_the_setting_brings_the_full_text_back(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await _seed(factory, store, api)
    never = api.put("/api/v1/news/storage", json={"shrink_after_days": None})
    assert never.status_code == 200 and never.json()["shown_short"] == 0
    assert _by_title(api)["Old"]["display_summary"] == LONG
    week = api.put("/api/v1/news/storage", json={"shrink_after_days": 7})
    assert week.json()["shrink_after_days"] == 7
    assert _by_title(api)["Old"]["summary_shortened"] is False  # five days old, under a week
    one = api.put("/api/v1/news/storage", json={"shrink_after_days": 1})
    assert one.json()["shown_short"] == 1
    assert api.get("/api/v1/news/storage").json()["shrink_after_days"] == 1  # it is remembered


async def test_nothing_stored_is_changed_by_the_setting(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await _seed(factory, store, api)
    api.put("/api/v1/news/storage", json={"shrink_after_days": 1})
    _by_title(api)
    async with factory() as session:
        stored = (await session.execute(select(NewsItem.summary))).scalars().all()
    assert stored == [LONG, LONG]


async def test_the_setting_is_validated_and_needs_csrf_and_the_owner(api: TestClient) -> None:
    for bad in (0, -1, 366):
        assert api.put("/api/v1/news/storage", json={"shrink_after_days": bad}).status_code == 422
    assert api.put("/api/v1/news/storage", json={}).status_code == 422
    no_csrf = TestClient(api.app)
    assert no_csrf.get("/api/v1/news/storage").status_code == 401
    no_csrf.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})
    assert no_csrf.put("/api/v1/news/storage", json={"shrink_after_days": 3}).status_code == 403
