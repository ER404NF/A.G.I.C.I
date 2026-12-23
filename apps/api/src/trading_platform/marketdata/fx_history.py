"""The currency chart: recent candles asked for once, then carried on by the live ones.

Everything stays in ``SessionMemory``. The first chart of a pair asks Tiingo for a recent stretch;
later charts use what is in memory. Tiingo is asked again only for minutes nobody was watching, so
the free plan's 50 requests an hour last. Nothing here is given to wallets, AI traders or the
assistant: only the chart's service holds this object.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from trading_platform.core.config import read_provider_credentials
from trading_platform.data_sources.providers.tiingo.fx_history import TiingoFxHistory
from trading_platform.marketdata.aggregation import bucket_start_ns
from trading_platform.marketdata.enums import AggregationOrigin, MarketDataQuality
from trading_platform.marketdata.models import NS_PER_SECOND, MarketBar
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory
from trading_platform.marketdata.session_memory import SESSION_MEMORY, History, SessionMemory
from trading_platform.marketdata.settlement import settlement_state

# How far back the first request goes, in days, for each candle size: what fits in one answer of
# the chart's route (5000 candles), so that nothing is cut off. 4-hour candles are made here
# from the 1-hour ones: Tiingo does not say where its own begin.
HISTORY_DAYS = {60: 3, 300: 21, 900: 63, 1800: 126, 3600: 270, 86400: 1825}
FOUR_HOURS = 14400
DAY = 86400
TIMEFRAMES = frozenset({*HISTORY_DAYS, FOUR_HOURS})

HOURLY_REQUESTS = 45  # of the free plan's 50: the same token may be in use elsewhere
DAILY_REQUESTS = 900  # of its 1000
HOLE_NS = 3 * 60 * NS_PER_SECOND  # this long without a live candle: ask for what was missed
DAILY_REFRESH_NS = 15 * 60 * NS_PER_SECOND
FIRST_WAIT_S, LONGEST_WAIT_S = 60.0, 1800.0
RETRY_S = {
    ProviderErrorCategory.AUTH: 300.0,
    ProviderErrorCategory.ENTITLEMENT: 300.0,
    ProviderErrorCategory.TRANSIENT: 15.0,
}
OTHER_RETRY_S = 120.0

NEW_YORK = ZoneInfo("America/New_York")
_OPENS, _CLOSES = time(20), time(17)  # Sunday and Friday, from Tiingo's forex documentation


@dataclass(frozen=True)
class Notice:
    """Something the person looking at the chart should know. ``message`` is safe to show."""

    code: str
    message: str


TOKEN_REJECTED = Notice(
    "TOKEN_REJECTED",
    "Tiingo did not accept your token for currency prices. Check it on the setup page.",
)
LIMIT_REACHED = Notice(
    "LIMIT_REACHED",
    "The request limit of your Tiingo plan is reached. Older candles load again after a while.",
)
NO_CONNECTION = Notice("NO_CONNECTION", "Tiingo cannot be reached. Check your internet connection.")
SOURCE_ERROR = Notice(
    "SOURCE_ERROR", "Tiingo gave an answer this app could not use. It will try again."
)
MARKET_CLOSED = Notice(
    "MARKET_CLOSED",
    "The currency market is closed for the weekend. It opens on Sunday evening, New York time.",
)
NO_CANDLES = Notice("NO_CANDLES", "Tiingo has no candles for this currency pair right now.")


def market_open(moment: datetime) -> bool:
    local = moment.astimezone(NEW_YORK)
    day, clock = local.weekday(), local.time()
    if day == 4:
        return clock < _CLOSES
    if day == 6:
        return clock >= _OPENS
    return day < 4


class RequestBudget:
    """Counts this process's own requests, and holds everything back once Tiingo says stop."""

    def __init__(self, clock: Callable[[], datetime]) -> None:
        self._clock = clock
        self._sent: deque[datetime] = deque()
        self._stopped_until: datetime | None = None

    def take(self) -> None:
        now = self._clock()
        while self._sent and now - self._sent[0] >= timedelta(days=1):
            self._sent.popleft()
        hour = sum(1 for sent in self._sent if now - sent < timedelta(hours=1))
        stopped = self._stopped_until is not None and now < self._stopped_until
        if stopped or hour >= HOURLY_REQUESTS or len(self._sent) >= DAILY_REQUESTS:
            raise ProviderError("tiingo", ProviderErrorCategory.RATE_LIMIT, "held back here")
        self._sent.append(now)

    def stop(self, retry_after: float | None) -> None:
        """After a 429: as long as it asks, else until the next full hour ("reset every hour")."""

        now = self._clock()
        if self._stopped_until is not None and now < self._stopped_until:
            return
        if retry_after is not None and retry_after > 0:
            self._stopped_until = now + timedelta(seconds=min(retry_after, 86_400))
        else:
            self._stopped_until = now.replace(minute=0, second=0, microsecond=0) + timedelta(
                hours=1
            )


@dataclass
class _Failure:
    notice: Notice
    until: datetime
    token: str


@dataclass(frozen=True)
class FxCandles:
    bars: list[MarketBar]
    notice: Notice | None
    complete: bool


def _token() -> str | None:
    found = read_provider_credentials(("TIINGO_API_KEY",)).get("TIINGO_API_KEY")
    return found.get_secret_value() if found is not None else None


def _notice_for(error: ProviderError) -> Notice:
    match error.category:
        case ProviderErrorCategory.AUTH | ProviderErrorCategory.ENTITLEMENT:
            return TOKEN_REJECTED
        case ProviderErrorCategory.RATE_LIMIT:
            return LIMIT_REACHED
        case ProviderErrorCategory.TRANSIENT if error.http_status is None:
            return NO_CONNECTION
        case ProviderErrorCategory.NOT_FOUND:
            return NO_CANDLES
        case _:
            return SOURCE_ERROR


def _merge(first: MarketBar, later: MarketBar, *, close: bool) -> MarketBar:
    return replace(
        first,
        high=max(first.high, later.high),
        low=min(first.low, later.low),
        close=later.close if close else first.close,
        quality=MarketDataQuality.DERIVED_LOCAL,
        aggregation_origin=AggregationOrigin.DERIVED_LOCAL,
        revision=first.revision + 1,
        last_observed_at_ns=max(first.last_observed_at_ns, later.last_observed_at_ns),
    )


def _bucketed(bar: MarketBar, timeframe: int, now_ns: int) -> MarketBar:
    start = bucket_start_ns(bar.bar_start_ns, timeframe)
    end = start + timeframe * NS_PER_SECOND
    return replace(
        bar,
        timeframe_seconds=timeframe,
        bar_start_ns=start,
        bar_end_ns=end,
        settlement_state=settlement_state(end, now_ns),
        quality=MarketDataQuality.DERIVED_LOCAL,
        aggregation_origin=AggregationOrigin.DERIVED_LOCAL,
    )


def join(
    history: Sequence[MarketBar],
    live: Sequence[MarketBar],
    timeframe: int,
    *,
    fetched_ns: int,
    now_ns: int,
) -> list[MarketBar]:
    """Tiingo's candles, then the live minutes after them, one candle per start time.

    The newest candle Tiingo gave was still forming, so the live minutes inside it widen it. A live
    minute older than that is dropped: Tiingo saw all of it and we may have joined halfway."""

    out = list(history)
    # Tiingo's day may not begin at midnight UTC, so live minutes are not put into its days
    if timeframe == DAY:
        return out
    for minute in live:
        bar = minute if timeframe == 60 else _bucketed(minute, timeframe, now_ns)
        last = out[-1] if out else None
        if last is None or bar.bar_start_ns > last.bar_start_ns:
            out.append(bar)
        elif bar.bar_start_ns == last.bar_start_ns:
            newer = minute.last_observed_at_ns >= fetched_ns or len(out) > len(history)
            out[-1] = _merge(last, bar, close=newer)
    return out


def _four_hours(hours: Sequence[MarketBar], now_ns: int) -> list[MarketBar]:
    out: list[MarketBar] = []
    for hour in hours:
        bar = _bucketed(hour, FOUR_HOURS, now_ns)
        if out and out[-1].bar_start_ns == bar.bar_start_ns:
            out[-1] = _merge(out[-1], bar, close=True)
        else:
            out.append(bar)
    return out


def missed(live: Sequence[MarketBar], since_ns: int, now_ns: int) -> bool:
    """Were there minutes after ``since_ns`` that no live candle covers?"""

    seen = since_ns
    for bar in live:
        if bar.bar_end_ns <= seen:
            continue
        if bar.bar_start_ns - seen > HOLE_NS:
            return True
        seen = bar.bar_end_ns
    return now_ns - seen > HOLE_NS


class FxHistory:
    def __init__(
        self,
        memory: SessionMemory,
        *,
        source: TiingoFxHistory | None = None,
        token: Callable[[], str | None] = _token,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.memory = memory
        self._source = source or TiingoFxHistory()
        self._token = token
        self._clock = clock
        self._budget = RequestBudget(clock)
        self._failures: dict[tuple[uuid.UUID, int], _Failure] = {}
        self._locks: dict[tuple[uuid.UUID, int], asyncio.Lock] = {}

    async def candles(self, instrument_id: uuid.UUID, symbol: str, timeframe: int) -> FxCandles:
        """Everything known for one chart, newest last. Never raises for a Tiingo failure."""

        base = 3600 if timeframe == FOUR_HOURS else timeframe
        key = (instrument_id, base)
        async with self._locks.setdefault(key, asyncio.Lock()):  # one request for many charts
            notice = await self._refresh(key, symbol)
        now = self._clock()
        now_ns = int(now.timestamp()) * NS_PER_SECOND
        history = self.memory.history(instrument_id, base)
        live = self.memory.bars(instrument_id, 0, now_ns + 60 * NS_PER_SECOND)
        bars = join(
            history.bars if history else [],
            live,
            base,
            fetched_ns=history.fetched_ns if history else 0,
            now_ns=now_ns,
        )
        if timeframe == FOUR_HOURS:
            bars = _four_hours(bars, now_ns)
        quiet = not live or now_ns - live[-1].bar_end_ns > HOLE_NS
        if notice is None and not market_open(now) and quiet:
            notice = MARKET_CLOSED
        if notice is None and not bars:
            notice = NO_CANDLES
        whole = history is not None and not self._due(history, live, base, now)
        return FxCandles(bars, notice, complete=whole)

    def _due(self, history: History, live: Sequence[MarketBar], base: int, now: datetime) -> bool:
        now_ns = int(now.timestamp()) * NS_PER_SECOND
        fetched = datetime.fromtimestamp(history.fetched_ns / NS_PER_SECOND, UTC)
        if not market_open(now) and not market_open(fetched):
            return False  # nothing has happened since
        if base == DAY:
            return now_ns - history.fetched_ns > DAILY_REFRESH_NS
        return missed(live, history.fetched_ns, now_ns)

    async def _refresh(self, key: tuple[uuid.UUID, int], symbol: str) -> Notice | None:
        instrument_id, base = key
        now = self._clock()
        history = self.memory.history(instrument_id, base)
        if history is not None:
            live = self.memory.bars(instrument_id, 0, 2**63 - 1)
            waited = now.timestamp() - history.fetched_ns / NS_PER_SECOND
            if not self._due(history, live, base, now):
                return None
            if waited < history.wait_seconds:
                return None
        token = self._token()
        if token is None:
            return TOKEN_REJECTED
        failed = self._failures.get(key)
        if failed is not None and now < failed.until and failed.token == token:
            return failed.notice
        session = self.memory.session
        start = now.date() - timedelta(days=HISTORY_DAYS[base])
        if history is not None and history.bars:
            newest = history.bars[-1].bar_start_ns // NS_PER_SECOND
            # a day early: which day a time belongs to at Tiingo is not documented
            start = datetime.fromtimestamp(newest, UTC).date() - timedelta(days=1)
        try:
            fetched = await self._source.fetch(
                token,
                instrument_id=instrument_id,
                symbol=symbol,
                timeframe_seconds=base,
                start=start,
                now=now,
                may_request=self._budget.take,
            )
        except ProviderError as error:
            if error.category is ProviderErrorCategory.RATE_LIMIT and error.http_status == 429:
                self._budget.stop(error.retry_after_seconds)
            notice = _notice_for(error)
            wait = RETRY_S.get(error.category, OTHER_RETRY_S)
            self._failures[key] = _Failure(notice, now + timedelta(seconds=wait), token)
            return notice
        self._failures.pop(key, None)
        merged = {bar.bar_start_ns: bar for bar in (history.bars if history else [])}
        merged.update({bar.bar_start_ns: bar for bar in fetched})
        bars = [merged[at] for at in sorted(merged)]
        wait_seconds = FIRST_WAIT_S
        if history is not None and history.bars and bars[-1].close == history.bars[-1].close:
            # nothing new: a holiday or a quiet pair must not use up the plan
            wait_seconds = min(history.wait_seconds * 2, LONGEST_WAIT_S)
        self.memory.put_history(
            instrument_id,
            base,
            History(bars, int(now.timestamp()) * NS_PER_SECOND, wait_seconds),
            session=session,
        )
        return None


FX_HISTORY = FxHistory(SESSION_MEMORY)
