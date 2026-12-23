"""Why the installed app downloads no instrument list (ADR-0103)."""

from __future__ import annotations

import json
import socket
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from trading_platform.core.config import get_settings
from trading_platform.data_sources.directory_fetch import HttpDirectoryFetcher
from trading_platform.instruments.config import load_instrument_master_config
from trading_platform.instruments.master_service import refresh_sources
from trading_platform.instruments.models import Instrument, InstrumentSearchDocument
from trading_platform.instruments.sources.base import SnapshotStore
from trading_platform.meta.instrument_refresh import NothingLoaded, refresh_instrument_list

NOW = datetime(2026, 12, 23, tzinfo=UTC)
SEC = "sec_company_tickers_exchange"
CONFIG = load_instrument_master_config(
    Path(__file__).resolve().parents[4] / "config" / "instrument_master.yaml"
)


async def test_the_sec_list_alone_adds_no_name_to_find(factory: Factory, tmp_path: Path) -> None:
    rows = [[n, f"Company {n}", f"T{n:03d}", "Nasdaq"] for n in range(1, 60)]
    body = json.dumps({"fields": ["cik", "name", "ticker", "exchange"], "data": rows}).encode()
    fetcher = HttpDirectoryFetcher(
        allowed_hosts=CONFIG.allowed_hosts(),
        user_agent="t",
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, content=body)),
    )
    agents = {SEC: "App contact@example.com"}
    done = await refresh_sources(
        factory, SnapshotStore(tmp_path), fetcher, CONFIG, [SEC], now=NOW, user_agents=agents
    )
    assert done[0].status == "OK" and done[0].result is not None, done[0].detail
    assert done[0].result.record_count == len(rows) and done[0].result.applied
    async with factory() as session:
        for table in (Instrument, InstrumentSearchDocument):
            assert await session.scalar(select(func.count()).select_from(table)) == 0


async def test_the_installed_app_asks_no_site_for_a_list(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    asked: list[Any] = []

    def lookup(host: Any, *_args: Any, **_kwargs: Any) -> Any:
        asked.append(host)
        raise OSError("no network in tests")

    for name, value in {
        "DESKTOP_MODE": "true",
        "APP_HOST": "127.0.0.1",
        "APP_FRONTEND_ORIGIN": "http://127.0.0.1:8000",
        "APP_PORT": "8000",
        "DESKTOP_WEB_ROOT": str(tmp_path),
        "SEC_USER_AGENT_APP_NAME": "AGICI",
        "SEC_USER_AGENT_CONTACT_EMAIL": "me@example.com",
    }.items():
        monkeypatch.setenv(name, value)
    (tmp_path / "index.html").write_text("x", "utf-8")
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    get_settings.cache_clear()
    try:
        assert get_settings().desktop_mode
        with pytest.raises(NothingLoaded, match="built-in"):
            await refresh_instrument_list(None)  # type: ignore[arg-type]
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
    assert asked == []
