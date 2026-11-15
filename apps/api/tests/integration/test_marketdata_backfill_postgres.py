"""Backfill execution against real PostgreSQL + real Parquet with a scripted fake provider
(M4.82-4.86, M4.105-4.106). No network: the provider is a local object."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from tests.unit.marketdata.test_canonical_models import INSTRUMENT, MIN, T0, make_bar
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import Instrument
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.backfill import BackfillRequest, plan_missing, run_backfill
from trading_platform.marketdata.db_models import MarketDataFile, MarketDataGap
from trading_platform.marketdata.enums import AdjustmentMode, GapReason, GapStatus
from trading_platform.marketdata.gaps import DetectedGap, continuous_expected_starts
from trading_platform.marketdata.ingest import IngestRequest, ingest_bars, run_fsck
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.providers.contracts import BarFetchRequest, BarFetchResult
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory
from trading_platform.marketdata.ratelimit import RequestPriority

NOW = datetime(2026, 9, 21, 12, 0, tzinfo=UTC)
KEY = (INSTRUMENT, "alpaca", "iex", 60, AdjustmentMode.RAW)


class FakeProvider:
    """Answers each fetch from a script; records every request it received."""

    provider_id = "alpaca"

    def __init__(self, have: set[int] | None = None, *, fail_first: int = 0) -> None:
        self.have = have  # minute indices the provider has (None = all)
        self.requests: list[BarFetchRequest] = []
        self.fail_first = fail_first

    async def fetch_bars(self, request: BarFetchRequest) -> BarFetchResult:
        self.requests.append(request)
        if self.fail_first:
            self.fail_first -= 1
            raise ConnectionResetError("connection reset")
        bars = []
        for start in range(request.start_ns, request.end_ns, MIN):
            index = (start - T0) // MIN
            if self.have is None or index in self.have:
                bars.append(make_bar(start))
        return BarFetchResult(bars=bars)


async def _instrument(factory: Factory) -> None:
    async with factory() as session:
        session.add(
            Instrument(
                instrument_id=INSTRUMENT,
                instrument_type=InstrumentType.EQUITY_COMMON.value,
                display_symbol="AAPL",
                display_name="Apple Inc.",
                lifecycle_status=LifecycleStatus.ACTIVE.value,
                classification_source="test",
                classification_confidence=Decimal("1"),
            )
        )
        await session.commit()


def _request(start_minute: int, end_minute: int) -> BackfillRequest:
    return BackfillRequest(
        INSTRUMENT, "alpaca", "iex", 60, T0 + start_minute * MIN, T0 + end_minute * MIN
    )


async def _no_sleep(_: float) -> None:
    return None


async def _run(factory, tmp_path, provider, request):  # type: ignore[no-untyped-def]
    return await run_backfill(
        factory=factory,
        store=HistoricalBarStore(tmp_path),
        provider=provider,
        request=request,
        provider_symbol="AAPL",
        now=NOW,
        sleep=_no_sleep,
    )


async def _coverage(factory: Factory) -> list[tuple[int, int]]:
    async with factory() as session:
        return await repo.coverage_intervals(
            session,
            instrument_id=INSTRUMENT,
            provider_id="alpaca",
            feed_id="iex",
            data_kind="bars",
            timeframe_seconds=60,
            adjustment_mode="RAW",
        )


async def test_an_uncovered_range_is_fetched_stored_and_a_rerun_fetches_nothing(
    factory: Factory, tmp_path: Path
) -> None:
    await _instrument(factory)
    provider = FakeProvider()
    result = await _run(factory, tmp_path, provider, _request(0, 30))
    assert result.bars_written == 30 and result.chunks_fetched == 1
    assert await _coverage(factory) == [(T0, T0 + 30 * MIN)]

    again = await _run(factory, tmp_path, provider, _request(0, 30))
    assert again.chunks_fetched == 0 and again.bars_written == 0  # nothing missing -> no request
    assert len(provider.requests) == 1
    assert await run_fsck(factory, HistoricalBarStore(tmp_path)) == []


async def test_only_the_missing_part_of_a_partly_covered_range_is_requested(
    factory: Factory, tmp_path: Path
) -> None:
    await _instrument(factory)
    provider = FakeProvider()
    await _run(factory, tmp_path, provider, _request(0, 10))
    provider.requests.clear()
    await _run(factory, tmp_path, provider, _request(5, 20))
    assert [(r.start_ns, r.end_ns) for r in provider.requests] == [(T0 + 10 * MIN, T0 + 20 * MIN)]
    assert await _coverage(factory) == [(T0, T0 + 20 * MIN)]


async def test_a_known_gap_is_repaired_and_marked_resolved(
    factory: Factory, tmp_path: Path
) -> None:
    await _instrument(factory)
    store = HistoricalBarStore(tmp_path)
    present = [make_bar(T0 + i * MIN) for i in [*range(0, 10), *range(15, 20)]]
    await ingest_bars(
        factory,
        store,
        present,
        now=NOW,
        request=IngestRequest(
            window_start_ns=T0,
            window_end_ns=T0 + 20 * MIN,
            expected_starts={KEY: continuous_expected_starts(T0, T0 + 20 * MIN, 60)},
        ),
    )
    async with factory() as session:
        gaps = await repo.open_gaps(
            session, instrument_id=INSTRUMENT, provider_id="alpaca", feed_id="iex", data_kind="bars"
        )
    assert [(g.start_ns, g.end_ns) for g in gaps] == [(T0 + 10 * MIN, T0 + 15 * MIN)]

    provider = FakeProvider()
    result = await _run(factory, tmp_path, provider, _request(0, 20))
    assert [(r.start_ns, r.end_ns) for r in provider.requests] == [(T0 + 10 * MIN, T0 + 15 * MIN)]
    assert result.bars_written == 5 and result.gaps_resolved == 1
    async with factory() as session:
        assert (await session.execute(select(MarketDataGap.status))).scalar_one() == "RESOLVED"


async def test_buckets_the_provider_does_not_have_are_never_invented(
    factory: Factory, tmp_path: Path
) -> None:
    await _instrument(factory)
    store = HistoricalBarStore(tmp_path)
    async with factory() as session:
        await repo.record_gaps(
            session,
            [DetectedGap(T0 + 10 * MIN, T0 + 15 * MIN, 5, GapReason.WS_DISCONNECT)],
            instrument_id=INSTRUMENT,
            provider_id="alpaca",
            feed_id="iex",
            data_kind="bars",
            timeframe_seconds=60,
            detected_at=NOW,
        )
        await session.commit()

    provider = FakeProvider(have=set())  # the provider answers, but has nothing for the window
    result = await _run(factory, tmp_path, provider, _request(10, 15))
    assert result.bars_written == 0 and result.gaps_unresolvable == 1
    async with factory() as session:
        gap = (await session.execute(select(MarketDataGap))).scalar_one()
        assert gap.status == GapStatus.UNRESOLVABLE.value and gap.resolved_at is not None
    assert await _coverage(factory) == [(T0 + 10 * MIN, T0 + 15 * MIN)]  # asked and answered
    assert list(store.root.rglob("*.parquet")) == []  # nothing was fabricated


async def test_a_partial_answer_stores_what_exists_and_keeps_no_fake_bars(
    factory: Factory, tmp_path: Path
) -> None:
    await _instrument(factory)
    provider = FakeProvider(have={0, 1, 2, 7, 8, 9})
    result = await _run(factory, tmp_path, provider, _request(0, 10))
    assert result.bars_written == 6
    bars = HistoricalBarStore(tmp_path).read_bars(
        provider_id="alpaca",
        feed_id="iex",
        timeframe_seconds=60,
        instrument_id=INSTRUMENT,
        start_ns=T0,
        end_ns=T0 + 10 * MIN,
    )
    assert [(b.bar_start_ns - T0) // MIN for b in bars] == [0, 1, 2, 7, 8, 9]  # no forward fill


async def test_the_provider_request_size_limit_splits_a_large_range(
    factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _instrument(factory)
    from trading_platform.marketdata import backfill as module
    from trading_platform.marketdata.providers.limits import ALPACA_BASIC_IEX

    monkeypatch.setitem(
        module.SOURCE_LIMITS,
        "alpaca",
        replace(ALPACA_BASIC_IEX, max_candles_per_request=300),
    )
    provider = FakeProvider()
    result = await _run(factory, tmp_path, provider, _request(0, 700))
    sizes = [(r.end_ns - r.start_ns) // MIN for r in provider.requests]
    assert sizes == [300, 300, 100] and result.bars_written == 700


async def test_a_full_disk_stops_the_backfill_before_any_provider_request(
    factory: Factory, tmp_path: Path
) -> None:
    await _instrument(factory)
    provider = FakeProvider()
    result = await run_backfill(
        factory=factory,
        store=HistoricalBarStore(tmp_path),
        provider=provider,
        request=_request(0, 30),
        provider_symbol="AAPL",
        now=NOW,
        sleep=_no_sleep,
        disk_guard=lambda: "disk cap reached",
    )
    assert provider.requests == [] and result.bars_written == 0
    assert result.paused_reason == "disk cap reached" and "disk cap reached" in result.notes
    assert await _coverage(factory) == []  # nothing claimed as covered
    assert result.as_result()["paused_reason"] == "disk cap reached"


async def test_a_disk_that_fills_mid_run_keeps_what_was_stored_and_a_rerun_resumes(
    factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _instrument(factory)
    from trading_platform.marketdata import backfill as module
    from trading_platform.marketdata.providers.limits import ALPACA_BASIC_IEX

    monkeypatch.setitem(
        module.SOURCE_LIMITS, "alpaca", replace(ALPACA_BASIC_IEX, max_candles_per_request=300)
    )
    provider = FakeProvider()
    asked = {"n": 0}

    def fills_after_first_chunk() -> str | None:
        asked["n"] += 1
        return None if asked["n"] == 1 else "disk cap reached"

    first = await run_backfill(
        factory=factory,
        store=HistoricalBarStore(tmp_path),
        provider=provider,
        request=_request(0, 700),  # three chunks: 300 / 300 / 100
        provider_symbol="AAPL",
        now=NOW,
        sleep=_no_sleep,
        disk_guard=fills_after_first_chunk,
    )
    assert len(provider.requests) == 1 and first.bars_written == 300  # asked before each chunk
    assert first.paused_reason == "disk cap reached"
    assert await _coverage(factory) == [(T0, T0 + 300 * MIN)]

    resumed = await _run(factory, tmp_path, provider, _request(0, 700))  # space freed: no guard
    assert resumed.paused_reason is None and resumed.bars_written == 400
    assert await _coverage(factory) == [(T0, T0 + 700 * MIN)]
    assert await run_fsck(factory, HistoricalBarStore(tmp_path)) == []


async def test_a_transient_failure_is_retried_without_duplicating_anything(
    factory: Factory, tmp_path: Path
) -> None:
    await _instrument(factory)
    provider = FakeProvider(fail_first=2)
    result = await _run(factory, tmp_path, provider, _request(0, 5))
    assert len(provider.requests) == 3 and result.bars_written == 5
    async with factory() as session:
        files = (
            await session.execute(select(func.count()).select_from(MarketDataFile))
        ).scalar_one()
    assert files == 1


class RecordingBudget:
    """A budget that only remembers what it was asked (the real ones are tested on their own)."""

    def __init__(self) -> None:
        self.acquired: list[RequestPriority] = []
        self.rate_limited: list[float] = []

    async def acquire(
        self, cost: int = 1, *, priority: RequestPriority = RequestPriority.USER_BACKFILL
    ) -> None:
        self.acquired.append(priority)

    async def note_rate_limited(self, seconds: float) -> None:
        self.rate_limited.append(seconds)


async def _run_with(
    factory, tmp_path, provider, request, budget, priority=RequestPriority.USER_BACKFILL
):  # type: ignore[no-untyped-def]
    return await run_backfill(
        factory=factory,
        store=HistoricalBarStore(tmp_path),
        provider=provider,
        request=request,
        provider_symbol="AAPL",
        now=NOW,
        sleep=_no_sleep,
        budget=budget,
        priority=priority,
    )


async def test_every_fetch_attempt_draws_from_the_budget_retries_included(
    factory: Factory, tmp_path: Path
) -> None:
    await _instrument(factory)
    budget = RecordingBudget()
    provider = FakeProvider(fail_first=2)  # two transient failures, then success
    result = await _run_with(factory, tmp_path, provider, _request(0, 5), budget)
    assert len(provider.requests) == 3 and result.bars_written == 5
    assert len(budget.acquired) == 3  # not one: a retried call is a request too (M4.85)
    assert budget.rate_limited == []  # a transient failure is not a 429


async def test_the_priority_of_the_caller_is_what_the_budget_is_asked_for(
    factory: Factory, tmp_path: Path
) -> None:
    await _instrument(factory)
    budget = RecordingBudget()
    await _run_with(
        factory,
        tmp_path,
        FakeProvider(),
        _request(0, 5),
        budget,
        RequestPriority.ACTIVE_CHART_REPAIR,
    )
    assert budget.acquired == [RequestPriority.ACTIVE_CHART_REPAIR]


class RateLimitedOnce(FakeProvider):
    def __init__(self, retry_after: float | None) -> None:
        super().__init__()
        self.retry_after = retry_after
        self.limited = False

    async def fetch_bars(self, request: BarFetchRequest) -> BarFetchResult:
        if not self.limited:
            self.limited = True
            raise ProviderError(
                "alpaca",
                ProviderErrorCategory.RATE_LIMIT,
                "HTTP 429",
                retry_after_seconds=self.retry_after,
            )
        return await super().fetch_bars(request)


@pytest.mark.parametrize(("retry_after", "told"), [(7.0, 7.0), (None, 5.0), (0.0, 5.0)])
async def test_a_429_is_told_to_the_budget_so_every_caller_waits(
    factory: Factory, tmp_path: Path, retry_after: float | None, told: float
) -> None:
    await _instrument(factory)
    budget = RecordingBudget()
    result = await _run_with(
        factory, tmp_path, RateLimitedOnce(retry_after), _request(0, 5), budget
    )
    assert result.bars_written == 5  # retried after the wait, and succeeded
    assert budget.rate_limited == [told]  # the provider's own wait, else the cautious default
    assert len(budget.acquired) == 2


async def test_without_a_budget_nothing_changes(factory: Factory, tmp_path: Path) -> None:
    await _instrument(factory)
    result = await _run_with(factory, tmp_path, RateLimitedOnce(1.0), _request(0, 5), None)
    assert result.bars_written == 5


async def test_a_bar_from_the_wrong_series_is_rejected_and_nothing_is_stored(
    factory: Factory, tmp_path: Path
) -> None:
    await _instrument(factory)

    class Wrong(FakeProvider):
        async def fetch_bars(self, request: BarFetchRequest) -> BarFetchResult:
            return BarFetchResult(bars=[make_bar(request.start_ns, feed_id="sip")])

    with pytest.raises(ProviderError) as caught:
        await _run(factory, tmp_path, Wrong(), _request(0, 5))
    assert caught.value.category is ProviderErrorCategory.SCHEMA
    assert await _coverage(factory) == [] and list(tmp_path.rglob("*.parquet")) == []


async def test_the_newest_window_is_not_requested_from_a_restricted_provider(
    factory: Factory, tmp_path: Path
) -> None:
    await _instrument(factory)
    provider = FakeProvider()
    now = datetime.fromtimestamp((T0 + 30 * MIN) / 1e9, tz=UTC)  # "now" is 30 minutes into it
    result = await run_backfill(
        factory=factory,
        store=HistoricalBarStore(tmp_path),
        provider=provider,
        request=_request(0, 30),
        provider_symbol="AAPL",
        now=now,
        sleep=_no_sleep,
    )
    assert provider.requests[-1].end_ns == T0 + 15 * MIN  # the newest 15 minutes wait
    assert any("newest window" in note for note in result.notes)
    async with factory() as session:
        missing, _ = await plan_missing(session, _request(0, 30))
    assert missing == [(T0 + 15 * MIN, T0 + 30 * MIN)]  # still missing, not falsely covered


# -- the job handler --------------------------------------------------------------------------
async def test_the_job_executes_a_payload_and_reports_a_json_safe_result(
    factory: Factory, tmp_path: Path
) -> None:
    import json

    from trading_platform.marketdata.backfill_job import execute_backfill_job

    await _instrument(factory)
    result = await execute_backfill_job(
        _request(0, 10).payload(),
        factory=factory,
        store=HistoricalBarStore(tmp_path),
        provider=FakeProvider(),
        now=NOW,
    )
    assert result["bars_written"] == 10 and result["chunks_fetched"] == 1
    assert json.loads(json.dumps(result))["requested"] == [str(T0), str(T0 + 10 * MIN)]


async def test_the_job_fails_clearly_without_an_adapter_or_an_instrument(
    factory: Factory, tmp_path: Path
) -> None:
    from trading_platform.marketdata.backfill_job import BackfillJobError, execute_backfill_job

    kwargs = {"factory": factory, "store": HistoricalBarStore(tmp_path), "now": NOW}
    with pytest.raises(ProviderError, match="no adapter"):
        await execute_backfill_job(_request(0, 10).payload(), provider=None, **kwargs)
    with pytest.raises(BackfillJobError, match="instrument"):
        await execute_backfill_job(_request(0, 10).payload(), provider=FakeProvider(), **kwargs)
    with pytest.raises(ValueError, match="invalid backfill payload"):
        await execute_backfill_job({"instrument_id": "nope"}, provider=FakeProvider(), **kwargs)


def test_the_backfill_handler_is_registered_and_retry_safe() -> None:
    from trading_platform.jobs.handlers import HANDLERS
    from trading_platform.marketdata.backfill import BACKFILL_JOB_TYPE

    assert HANDLERS[BACKFILL_JOB_TYPE].retry_safe is True  # re-running fetches only what is missing
