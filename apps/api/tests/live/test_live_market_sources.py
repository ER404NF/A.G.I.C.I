"""LIVE market-data smoke tests (M4.143) - never run by default:

    RUN_LIVE_MARKET_SOURCE_TESTS=1 uv run pytest -m live_market_sources tests/live -q

Alpaca additionally needs ALPACA_API_KEY_ID / ALPACA_API_SECRET_KEY (paper keys, OWNER-ACTIONS 2),
read from the environment or the repository ``.env``. The tests only fetch/stream and validate;
nothing is stored and no order endpoint is ever contacted.

STATUS: Coinbase's adapters were run against the real exchange (2026-10-09, 2026-11-03). Alpaca's
REST adapter and WebSocket transport are built (CLOSEOUT 04-01) from Alpaca's documentation and
tested against recorded-shape fixtures and a scripted socket, but they have NEVER been run against
the real service: without keys the four Alpaca tests below skip and say why, they never pass
vacuously. They are the checks to run, and to record, once the keys exist.
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from trading_platform.core.config import provider_credentials_present, read_provider_credentials

pytestmark = [
    pytest.mark.live_market_sources,
    pytest.mark.skipif(
        os.environ.get("RUN_LIVE_MARKET_SOURCE_TESTS") != "1",
        reason="live market tests need RUN_LIVE_MARKET_SOURCE_TESTS=1 (they use the network)",
    ),
]

ALPACA_NAMES = ("ALPACA_API_KEY_ID", "ALPACA_API_SECRET_KEY")
ALPACA_TEST_STREAM = "wss://stream.data.alpaca.markets/v2/test"  # documented always-on test stream
ALPACA_TEST_SYMBOL = "FAKEPACA"  # the documented symbol that stream serves


@pytest.fixture
def alpaca_keys() -> tuple[str, str]:
    if not all(provider_credentials_present(ALPACA_NAMES).values()):
        pytest.skip("Alpaca keys are not configured (ALPACA_API_KEY_ID / ALPACA_API_SECRET_KEY)")
    found = read_provider_credentials(ALPACA_NAMES)
    return (
        found["ALPACA_API_KEY_ID"].get_secret_value(),
        found["ALPACA_API_SECRET_KEY"].get_secret_value(),
    )


async def test_alpaca_rest_health_and_daily_bars_for_aapl(alpaca_keys: tuple[str, str]) -> None:
    """The documented `GET /v2/stocks/bars` answers for the Basic plan's IEX feed: the keys work,
    the response parses into canonical bars, and the bars obey the OHLC invariants (the adapter
    rejects any that do not, which would show in the warnings)."""

    from trading_platform.marketdata.enums import MarketDataQuality
    from trading_platform.marketdata.models import NS_PER_SECOND
    from trading_platform.marketdata.providers.alpaca_rest import AlpacaMarketDataProvider
    from trading_platform.marketdata.providers.contracts import BarFetchRequest

    provider = AlpacaMarketDataProvider(*alpaca_keys)
    try:
        health = await provider.health()
        assert health.ok, f"health check failed: {health.detail}"
        # a finished week, well outside the Basic plan's withheld latest 15 minutes
        end = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        start = end - timedelta(days=14)
        result = await provider.fetch_bars(
            BarFetchRequest(
                instrument_id=uuid.uuid4(),
                provider_symbol="AAPL",
                timeframe_seconds=86_400,
                start_ns=int(start.timestamp()) * NS_PER_SECOND,
                end_ns=int(end.timestamp()) * NS_PER_SECOND,
            )
        )
    finally:
        await provider.aclose()
    assert len(result.bars) >= 3, f"expected a few daily bars in 14 days, got {len(result.bars)}"
    assert [b.bar_start_ns for b in result.bars] == sorted(b.bar_start_ns for b in result.bars)
    assert {b.provider_id for b in result.bars} == {"alpaca"}
    assert {b.feed_id for b in result.bars} == {"iex"}
    assert {b.quality for b in result.bars} == {MarketDataQuality.FREE_EXCHANGE_LIMITED}
    assert not any("rejected" in warning for warning in result.warnings), result.warnings
    first = result.bars[0]
    print(  # recorded in the evidence file by whoever runs this
        "alpaca daily bar",
        datetime.fromtimestamp(first.bar_start_ns / NS_PER_SECOND, UTC).isoformat(),
        first.open,
        first.high,
        first.low,
        first.close,
        first.volume,
        "warnings:",
        list(result.warnings),
    )


async def test_alpaca_calendar_answers_for_a_recent_range(alpaca_keys: tuple[str, str]) -> None:
    """`GET /v2/calendar` on the Trading API host answers for plain dates, every returned day lies
    inside the range asked for (the check that the dates mean what the client assumes), and the
    answer parses into sessions with nothing unreadable."""

    from datetime import date

    from trading_platform.marketdata.calendar import parse_alpaca_calendar
    from trading_platform.marketdata.providers.alpaca_calendar import AlpacaCalendarClient

    end = datetime.now(UTC).date()
    start = end - timedelta(days=14)
    client = AlpacaCalendarClient(*alpaca_keys)
    try:
        body = await client.fetch(start, end)
    finally:
        await client.aclose()
    parsed = parse_alpaca_calendar(body)
    assert parsed.unparsable == 0, [w.message for w in parsed.warnings]
    days = {row.session_date for row in parsed.records}
    assert len(days) >= 5, f"expected a few trading days in 14 calendar days, got {sorted(days)}"
    assert all(start <= day <= end for day in days), sorted(days)
    assert all(isinstance(day, date) for day in days)
    sample = min(parsed.records, key=lambda row: (row.session_date, row.open_at))
    print(  # recorded in the evidence file by whoever runs this
        "alpaca calendar",
        len(days),
        "days;",
        sample.session_date,
        sample.session_kind.value,
        sample.open_at.isoformat(),
        sample.close_at.isoformat(),
    )


async def test_alpaca_corporate_actions_answer_and_parse_for_a_known_split(
    alpaca_keys: tuple[str, str],
) -> None:
    """`GET /v1/corporate-actions` answers on the Basic plan (the documentation names no plan
    restriction), pages end, and the answer for Apple's 4-for-1 split of 2020-08-31 parses with no
    unreadable item, the documented type key and the documented rates and dates."""

    from datetime import date
    from decimal import Decimal

    from trading_platform.marketdata.corporate_actions import (
        CorporateActionType,
        parse_alpaca_corporate_actions,
    )
    from trading_platform.marketdata.providers.alpaca_corporate_actions import (
        AlpacaCorporateActionsClient,
    )

    client = AlpacaCorporateActionsClient(*alpaca_keys)
    try:
        body = await client.fetch_page(
            ["AAPL"], date(2020, 8, 1), date(2020, 9, 30), types=["forward_split"]
        )
    finally:
        await client.aclose()
    parsed = parse_alpaca_corporate_actions(body)
    assert parsed.unparsable == 0 and not parsed.unknown_types, parsed.warnings
    splits = [a for a in parsed.actions if a.action_type is CorporateActionType.FORWARD_SPLIT]
    assert splits, "the 2020-08-31 AAPL split was not returned"
    apple = splits[0]
    assert apple.symbol == "AAPL" and apple.ex_date == date(2020, 8, 31)
    assert apple.split_ratio == Decimal(4)
    print("alpaca corporate action", apple.provider_action_id, apple.ex_date, apple.split_ratio)


async def test_alpaca_ws_login_on_the_iex_feed(alpaca_keys: tuple[str, str]) -> None:
    """Connect to the real Basic-plan feed and authenticate by message. A 406 (connection limit)
    means another connection of ours is still open: the Basic plan allows one."""

    from trading_platform.marketdata.providers.alpaca_ws_transport import AlpacaWsTransport

    transport = AlpacaWsTransport(*alpaca_keys)
    try:
        await asyncio.wait_for(transport.connect(), timeout=20)
    finally:
        await transport.close()


async def test_alpaca_ws_test_stream_delivers_data_that_parses(
    alpaca_keys: tuple[str, str],
) -> None:
    """The documented test stream is always on, so (unlike the IEX feed outside market hours) it
    must deliver: every data message that arrives must parse without a schema error."""

    from trading_platform.marketdata.providers.alpaca_ws_transport import AlpacaWsTransport
    from trading_platform.marketdata.providers.messages import parse_alpaca_message

    transport = AlpacaWsTransport(
        *alpaca_keys, url=ALPACA_TEST_STREAM, channels=("trades", "quotes", "bars")
    )
    parsed = 0
    seen_kinds: set[str] = set()
    try:
        await asyncio.wait_for(transport.connect(), timeout=20)
        await transport.subscribe(frozenset({ALPACA_TEST_SYMBOL}))
        deadline = time.monotonic() + 30
        stream = transport.messages().__aiter__()
        while time.monotonic() < deadline and parsed < 3:
            try:
                batch = await asyncio.wait_for(stream.__anext__(), timeout=10)
            except TimeoutError:
                continue
            for message in batch:
                if parse_alpaca_message(message) is not None:  # raises on a schema problem
                    parsed += 1
                    seen_kinds.add(str(message.get("T")))
    finally:
        await transport.close()
    assert parsed > 0, "no parseable data message arrived from the always-on test stream in 30 s"
    print("alpaca test stream message kinds:", sorted(seen_kinds))


async def test_coinbase_ws_btc_usd_delivers_real_parsed_events() -> None:
    """Connects to the real public feed for a few seconds: at least one real trade or quote
    must arrive and parse cleanly (no parser errors), proving the transport, the subscribe
    message and the normalizer's assumed Coinbase message shape all match the real exchange."""

    from trading_platform.marketdata.live_manager import LiveManager
    from trading_platform.marketdata.providers.coinbase_ws_transport import CoinbaseWsTransport
    from trading_platform.marketdata.providers.messages import CoinbaseNormalizer
    from trading_platform.marketdata.subscriptions import StreamPriority, SubscriptionBudget

    class _Sink:
        def on_events(self, received: list[object]) -> None:
            pass  # counts are read off manager.status below; no instrument is mapped here

        def on_gap(self, gap: object) -> None:
            pass

        def on_state(self, state: object) -> None:
            pass

    budget = SubscriptionBudget()
    budget.want("BTC-USD", StreamPriority.ACTIVE_CHART)
    manager = LiveManager(
        transport_factory=CoinbaseWsTransport,
        normalizer=CoinbaseNormalizer(lambda symbol: None, clock_ns=time.time_ns),
        budget=budget,
        sink=_Sink(),
        clock_ns=time.time_ns,
    )
    run_task = asyncio.ensure_future(manager.run())
    await asyncio.sleep(8)
    manager.stop()
    try:
        await asyncio.wait_for(asyncio.shield(run_task), timeout=10)
    except (TimeoutError, asyncio.CancelledError):
        pass
    assert manager.status.messages > 0, "no message at all arrived from the real feed"
    assert manager.status.quarantined == 0, "a real message failed schema validation"
