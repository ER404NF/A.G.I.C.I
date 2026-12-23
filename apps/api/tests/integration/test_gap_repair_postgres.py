"""Gap repair and its scanner against real PostgreSQL and real Parquet (CLOSEOUT 04-04; M4.18,
M4.21; ADR-0084). The provider is a scripted local object: no network, no keys.

What is shown here, in order: a live gap is closed ONLY on evidence read back from the store; a
provider that has nothing leaves nothing invented; the newest window the provider withholds makes
the gap WAIT; a gap that cannot even be requested says why and stays open; failures that retrying
can fix reach the queue, the others end the job; the repair draws from the shared rate budget; the
scanner queues one job per due gap, in priority order, once, and never raises."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from tests.integration.conftest import Factory
from tests.unit.marketdata.test_canonical_models import INSTRUMENT, MIN, T0, make_bar
from trading_platform.core.clock import SystemClock
from trading_platform.db.models.job import Job
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import Instrument, Venue
from trading_platform.marketdata import gap_repair
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.backfill import BackfillRequest
from trading_platform.marketdata.db_models import MarketDataGap
from trading_platform.marketdata.enums import GapReason, GapStatus
from trading_platform.marketdata.gap_repair import (
    ACTIVE_CHART_PRIORITY,
    BACKGROUND_PRIORITY,
    GAP_REPAIR_JOB_TYPE,
    MAX_AUTOMATIC_ATTEMPTS,
    RepairStatus,
    repair_gap,
)
from trading_platform.marketdata.gap_scanner import GapRepairScanner
from trading_platform.marketdata.gaps import DetectedGap
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.providers.contracts import BarFetchRequest, BarFetchResult
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory
from trading_platform.marketdata.ratelimit import RequestPriority

# the repair logic is shown with the adapters of a checkout that has Coinbase switched on
pytestmark = pytest.mark.usefixtures("coinbase_on")

NOW = datetime(2026, 9, 21, 12, 0, tzinfo=UTC)
BTC = uuid.UUID(int=2)
AAPL = INSTRUMENT
COINBASE, REST_FEED, LIVE_FEED = "coinbase_exchange", "public_rest", "ws"
KEY_ID, SECRET = "PKTESTKEYID0001", "test-secret-value-0002-not-real"


def at(ns: int) -> datetime:
    return datetime.fromtimestamp(ns / NS_PER_SECOND, UTC)


async def no_sleep(_: float) -> None:
    return None


class FakeProvider:
    """Answers each fetch from a script; remembers every request and what the database said about
    the gap at the moment it was asked."""

    def __init__(
        self,
        provider_id: str,
        feed_id: str,
        instrument_id: uuid.UUID,
        *,
        have: set[int] | None = None,
        error: ProviderError | None = None,
    ) -> None:
        self.provider_id, self.feed_id, self.instrument_id = provider_id, feed_id, instrument_id
        self.have = have  # minute indices the provider has (None = all)
        self.error = error
        self.requests: list[BarFetchRequest] = []
        self.closed = 0
        self.while_fetching: list[Any] = []

    async def fetch_bars(self, request: BarFetchRequest) -> BarFetchResult:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        bars = []
        for start in range(request.start_ns, request.end_ns, MIN):
            if self.have is None or (start - T0) // MIN in self.have:
                bars.append(
                    make_bar(
                        start,
                        instrument_id=self.instrument_id,
                        provider_id=self.provider_id,
                        feed_id=self.feed_id,
                    )
                )
        return BarFetchResult(bars=bars)

    async def aclose(self) -> None:
        self.closed += 1


class Calls:
    """``provider_for`` as the repair asks for it, counting the asks."""

    def __init__(self, provider: FakeProvider | None) -> None:
        self.provider = provider
        self.asked: list[BackfillRequest] = []

    async def __call__(self, request: BackfillRequest) -> FakeProvider | None:
        self.asked.append(request)
        return self.provider


class RecordingBudget:
    def __init__(self) -> None:
        self.acquired: list[tuple[int, RequestPriority]] = []
        self.penalties: list[float] = []

    async def acquire(self, cost: int = 1, *, priority: RequestPriority) -> None:
        self.acquired.append((cost, priority))

    async def note_rate_limited(self, seconds: float) -> None:
        self.penalties.append(seconds)


async def seed(factory: Factory) -> None:
    async with factory() as session:
        venue = Venue(
            mic="XNAS",
            name="NASDAQ",
            country_code="US",
            lifecycle_status="ACTIVE",
            source_id="test",
            source_observed_at=NOW,
        )
        session.add(venue)
        await session.flush()
        for instrument_id, kind, symbol, venue_id in (
            (AAPL, InstrumentType.EQUITY_COMMON, "AAPL", venue.venue_id),
            (BTC, InstrumentType.CRYPTO_SPOT_PAIR, "BTC-USD", None),
        ):
            session.add(
                Instrument(
                    instrument_id=instrument_id,
                    instrument_type=kind.value,
                    display_symbol=symbol,
                    display_name=symbol,
                    primary_venue_id=venue_id,
                    lifecycle_status=LifecycleStatus.ACTIVE.value,
                    classification_source="test",
                    classification_confidence=Decimal("1"),
                )
            )
        await session.commit()


async def add_gap(
    factory: Factory,
    instrument_id: uuid.UUID,
    *,
    provider_id: str = COINBASE,
    feed_id: str = LIVE_FEED,
    start_minute: int = 0,
    end_minute: int = 10,
    reason: GapReason = GapReason.WS_DISCONNECT,
    status: GapStatus | None = None,
    details: dict[str, Any] | None = None,
    last_attempt_at: datetime | None = None,
) -> uuid.UUID:
    start, end = T0 + start_minute * MIN, T0 + end_minute * MIN
    async with factory() as session:
        await repo.record_gaps(
            session,
            [DetectedGap(start, end, end_minute - start_minute, reason)],
            instrument_id=instrument_id,
            provider_id=provider_id,
            feed_id=feed_id,
            data_kind="bars",
            timeframe_seconds=60,
            detected_at=NOW - timedelta(hours=1),
        )
        gap = (
            await session.execute(
                select(MarketDataGap).where(
                    MarketDataGap.instrument_id == instrument_id,
                    MarketDataGap.start_ns == start,
                    MarketDataGap.end_ns == end,
                    MarketDataGap.reason == reason.value,
                )
            )
        ).scalar_one()
        if status is not None:
            gap.status = status.value
        if details is not None:
            gap.details = {**gap.details, **details}
        gap.last_attempt_at = last_attempt_at
        await session.commit()
        return gap.gap_id


async def row(factory: Factory, gap_id: uuid.UUID) -> MarketDataGap:
    async with factory() as session:
        gap = await session.get(MarketDataGap, gap_id)
    assert gap is not None
    return gap


def stored(
    tmp_path: Path, provider_id: str, feed_id: str, instrument_id: uuid.UUID, minutes: int = 60
) -> int:
    return len(
        HistoricalBarStore(tmp_path).read_bars(
            provider_id=provider_id,
            feed_id=feed_id,
            timeframe_seconds=60,
            instrument_id=instrument_id,
            start_ns=T0,
            end_ns=T0 + minutes * MIN,
        )
    )


async def coverage(factory: Factory, provider_id: str, feed_id: str, instrument_id: uuid.UUID):  # type: ignore[no-untyped-def]
    async with factory() as session:
        return await repo.coverage_intervals(
            session,
            instrument_id=instrument_id,
            provider_id=provider_id,
            feed_id=feed_id,
            data_kind="bars",
            timeframe_seconds=60,
            adjustment_mode="RAW",
        )


async def repair(factory, tmp_path, calls, gap_id, **kwargs):  # type: ignore[no-untyped-def]
    kwargs.setdefault("now", NOW)
    kwargs.setdefault("sleep", no_sleep)
    return await repair_gap(
        factory=factory, bars_root=tmp_path, provider_for=calls, gap_id=gap_id, **kwargs
    )


def coinbase(**kwargs: Any) -> FakeProvider:
    return FakeProvider(COINBASE, REST_FEED, BTC, **kwargs)


def alpaca(**kwargs: Any) -> FakeProvider:
    return FakeProvider("alpaca", "iex", AAPL, **kwargs)


class TestARepairClosesTheGapOnEvidence:
    async def test_a_disconnect_gap_is_fetched_through_rest_and_resolved(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        provider = coinbase()
        calls = Calls(provider)

        outcome = await repair(factory, tmp_path, calls, gap_id)

        assert outcome.status is RepairStatus.RESOLVED
        assert (outcome.bars_found, outcome.bars_written, outcome.chunks_fetched) == (10, 10, 1)
        assert [(r.start_ns, r.end_ns) for r in provider.requests] == [(T0, T0 + 10 * MIN)]
        assert provider.closed == 1  # the adapter is always closed
        gap = await row(factory, gap_id)
        assert gap.status == "RESOLVED" and gap.resolved_at == NOW and gap.last_attempt_at == NOW
        assert gap.details["repair_attempts"] == 1 and gap.details["provider_attempts"] == 1
        assert gap.details["repair"] == {
            "outcome": "RESOLVED",
            "provider_id": COINBASE,
            "feed_id": REST_FEED,
            "bars_found": 10,
            "bars_written": 10,
            "at": NOW.isoformat(),
        }
        # the REST history is stored under ITS feed and covered; the live feed is not rewritten
        assert stored(tmp_path, COINBASE, REST_FEED, BTC) == 10
        assert stored(tmp_path, COINBASE, LIVE_FEED, BTC) == 0
        assert await coverage(factory, COINBASE, REST_FEED, BTC) == [(T0, T0 + 10 * MIN)]

    async def test_a_sequence_gap_is_repaired_the_same_way(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC, reason=GapReason.SEQUENCE_GAP, end_minute=3)
        outcome = await repair(factory, tmp_path, Calls(coinbase()), gap_id)
        assert outcome.status is RepairStatus.RESOLVED and outcome.bars_found == 3

    async def test_the_gap_is_claimed_as_repairing_while_the_provider_is_asked(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        seen: list[str] = []

        class Watching(FakeProvider):
            async def fetch_bars(self, request: BarFetchRequest) -> BarFetchResult:
                seen.append((await row(factory, gap_id)).status)
                return await super().fetch_bars(request)

        await repair(factory, tmp_path, Calls(Watching(COINBASE, REST_FEED, BTC)), gap_id)
        assert seen == ["REPAIRING"]

    async def test_a_window_inside_buckets_is_fetched_as_whole_buckets(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC, start_minute=2, end_minute=5)
        async with factory() as session:  # a gap that starts and ends inside a minute
            gap = await session.get(MarketDataGap, gap_id)
            assert gap is not None
            gap.start_ns, gap.end_ns = T0 + 2 * MIN + 17 * NS_PER_SECOND, T0 + 5 * MIN - 9 * 10**9
            await session.commit()
        provider = coinbase()
        outcome = await repair(factory, tmp_path, Calls(provider), gap_id)
        assert [(r.start_ns, r.end_ns) for r in provider.requests] == [(T0 + 2 * MIN, T0 + 5 * MIN)]
        assert outcome.status is RepairStatus.RESOLVED and outcome.bars_found == 3

    async def test_a_window_the_provider_only_partly_has_is_resolved_with_the_counts(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        # the provider documents that buckets without ticks may be absent: none is invented
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        outcome = await repair(factory, tmp_path, Calls(coinbase(have={0, 1, 2, 3})), gap_id)
        assert outcome.status is RepairStatus.RESOLVED and outcome.bars_found == 4
        assert stored(tmp_path, COINBASE, REST_FEED, BTC) == 4
        assert (await row(factory, gap_id)).details["repair"]["bars_found"] == 4

    async def test_a_single_bar_is_enough_to_resolve_and_is_counted_as_one(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        outcome = await repair(factory, tmp_path, Calls(coinbase(have={4})), gap_id)
        assert outcome.status is RepairStatus.RESOLVED and outcome.bars_found == 1
        assert outcome.detail == "1 bars from the provider"

    async def test_attempts_that_asked_the_provider_are_counted_apart_from_the_others(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        await seed(factory)
        # five earlier tries could not even be requested (no keys, say): no provider attempt spent
        gap_id = await add_gap(factory, BTC, details={"repair_attempts": 5})
        await repair(factory, tmp_path, Calls(coinbase()), gap_id)
        gap = await row(factory, gap_id)
        assert gap.details["repair_attempts"] == 6 and gap.details["provider_attempts"] == 1

    async def test_a_window_the_provider_has_nothing_for_is_unresolvable_and_stays_empty(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        provider = coinbase(have=set())
        outcome = await repair(factory, tmp_path, Calls(provider), gap_id)
        assert outcome.status is RepairStatus.UNRESOLVABLE and outcome.bars_found == 0
        assert "holds no bars" in outcome.detail
        gap = await row(factory, gap_id)
        assert gap.status == "UNRESOLVABLE" and gap.resolved_at == NOW
        assert gap.details["repair"]["outcome"] == "UNRESOLVABLE"
        assert stored(tmp_path, COINBASE, REST_FEED, BTC) == 0  # nothing fabricated
        assert await coverage(factory, COINBASE, REST_FEED, BTC) == [(T0, T0 + 10 * MIN)]  # asked

    async def test_a_window_already_in_the_store_is_not_fetched_again(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        await seed(factory)
        first = await add_gap(factory, BTC)
        provider = coinbase()
        await repair(factory, tmp_path, Calls(provider), first)
        assert len(provider.requests) == 1

        second = await add_gap(  # a later gap inside the window that is already stored
            factory, BTC, reason=GapReason.SEQUENCE_GAP, start_minute=2, end_minute=8
        )
        calls = Calls(provider)
        outcome = await repair(factory, tmp_path, calls, second)
        assert outcome.status is RepairStatus.RESOLVED and outcome.bars_found == 6
        assert outcome.chunks_fetched == 0 and len(provider.requests) == 1
        assert calls.asked == []  # no adapter was even built

    async def test_an_equity_gap_in_the_feed_rest_also_uses_is_resolved_too(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Alpaca's live feed and its REST feed are both "iex": the ingest of the fetch can close
        # the gap itself, and the repair then writes its note on a gap that is RESOLVED
        await seed(factory)
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)
        gap_id = await add_gap(factory, AAPL, provider_id="alpaca", feed_id="iex")
        outcome = await repair(factory, tmp_path, Calls(alpaca()), gap_id)
        assert outcome.status is RepairStatus.RESOLVED
        gap = await row(factory, gap_id)
        assert gap.status == "RESOLVED" and gap.details["repair"]["outcome"] == "RESOLVED"


class TestAResolvedGapStaysResolved:
    @pytest.mark.parametrize("late", [GapStatus.OPEN, GapStatus.WAITING_PROVIDER_WINDOW])
    async def test_a_late_outcome_never_reopens_a_gap_the_ingest_closed(
        self, factory: Factory, late: GapStatus
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC, status=GapStatus.RESOLVED)
        await gap_repair._record(factory, gap_id, late, NOW, {"outcome": "STILL_OPEN"})
        gap = await row(factory, gap_id)
        assert gap.status == "RESOLVED"
        assert gap.details["repair"]["outcome"] == "STILL_OPEN"  # the note is still written


class TestTheProviderWithholdsItsNewestData:
    @pytest.fixture(autouse=True)
    def keys(self, factory: Factory, no_alpaca_keys: None, monkeypatch: pytest.MonkeyPatch) -> None:
        # ``factory`` first: it reads the real settings, which ``no_alpaca_keys`` then hides
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)

    async def test_a_gap_in_the_withheld_window_waits_and_nothing_is_requested(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, AAPL, provider_id="alpaca", feed_id="iex")
        calls = Calls(alpaca())
        soon = at(T0 + 15 * MIN)  # five minutes after the gap ended; Alpaca Basic withholds 15
        outcome = await repair(factory, tmp_path, calls, gap_id, now=soon)

        assert outcome.status is RepairStatus.WAITING_PROVIDER_WINDOW
        assert "withheld by the provider" in outcome.detail
        assert calls.asked == [] and stored(tmp_path, "alpaca", "iex", AAPL) == 0
        gap = await row(factory, gap_id)
        assert gap.status == "WAITING_PROVIDER_WINDOW" and gap.resolved_at is None
        assert gap.details["repair"]["outcome"] == "WAITING_PROVIDER_WINDOW"

    async def test_once_the_window_opens_the_same_gap_is_fetched_and_resolved(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, AAPL, provider_id="alpaca", feed_id="iex")
        await repair(factory, tmp_path, Calls(alpaca()), gap_id, now=at(T0 + 15 * MIN))
        provider = alpaca()
        later = await repair(factory, tmp_path, Calls(provider), gap_id, now=at(T0 + 60 * MIN))
        assert later.status is RepairStatus.RESOLVED and later.bars_found == 10
        assert [(r.start_ns, r.end_ns) for r in provider.requests] == [(T0, T0 + 10 * MIN)]
        gap = await row(factory, gap_id)
        assert gap.status == "RESOLVED" and gap.details["repair_attempts"] == 2

    async def test_a_gap_straddling_the_cut_off_fetches_the_old_part_and_waits_for_the_rest(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, AAPL, provider_id="alpaca", feed_id="iex")
        provider = alpaca()
        outcome = await repair(factory, tmp_path, Calls(provider), gap_id, now=at(T0 + 20 * MIN))
        # now - 15 min = minute 5: minutes 0..5 are served, 5..10 are still withheld
        assert [(r.start_ns, r.end_ns) for r in provider.requests] == [(T0, T0 + 5 * MIN)]
        assert outcome.status is RepairStatus.WAITING_PROVIDER_WINDOW
        assert outcome.bars_written == 5
        assert (await row(factory, gap_id)).status == "WAITING_PROVIDER_WINDOW"


class TestTheProviderCannotServeThatFar:
    """A window OLDER than the provider's history never becomes fetchable: it does not wait."""

    HISTORY_START = int(datetime(2016, 1, 1, tzinfo=UTC).timestamp()) * NS_PER_SECOND

    @pytest.fixture(autouse=True)
    def keys(self, factory: Factory, no_alpaca_keys: None, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)

    def minute(self, ns: int) -> int:
        return (ns - T0) // MIN

    async def test_a_window_wholly_before_the_providers_history_is_unresolvable(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        first = self.minute(self.HISTORY_START) - 3 * 24 * 60  # three days before it begins
        gap_id = await add_gap(
            factory,
            AAPL,
            provider_id="alpaca",
            feed_id="iex",
            start_minute=first,
            end_minute=first + 10,
        )
        calls = Calls(alpaca())
        outcome = await repair(factory, tmp_path, calls, gap_id)
        assert outcome.status is RepairStatus.UNRESOLVABLE
        assert "cannot serve this window" in outcome.detail and "2016-01-01" in outcome.detail
        assert calls.asked == []  # nothing to ask for
        gap = await row(factory, gap_id)
        assert gap.status == "UNRESOLVABLE" and gap.details["repair"]["bars_found"] == 0

    async def test_a_window_straddling_the_start_of_history_keeps_what_the_provider_has(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        first = self.minute(self.HISTORY_START) - 10
        gap_id = await add_gap(
            factory,
            AAPL,
            provider_id="alpaca",
            feed_id="iex",
            start_minute=first,
            end_minute=first + 20,
        )
        provider = alpaca()
        outcome = await repair(factory, tmp_path, Calls(provider), gap_id)
        assert [(r.start_ns, r.end_ns) for r in provider.requests] == [
            (self.HISTORY_START, self.HISTORY_START + 10 * MIN)
        ]
        assert outcome.status is RepairStatus.RESOLVED and outcome.bars_found == 10
        assert (await row(factory, gap_id)).status == "RESOLVED"


class TestWhatCannotBeRequested:
    async def test_with_no_source_the_gap_stays_open_and_says_why(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        await seed(factory)  # an equity, and no Alpaca keys: no provider can serve it
        gap_id = await add_gap(factory, AAPL, provider_id="alpaca", feed_id="iex")
        calls = Calls(alpaca())
        outcome = await repair(factory, tmp_path, calls, gap_id)
        assert outcome.status is RepairStatus.BLOCKED and outcome.detail
        assert calls.asked == []
        gap = await row(factory, gap_id)
        assert gap.status == "OPEN" and gap.details["repair"]["outcome"] == "BLOCKED"
        assert gap.details["repair"]["reason"] == outcome.detail
        # tried, but nothing was asked of the provider: that is not one of its attempts
        assert gap.details["repair_attempts"] == 1 and "provider_attempts" not in gap.details

    async def test_a_source_without_an_adapter_in_this_build_blocks_the_gap(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        monkeypatch.setattr(
            gap_repair.registry, "unavailable_reason", lambda provider_id: "no adapter here"
        )
        calls = Calls(coinbase())
        outcome = await repair(factory, tmp_path, calls, gap_id)
        assert (outcome.status, outcome.detail) == (RepairStatus.BLOCKED, "no adapter here")
        assert calls.asked == [] and (await row(factory, gap_id)).status == "OPEN"

    async def test_an_adapter_that_cannot_be_built_blocks_the_gap(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        outcome = await repair(factory, tmp_path, Calls(None), gap_id)
        assert outcome.status is RepairStatus.BLOCKED and "no adapter" in outcome.detail
        assert (await row(factory, gap_id)).status == "OPEN"


class TestFailures:
    async def test_a_failure_that_retrying_can_fix_reaches_the_queue_and_is_recorded(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        down = ProviderError(COINBASE, ProviderErrorCategory.TRANSIENT, "connection refused")
        provider = coinbase(error=down)
        with pytest.raises(ProviderError) as raised:
            await repair(factory, tmp_path, Calls(provider), gap_id)
        assert raised.value.retryable and len(provider.requests) > 1  # retried before giving up
        assert provider.closed == 1
        gap = await row(factory, gap_id)
        assert gap.status == "OPEN"
        assert gap.details["repair"]["outcome"] == "ERROR"
        assert gap.details["repair"]["category"] == "TRANSIENT"
        assert gap.details["provider_attempts"] == 1

    @pytest.mark.parametrize(
        "category", [ProviderErrorCategory.AUTH, ProviderErrorCategory.ENTITLEMENT]
    )
    async def test_a_rejected_login_or_missing_entitlement_ends_the_job_blocked_unretried(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        category: ProviderErrorCategory,
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        rejected = ProviderError(COINBASE, category, "rejected")
        provider = coinbase(error=rejected)
        outcome = await repair(factory, tmp_path, Calls(provider), gap_id)
        assert outcome.status is RepairStatus.BLOCKED and len(provider.requests) == 1
        gap = await row(factory, gap_id)
        assert gap.status == "OPEN" and gap.details["repair"]["category"] == category.value

    async def test_any_other_provider_error_leaves_the_gap_open(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        bad = ProviderError(COINBASE, ProviderErrorCategory.INVALID_REQUEST, "bad request")
        outcome = await repair(factory, tmp_path, Calls(coinbase(error=bad)), gap_id)
        assert outcome.status is RepairStatus.STILL_OPEN and outcome.detail == "bad request"
        assert (await row(factory, gap_id)).status == "OPEN"

    async def test_a_full_disk_pauses_the_repair_before_anything_is_fetched(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        provider = coinbase()
        outcome = await repair(
            factory, tmp_path, Calls(provider), gap_id, disk_guard=lambda: "local quota reached"
        )
        assert outcome.status is RepairStatus.STILL_OPEN and outcome.detail == "local quota reached"
        assert provider.requests == [] and stored(tmp_path, COINBASE, REST_FEED, BTC) == 0
        gap = await row(factory, gap_id)
        assert gap.status == "OPEN" and gap.details["repair"]["outcome"] == "PAUSED"


class TestTheSharedBudget:
    async def test_the_fetch_draws_from_the_providers_budget_at_the_given_priority(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        budget, asked = RecordingBudget(), []

        def budget_for(provider_id: str) -> RecordingBudget:
            asked.append(provider_id)
            return budget

        await repair(
            factory,
            tmp_path,
            Calls(coinbase()),
            gap_id,
            budget_for=budget_for,
            priority=RequestPriority.ACTIVE_CHART_REPAIR,
        )
        assert asked == [COINBASE]
        assert budget.acquired == [(1, RequestPriority.ACTIVE_CHART_REPAIR)]

    async def test_the_default_priority_is_background_completeness(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        budget = RecordingBudget()
        await repair(factory, tmp_path, Calls(coinbase()), gap_id, budget_for=lambda p: budget)
        assert budget.acquired == [(1, RequestPriority.BACKGROUND_COMPLETENESS)]

    async def test_a_rate_limit_answer_makes_every_caller_wait(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        slow = ProviderError(
            COINBASE, ProviderErrorCategory.RATE_LIMIT, "too many", retry_after_seconds=7
        )
        budget = RecordingBudget()
        with pytest.raises(ProviderError):
            await repair(
                factory, tmp_path, Calls(coinbase(error=slow)), gap_id, budget_for=lambda p: budget
            )
        assert budget.penalties and set(budget.penalties) == {7}
        assert len(budget.acquired) > 1  # every attempt, retries included, drew a token

    async def test_without_a_budget_nothing_is_asked_of_one(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        outcome = await repair(factory, tmp_path, Calls(coinbase()), gap_id)
        assert outcome.status is RepairStatus.RESOLVED


class TestWhatIsNotRepaired:
    async def test_an_unknown_gap_is_reported_not_raised(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        calls = Calls(coinbase())
        outcome = await repair(factory, tmp_path, calls, uuid.uuid4())
        assert outcome.status is RepairStatus.NOT_REPAIRABLE and "does not exist" in outcome.detail
        assert calls.asked == []

    @pytest.mark.parametrize("final", [GapStatus.RESOLVED, GapStatus.UNRESOLVABLE])
    async def test_a_final_gap_is_left_exactly_as_it_is(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None, final: GapStatus
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC, status=final)
        calls = Calls(coinbase())
        outcome = await repair(factory, tmp_path, calls, gap_id)
        assert outcome.status is RepairStatus.NOT_REPAIRABLE and final.value in outcome.detail
        gap = await row(factory, gap_id)
        assert gap.status == final.value and gap.last_attempt_at is None and calls.asked == []

    @pytest.mark.parametrize(
        "reason",
        [GapReason.REST_MISSING_BUCKET, GapReason.SOURCE_MISSING, GapReason.UNKNOWN],
    )
    async def test_gaps_of_other_reasons_have_their_own_fixes_and_are_not_touched(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None, reason: GapReason
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC, reason=reason)
        calls = Calls(coinbase())
        outcome = await repair(factory, tmp_path, calls, gap_id)
        assert outcome.status is RepairStatus.NOT_REPAIRABLE and reason.value in outcome.detail
        gap = await row(factory, gap_id)
        assert gap.status == "OPEN" and gap.last_attempt_at is None and calls.asked == []


class TestTheResultIsPlain:
    async def test_the_job_result_is_json_with_the_evidence(
        self, factory: Factory, tmp_path: Path, no_alpaca_keys: None
    ) -> None:
        import json

        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        outcome = await repair(factory, tmp_path, Calls(coinbase()), gap_id)
        result = json.loads(json.dumps(outcome.as_result()))
        assert result["gap_id"] == str(gap_id) and result["status"] == "RESOLVED"
        assert (result["bars_found"], result["bars_written"], result["chunks_fetched"]) == (
            10,
            10,
            1,
        )


# -- the scanner -------------------------------------------------------------------------------
async def jobs(factory: Factory) -> list[Job]:
    async with factory() as session:
        return list(
            (await session.execute(select(Job).order_by(Job.priority, Job.created_at)))
            .scalars()
            .all()
        )


def scanner(factory: Factory, *, has_demand=None, limit: int = 50) -> GapRepairScanner:  # type: ignore[no-untyped-def]
    class Fixed:
        def now(self) -> datetime:
            return NOW

    return GapRepairScanner(
        session_factory=factory,
        clock=Fixed(),
        has_demand=has_demand or (lambda instrument_id: False),
        limit=limit,
    )


class TestTheScanner:
    async def test_a_due_gap_is_queued_once_with_its_payload_and_background_priority(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        result = await scanner(factory).scan_once()
        assert (result.candidates, result.enqueued, result.already_queued) == (1, 1, 0)
        (job,) = await jobs(factory)
        assert job.job_type == GAP_REPAIR_JOB_TYPE == "market_data.gap_repair"
        assert job.payload == {"gap_id": str(gap_id), "demand": False}
        assert job.priority == BACKGROUND_PRIORITY and job.status == "queued"
        assert job.idempotency_key == f"{gap_id}:0"

    async def test_scanning_again_before_the_worker_runs_queues_nothing_new(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        await add_gap(factory, BTC)
        sc = scanner(factory)
        await sc.scan_once()
        again = await sc.scan_once()
        assert (again.enqueued, again.already_queued) == (0, 1)
        assert len(await jobs(factory)) == 1
        assert (sc.scans, sc.enqueued) == (2, 1)

    async def test_a_gap_on_an_instrument_somebody_watches_is_queued_ahead(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        watched = await add_gap(factory, BTC)
        quiet = await add_gap(factory, AAPL, provider_id="alpaca", feed_id="iex")
        await scanner(factory, has_demand=lambda instrument_id: instrument_id == BTC).scan_once()
        first, second = await jobs(factory)  # ordered by priority
        assert (first.priority, first.payload) == (
            ACTIVE_CHART_PRIORITY,
            {"gap_id": str(watched), "demand": True},
        )
        assert (second.priority, second.payload) == (
            BACKGROUND_PRIORITY,
            {"gap_id": str(quiet), "demand": False},
        )

    async def test_a_gap_is_only_queued_again_after_its_backoff(self, factory: Factory) -> None:
        await seed(factory)
        recent = await add_gap(
            factory, BTC, details={"repair_attempts": 1}, last_attempt_at=NOW - timedelta(minutes=9)
        )
        sc = scanner(factory)
        result = await sc.scan_once()  # ten minutes are due after one attempt: nine have passed
        assert (result.candidates, result.not_due, result.enqueued) == (1, 1, 0)
        assert await jobs(factory) == []

        async with factory() as session:
            gap = await session.get(MarketDataGap, recent)
            assert gap is not None
            gap.last_attempt_at = NOW - timedelta(minutes=10)
            await session.commit()
        result = await sc.scan_once()
        assert (result.not_due, result.enqueued) == (0, 1)

    async def test_a_gap_tried_exactly_one_backoff_ago_is_due(self, factory: Factory) -> None:
        await seed(factory)
        await add_gap(factory, BTC, last_attempt_at=NOW - timedelta(seconds=300))
        result = await scanner(factory).scan_once()
        assert (result.candidates, result.enqueued) == (1, 1)  # the same >= the backoff test uses

    async def test_a_gap_tried_within_the_shortest_backoff_is_not_even_a_candidate(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        await add_gap(factory, BTC, last_attempt_at=NOW - timedelta(minutes=4))
        result = await scanner(factory).scan_once()
        assert (result.candidates, result.enqueued) == (0, 0)

    async def test_a_new_attempt_makes_a_new_job_even_if_the_last_job_never_reported(
        self, factory: Factory
    ) -> None:
        # the first job claimed the gap (stamping its attempt) and then the worker died: the
        # idempotency key moved with the stamp, so the next due scan queues a fresh job
        await seed(factory)
        gap_id = await add_gap(factory, BTC)
        sc = scanner(factory)
        await sc.scan_once()
        async with factory() as session:
            gap = await session.get(MarketDataGap, gap_id)
            assert gap is not None
            gap.status, gap.last_attempt_at = "REPAIRING", NOW - timedelta(minutes=6)
            await session.commit()
        result = await sc.scan_once()
        assert result.enqueued == 1
        keys = {j.idempotency_key for j in await jobs(factory)}
        assert keys == {f"{gap_id}:0", f"{gap_id}:{int((NOW - timedelta(minutes=6)).timestamp())}"}

    async def test_gaps_that_are_final_or_of_another_reason_are_not_scanned(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        await add_gap(factory, BTC, status=GapStatus.RESOLVED)
        await add_gap(factory, BTC, status=GapStatus.UNRESOLVABLE, start_minute=20, end_minute=30)
        await add_gap(
            factory, BTC, reason=GapReason.REST_MISSING_BUCKET, start_minute=40, end_minute=50
        )
        result = await scanner(factory).scan_once()
        assert result.candidates == 0 and await jobs(factory) == []

    async def test_open_waiting_and_repairing_gaps_are_all_scanned(self, factory: Factory) -> None:
        await seed(factory)
        for index, status in enumerate(
            (GapStatus.OPEN, GapStatus.WAITING_PROVIDER_WINDOW, GapStatus.REPAIRING)
        ):
            await add_gap(
                factory, BTC, status=status, start_minute=index * 20, end_minute=index * 20 + 10
            )
        result = await scanner(factory).scan_once()
        assert (result.candidates, result.enqueued) == (3, 3)

    async def test_a_gap_whose_automatic_attempts_are_used_up_is_left_alone(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        await add_gap(
            factory,
            BTC,
            details={"repair_attempts": 14, "provider_attempts": MAX_AUTOMATIC_ATTEMPTS},
            last_attempt_at=NOW - timedelta(days=2),
        )
        spare = await add_gap(
            factory,
            BTC,
            details={"repair_attempts": 14, "provider_attempts": MAX_AUTOMATIC_ATTEMPTS - 1},
            last_attempt_at=NOW - timedelta(days=2),
            start_minute=20,
            end_minute=30,
        )
        result = await scanner(factory).scan_once()
        assert (result.candidates, result.enqueued) == (1, 1)
        (job,) = await jobs(factory)
        assert job.payload["gap_id"] == str(spare)

    async def test_attempts_that_reached_no_provider_never_exhaust_a_gap(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        await add_gap(
            factory, BTC, details={"repair_attempts": 60}, last_attempt_at=NOW - timedelta(days=2)
        )
        assert (await scanner(factory).scan_once()).enqueued == 1

    async def test_among_tried_gaps_the_least_recently_tried_comes_first(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        older = await add_gap(
            factory, BTC, last_attempt_at=NOW - timedelta(days=2), start_minute=0, end_minute=10
        )
        await add_gap(
            factory, BTC, last_attempt_at=NOW - timedelta(days=1), start_minute=20, end_minute=30
        )
        result = await scanner(factory, limit=1).scan_once()
        assert result.enqueued == 1
        (job,) = await jobs(factory)
        assert job.payload["gap_id"] == str(older)

    async def test_never_tried_gaps_come_first_so_stubborn_ones_cannot_starve_them(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        for index in range(3):  # three old, already-tried gaps...
            await add_gap(
                factory,
                BTC,
                details={"repair_attempts": 1, "provider_attempts": 1},
                last_attempt_at=NOW - timedelta(days=1, minutes=index),
                start_minute=index * 20,
                end_minute=index * 20 + 10,
            )
        fresh = await add_gap(factory, BTC, start_minute=100, end_minute=110)  # ...and one new
        result = await scanner(factory, limit=1).scan_once()  # only one fits in a scan
        assert result.enqueued == 1
        (job,) = await jobs(factory)
        assert job.payload["gap_id"] == str(fresh)

    async def test_a_scan_that_fails_is_reported_and_never_raised(self) -> None:
        def broken() -> Any:
            raise RuntimeError("database is down")

        sc = GapRepairScanner(session_factory=broken, clock=SystemClock())  # type: ignore[arg-type]
        assert await sc.scan_safely() is None
        assert sc.last_error == "RuntimeError" and sc.status()["last_error"] == "RuntimeError"
        assert sc.scans == 0

    async def test_a_scan_that_works_clears_the_last_error(self, factory: Factory) -> None:
        await seed(factory)
        sc = scanner(factory)
        sc.last_error = "RuntimeError"
        result = await sc.scan_safely()
        assert result is not None and sc.last_error is None
        assert sc.status() == {"scans": 1, "enqueued": 0, "last_error": None}

    async def test_the_demand_source_can_be_bound_after_construction(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        await add_gap(factory, BTC)
        sc = scanner(factory)
        sc.bind_demand(lambda instrument_id: True)
        await sc.scan_once()
        (job,) = await jobs(factory)
        assert job.priority == ACTIVE_CHART_PRIORITY and job.payload["demand"] is True
