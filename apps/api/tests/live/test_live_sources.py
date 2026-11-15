"""LIVE source smoke tests (M3 test 129) - deliberately separate from the unit suite.

These make REAL network requests to the official sources, so they never run by default:

    RUN_LIVE_SOURCE_TESTS=1 uv run pytest -m live_source tests/live -q

Without the variable every test here is skipped, and the normal suite never needs a network.
They only fetch and validate (no database, nothing stored); the SEC test additionally needs
SEC_USER_AGENT_APP_NAME and SEC_USER_AGENT_CONTACT_EMAIL. Failures here mean a source changed
its URL/format or blocked the request - exactly what to learn BEFORE a refresh, and the reason
`last_verified` in config/instrument_master.yaml starts as "not verified".
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from trading_platform.core.config import sec_user_agent
from trading_platform.data_sources.directory_fetch import HttpDirectoryFetcher
from trading_platform.instruments.config import load_instrument_master_config
from trading_platform.instruments.master_service import check_source

pytestmark = [
    pytest.mark.live_source,
    pytest.mark.skipif(
        os.environ.get("RUN_LIVE_SOURCE_TESTS") != "1",
        reason="live source tests need RUN_LIVE_SOURCE_TESTS=1 (they use the network)",
    ),
]

CONFIG = load_instrument_master_config(
    Path(__file__).resolve().parents[4] / "config" / "instrument_master.yaml"
)


async def _check(source_id: str, user_agent: str | None = None) -> dict[str, object]:
    async with HttpDirectoryFetcher(
        allowed_hosts=CONFIG.allowed_hosts(), user_agent="TradingResearchPlatform/0.1"
    ) as fetcher:
        return await check_source(
            fetcher, CONFIG, source_id, now=datetime.now(UTC), user_agent=user_agent
        )


@pytest.mark.parametrize("source_id", ["nasdaq_listed", "nasdaq_other_listed"])
async def test_nasdaq_trader_directories_are_reachable_and_parse(source_id: str) -> None:
    report = await _check(source_id)
    assert report["ok"] is True, report
    assert isinstance(report["records"], int) and report["records"] > 1000


async def test_sec_company_tickers_is_reachable_and_parses() -> None:
    agent = sec_user_agent()
    if agent is None:
        pytest.skip("SEC_USER_AGENT_APP_NAME / SEC_USER_AGENT_CONTACT_EMAIL not configured")
    report = await _check("sec_company_tickers_exchange", agent)
    assert report["ok"] is True, report
    assert isinstance(report["records"], int) and report["records"] > 1000
