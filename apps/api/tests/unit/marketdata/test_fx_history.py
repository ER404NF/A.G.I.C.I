"""Recent forex candles: asked for once, kept in memory, joined to the live ones.

The pretend Tiingo answers in the form its documentation shows. No real token was ever used."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest

from tests.unit.marketdata.test_canonical_models import make_bar
from trading_platform.data_sources.providers.tiingo.fx_history import TiingoFxHistory
from trading_platform.marketdata import fx_history as fx
from trading_platform.marketdata.fx_history import FxHistory
from trading_platform.marketdata.session_memory import SessionMemory

PAIR = uuid.UUID(int=7)
WEDNESDAY = datetime(2026, 12, 16, 12, 0, 30, tzinfo=UTC)
SATURDAY = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
NS = 10**9


def row(at: datetime, close: str = "1.10", **changes: Any) -> dict[str, Any]:
    made = {
        "date": at.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "ticker": "eurusd",
        "open": 1.1,
        "high": 1.2,
        "low": 1.0,
        "close": float(close),
    }
    return made | changes


class Tiingo:
    def __init__(self, now: datetime = WEDNESDAY) -> None:
        self.now = now
        self.token: str | None = "secret-token"
        self.requests: list[httpx.Request] = []
        self.answer: Any = []
        self.status = 200
        self.headers: dict[str, str] = {}
        self.offline = False
        self.memory = SessionMemory()
        source = TiingoFxHistory(transport=httpx.MockTransport(self._reply))
        self.history = FxHistory(
            self.memory, source=source, token=lambda: self.token, clock=lambda: self.now
        )

    def _reply(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.offline:
            raise httpx.ConnectError("no route to secret place", request=request)
        return httpx.Response(self.status, json=self.answer, headers=self.headers)

    async def ask(self, timeframe: int = 60) -> fx.FxCandles:
        return await self.history.candles(PAIR, "EUR/USD", timeframe)

    def live(self, at: datetime, price: str, *, seen: datetime | None = None) -> None:
        start = int(at.timestamp()) * NS
        self.memory.put_bar(
            replace(
                make_bar(start),
                instrument_id=PAIR,
                provider_id="tiingo",
                feed_id="fx",
                open=Decimal(price),
                high=Decimal(price),
                low=Decimal(price),
                close=Decimal(price),
                last_observed_at_ns=int((seen or at).timestamp()) * NS,
            )
        )


def minutes(count: int, *, until: datetime = WEDNESDAY) -> list[dict[str, Any]]:
    last = until.replace(second=0)
    return [row(last - timedelta(minutes=n)) for n in reversed(range(count))]


async def test_the_request_is_the_documented_one_and_the_token_is_not_in_the_address() -> None:
    tiingo = Tiingo()
    tiingo.answer = minutes(3)
    got = await tiingo.ask()

    (request,) = tiingo.requests
    assert request.url.copy_with(query=None) == "https://api.tiingo.com/tiingo/fx/eurusd/prices"
    assert dict(request.url.params) == {"startDate": "2026-12-13", "resampleFreq": "1min"}
    assert request.headers["authorization"] == "Token secret-token"
    assert "secret-token" not in str(request.url)
    assert [bar.close for bar in got.bars] == [Decimal("1.1")] * 3
    assert got.notice is None and got.complete


@pytest.mark.parametrize(
    ("timeframe", "asked"),
    [(60, "1min"), (300, "5min"), (900, "15min"), (1800, "30min"), (3600, "1hour")]
    + [(14400, "1hour"), (86400, "1day")],
)
async def test_every_candle_size_of_the_chart(timeframe: int, asked: str) -> None:
    tiingo = Tiingo()
    start = WEDNESDAY.replace(hour=0, minute=0, second=0)
    tiingo.answer = [row(start - timedelta(days=1)), row(start)]
    got = await tiingo.ask(timeframe)
    assert tiingo.requests[0].url.params["resampleFreq"] == asked
    assert [bar.timeframe_seconds for bar in got.bars] == [timeframe] * 2


async def test_live_minutes_continue_the_history_without_a_gap_or_a_duplicate() -> None:
    tiingo = Tiingo()
    tiingo.answer = minutes(5)  # the newest, 12:00, was still forming when asked at 12:00:30
    await tiingo.ask()
    tiingo.live(WEDNESDAY.replace(minute=0, second=0), "1.25", seen=WEDNESDAY)
    tiingo.live(WEDNESDAY.replace(minute=1, second=0), "1.15")
    tiingo.live(WEDNESDAY - timedelta(minutes=2, seconds=30), "9")  # Tiingo saw all of this one
    tiingo.now = WEDNESDAY + timedelta(minutes=1)
    got = await tiingo.ask()

    starts = [bar.bar_start_ns for bar in got.bars]
    assert [b - a for a, b in zip(starts, starts[1:], strict=False)] == [60 * NS] * 5
    assert (got.bars[-2].high, got.bars[-2].close) == (Decimal("1.25"), Decimal("1.25"))
    assert got.bars[-1].close == Decimal("1.15")
    assert max(bar.high for bar in got.bars) < 9
    assert len(tiingo.requests) == 1  # what is in memory was used


async def test_live_minutes_widen_the_forming_hour_and_begin_the_next() -> None:
    tiingo = Tiingo(WEDNESDAY.replace(hour=11, minute=59))
    tiingo.answer = [row(tiingo.now.replace(minute=0, second=0))]
    await tiingo.ask(3600)
    for minute in (0, 1):
        tiingo.live(WEDNESDAY.replace(minute=minute, second=0), f"1.3{minute}")
    tiingo.live(WEDNESDAY.replace(hour=11, minute=59, second=0), "1.5", seen=WEDNESDAY)
    tiingo.now = WEDNESDAY + timedelta(minutes=1)
    got = await tiingo.ask(3600)
    assert [(bar.high, bar.close) for bar in got.bars] == [
        (Decimal("1.5"), Decimal("1.5")),
        (Decimal("1.31"), Decimal("1.31")),
    ]


async def test_minutes_nobody_watched_are_asked_for_and_joined() -> None:
    tiingo = Tiingo()
    tiingo.answer = minutes(2)
    await tiingo.ask()
    tiingo.now = WEDNESDAY + timedelta(minutes=30)  # the computer slept
    tiingo.answer = minutes(31, until=tiingo.now)
    got = await tiingo.ask()
    assert len(tiingo.requests) == 2 and len(got.bars) == 32
    assert tiingo.requests[1].url.params["startDate"] == "2026-12-15"  # only the newest part


async def test_a_quiet_market_does_not_use_up_the_plan() -> None:
    tiingo = Tiingo()
    tiingo.answer = minutes(2)
    for _ in range(12 * 60):  # half a day of a chart that asks every minute
        await tiingo.ask()
        tiingo.now += timedelta(minutes=1)
    assert len(tiingo.requests) < 40


async def test_many_charts_opened_at_once_make_one_request() -> None:
    tiingo = Tiingo()
    tiingo.answer = minutes(2)
    await asyncio.gather(*(tiingo.ask() for _ in range(8)))
    assert len(tiingo.requests) == 1


@pytest.mark.parametrize("status", [401, 403])
async def test_a_wrong_token_is_said_and_a_new_one_is_tried_at_once(status: int) -> None:
    tiingo = Tiingo()
    tiingo.status, tiingo.answer = status, {"detail": "secret-token is wrong"}
    for _ in range(3):
        assert (await tiingo.ask()).notice == fx.TOKEN_REJECTED
    assert len(tiingo.requests) == 1  # it does not keep knocking
    tiingo.token, tiingo.status, tiingo.answer = "other", 200, minutes(1)
    assert (await tiingo.ask()).notice is None


async def test_after_429_nothing_is_asked_for_any_pair_until_the_hour_is_over() -> None:
    tiingo = Tiingo()
    tiingo.status = 429
    assert (await tiingo.ask()).notice == fx.LIMIT_REACHED
    assert (await tiingo.ask(300)).notice == fx.LIMIT_REACHED
    tiingo.now = WEDNESDAY.replace(minute=59)
    assert (await tiingo.ask(900)).notice == fx.LIMIT_REACHED
    assert len(tiingo.requests) == 1
    tiingo.now, tiingo.status = WEDNESDAY.replace(hour=13), 200
    tiingo.answer = minutes(1, until=tiingo.now)
    assert (await tiingo.ask(1800)).notice is None


async def test_retry_after_is_obeyed() -> None:
    tiingo = Tiingo()
    tiingo.status, tiingo.headers = 429, {"Retry-After": "7200"}
    await tiingo.ask()
    tiingo.now = WEDNESDAY + timedelta(minutes=119)
    await tiingo.ask()
    assert len(tiingo.requests) == 1


async def test_the_app_stops_before_the_plan_does() -> None:
    tiingo = Tiingo()
    tiingo.answer = minutes(1)
    for number in range(60):
        await tiingo.history.candles(uuid.UUID(int=number), "EUR/USD", 60)
    assert len(tiingo.requests) == fx.HOURLY_REQUESTS < 50


async def test_no_internet_is_said_and_what_is_in_memory_stays() -> None:
    tiingo = Tiingo()
    tiingo.offline = True
    got = await tiingo.ask()
    assert got.notice == fx.NO_CONNECTION and got.bars == []

    tiingo.offline, tiingo.answer = False, minutes(2)
    tiingo.now += timedelta(seconds=20)
    await tiingo.ask()
    tiingo.offline = True
    tiingo.now += timedelta(minutes=30)
    got = await tiingo.ask()
    assert got.notice == fx.NO_CONNECTION and len(got.bars) == 2 and not got.complete


async def test_a_closed_market_shows_its_last_candles_and_says_so() -> None:
    tiingo = Tiingo(SATURDAY)
    tiingo.answer = minutes(3, until=datetime(2026, 12, 18, 21, 59, tzinfo=UTC))
    for _ in range(5):
        got = await tiingo.ask()
        assert got.notice == fx.MARKET_CLOSED and len(got.bars) == 3
        tiingo.now += timedelta(hours=1)
    assert len(tiingo.requests) == 1


@pytest.mark.parametrize(
    ("moment", "is_open"),
    [
        (datetime(2026, 12, 18, 21, 59, tzinfo=UTC), True),  # Friday 16:59 in New York
        (datetime(2026, 12, 18, 22, 0, tzinfo=UTC), False),
        (datetime(2026, 12, 21, 0, 59, tzinfo=UTC), False),  # Sunday 19:59
        (datetime(2026, 12, 21, 1, 0, tzinfo=UTC), True),
    ],
)
def test_opening_hours(moment: datetime, is_open: bool) -> None:
    assert fx.market_open(moment) is is_open


async def test_rows_that_are_not_sound_are_left_out_not_repaired() -> None:
    tiingo = Tiingo()
    at = WEDNESDAY.replace(second=0)
    tiingo.answer = [
        row(at, ticker="gbpusd"),
        row(at, high=0.5),
        row(at, low=-1),
        row(at, open=None),
        row(at + timedelta(hours=1)),  # not begun yet
        {"date": "yesterday"},
        "text",
        row(at - timedelta(minutes=1)),
    ]
    assert len((await tiingo.ask()).bars) == 1


@pytest.mark.parametrize("answer", [{"detail": "x"}, ["x"], "x"])
async def test_an_answer_of_another_kind_is_an_error_not_an_empty_chart(answer: Any) -> None:
    tiingo = Tiingo()
    tiingo.answer = answer
    assert (await tiingo.ask()).notice == fx.SOURCE_ERROR


async def test_an_answer_that_stops_days_ago_is_continued() -> None:
    tiingo = Tiingo()
    old = WEDNESDAY.replace(minute=0, second=0) - timedelta(days=20)
    pages = [[row(old)], [row(old), row(WEDNESDAY.replace(minute=0, second=0))]]
    tiingo.history._source = TiingoFxHistory(
        transport=httpx.MockTransport(
            lambda request: (
                tiingo.requests.append(request) or httpx.Response(200, json=pages.pop(0))
            )
        )
    )
    assert len((await tiingo.ask(3600)).bars) == 2
    assert len(tiingo.requests) == 2


async def test_an_answer_that_arrives_after_the_session_ended_is_not_kept() -> None:
    tiingo = Tiingo()

    def reply(_request: httpx.Request) -> httpx.Response:
        tiingo.memory.clear()
        return httpx.Response(200, json=minutes(2))

    tiingo.history._source = TiingoFxHistory(transport=httpx.MockTransport(reply))
    await tiingo.ask()
    assert tiingo.memory.history(PAIR, 60) is None


async def test_the_memory_for_histories_is_bounded() -> None:
    tiingo = Tiingo()
    tiingo.answer = minutes(1)
    for number in range(20):
        await tiingo.history.candles(uuid.UUID(int=number), "EUR/USD", 60)
    kept = [n for n in range(20) if tiingo.memory.history(uuid.UUID(int=n), 60)]
    assert kept == list(range(8, 20))
