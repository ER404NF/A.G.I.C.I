"""The pure rules of gap repair (CLOSEOUT 04-04; ADR-0084): when a gap is looked at again, how its
window is aligned, how a job payload is read. No database: the rows are plain objects."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from trading_platform.jobs.handlers import HANDLERS
from trading_platform.marketdata.db_models import MarketDataGap
from trading_platform.marketdata.gap_repair import (
    ACTIVE_CHART_PRIORITY,
    BACKGROUND_PRIORITY,
    BASE_BACKOFF_SECONDS,
    GAP_REPAIR_JOB_TYPE,
    MAX_AUTOMATIC_ATTEMPTS,
    MAX_BACKOFF_SECONDS,
    REPAIRABLE_REASONS,
    attempts_of,
    is_due,
    is_exhausted,
    next_attempt_after,
    priority_for,
    provider_attempts_of,
    request_priority_for,
    window_of,
    withheld_part,
)
from trading_platform.marketdata.gap_repair_job import (
    GapRepairJobError,
    make_payload,
    parse_payload,
)
from trading_platform.marketdata.gap_scanner import job_key
from trading_platform.marketdata.providers.limits import SOURCE_LIMITS
from trading_platform.marketdata.ratelimit import RequestPriority

NS = 10**9
NOW = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)


def gap(
    *,
    details: dict[str, Any] | None = None,
    last_attempt_at: datetime | None = None,
    start_ns: int = 600 * NS,
    end_ns: int = 900 * NS,
    timeframe_seconds: int = 60,
) -> MarketDataGap:
    return MarketDataGap(
        gap_id=uuid.UUID(int=7),
        instrument_id=uuid.UUID(int=1),
        provider_id="coinbase_exchange",
        feed_id="ws",
        data_kind="bars",
        timeframe_seconds=timeframe_seconds,
        start_ns=start_ns,
        end_ns=end_ns,
        reason="WS_DISCONNECT",
        status="OPEN",
        detected_at=NOW,
        last_attempt_at=last_attempt_at,
        details=details,
    )


class TestTheDocumentedNumbers:
    """ADR-0084 and the runbook state these numbers; a change to one is a change to the other."""

    def test_five_minutes_doubling_to_an_hour_and_ten_automatic_attempts(self) -> None:
        assert (BASE_BACKOFF_SECONDS, MAX_BACKOFF_SECONDS, MAX_AUTOMATIC_ATTEMPTS) == (
            300,
            3600,
            10,
        )

    def test_ten_attempts_take_six_and_a_quarter_hours_of_waiting(self) -> None:
        # the waits before attempts 2..10: 5, 10, 20, 40 minutes, then an hour each, five times
        waited = sum(
            (next_attempt_after(n) for n in range(MAX_AUTOMATIC_ATTEMPTS - 1)), timedelta()
        )
        assert waited == timedelta(hours=6, minutes=15)


class TestTheBackoff:
    @pytest.mark.parametrize(
        ("attempts", "seconds"),
        [(0, 300), (1, 600), (2, 1200), (3, 2400), (4, 3600), (5, 3600), (60, 3600), (-3, 300)],
    )
    def test_it_doubles_from_five_minutes_up_to_an_hour(self, attempts: int, seconds: int) -> None:
        assert next_attempt_after(attempts) == timedelta(seconds=seconds)

    def test_a_gap_never_tried_is_due_at_once(self) -> None:
        assert is_due(gap(), NOW)

    def test_a_gap_is_due_exactly_when_its_backoff_has_passed(self) -> None:
        details = {"repair_attempts": 1}  # the next wait is ten minutes
        tried = NOW - timedelta(minutes=10)
        assert is_due(gap(details=details, last_attempt_at=tried), NOW)
        assert not is_due(gap(details=details, last_attempt_at=tried + timedelta(seconds=1)), NOW)

    def test_the_wait_grows_with_the_attempts(self) -> None:
        tried = NOW - timedelta(minutes=11)
        assert is_due(gap(details={"repair_attempts": 1}, last_attempt_at=tried), NOW)
        assert not is_due(gap(details={"repair_attempts": 2}, last_attempt_at=tried), NOW)

    def test_a_gap_whose_automatic_attempts_are_used_up_is_never_due(self) -> None:
        used = {"repair_attempts": 12, "provider_attempts": MAX_AUTOMATIC_ATTEMPTS}
        old = NOW - timedelta(days=3)
        assert is_exhausted(gap(details=used))
        assert not is_due(gap(details=used, last_attempt_at=old), NOW)
        assert not is_due(gap(details=used), NOW)  # not even when it was never stamped

    def test_one_attempt_short_of_the_limit_is_still_due(self) -> None:
        details = {"repair_attempts": 9, "provider_attempts": MAX_AUTOMATIC_ATTEMPTS - 1}
        assert not is_exhausted(gap(details=details))
        assert is_due(gap(details=details, last_attempt_at=NOW - timedelta(days=1)), NOW)

    def test_attempts_that_never_reached_the_provider_do_not_use_up_the_limit(self) -> None:
        # no keys, no source: many tries, none of them asked the provider anything
        blocked = {"repair_attempts": 40}
        assert provider_attempts_of(gap(details=blocked)) == 0
        assert not is_exhausted(gap(details=blocked))


class TestReadingTheCounters:
    @pytest.mark.parametrize("details", [None, {}, {"repair_attempts": None}])
    def test_a_missing_counter_is_zero(self, details: dict[str, Any] | None) -> None:
        assert attempts_of(gap(details=details)) == 0
        assert provider_attempts_of(gap(details=details)) == 0

    @pytest.mark.parametrize("junk", [True, False, -1, "3", 2.5, [1], {"a": 1}])
    def test_a_counter_that_is_not_a_count_is_zero_never_trusted(self, junk: Any) -> None:
        assert attempts_of(gap(details={"repair_attempts": junk})) == 0
        assert provider_attempts_of(gap(details={"provider_attempts": junk})) == 0

    def test_real_counts_are_read_as_they_are(self) -> None:
        details = {"repair_attempts": 6, "provider_attempts": 4}
        assert (attempts_of(gap(details=details)), provider_attempts_of(gap(details=details))) == (
            6,
            4,
        )


class TestWhatIsRepaired:
    def test_only_the_gaps_the_live_stream_records_are_repaired_here(self) -> None:
        assert set(REPAIRABLE_REASONS) == {"WS_DISCONNECT", "SEQUENCE_GAP"}


class TestPriorities:
    def test_a_gap_somebody_is_looking_at_is_queued_ahead_of_background_work(self) -> None:
        assert priority_for(True) == ACTIVE_CHART_PRIORITY == 40
        assert priority_for(False) == BACKGROUND_PRIORITY == 100
        assert ACTIVE_CHART_PRIORITY < BACKGROUND_PRIORITY  # lower runs first

    def test_the_job_priority_picks_the_rate_budget_priority(self) -> None:
        assert request_priority_for(ACTIVE_CHART_PRIORITY) is RequestPriority.ACTIVE_CHART_REPAIR
        assert (
            request_priority_for(ACTIVE_CHART_PRIORITY - 1) is RequestPriority.ACTIVE_CHART_REPAIR
        )
        assert (
            request_priority_for(ACTIVE_CHART_PRIORITY + 1)
            is RequestPriority.BACKGROUND_COMPLETENESS
        )
        assert request_priority_for(BACKGROUND_PRIORITY) is RequestPriority.BACKGROUND_COMPLETENESS


class TestWhatTheProviderWithholds:
    """Only the part newer than the provider's recent-history cut-off waits for time to pass."""

    NOW_NS = 1000 * 60 * NS  # minute 1000
    ALPACA = SOURCE_LIMITS["alpaca"]  # withholds the latest 15 minutes

    def minutes(self, start: int, end: int) -> tuple[int, int]:
        return (start * 60 * NS, end * 60 * NS)

    def test_a_missing_part_older_than_the_cut_off_is_not_waiting(self) -> None:
        assert withheld_part([self.minutes(900, 950)], self.ALPACA, self.NOW_NS) == []

    def test_a_missing_part_ending_exactly_at_the_cut_off_is_not_waiting(self) -> None:
        assert withheld_part([self.minutes(970, 985)], self.ALPACA, self.NOW_NS) == []

    def test_a_missing_part_across_the_cut_off_waits_only_from_the_cut_off(self) -> None:
        assert withheld_part([self.minutes(980, 990)], self.ALPACA, self.NOW_NS) == [
            self.minutes(985, 990)
        ]

    def test_a_missing_part_wholly_inside_the_withheld_window_waits_whole(self) -> None:
        assert withheld_part([self.minutes(990, 1000)], self.ALPACA, self.NOW_NS) == [
            self.minutes(990, 1000)
        ]

    def test_each_missing_part_is_judged_on_its_own(self) -> None:
        parts = [self.minutes(100, 200), self.minutes(990, 995)]
        assert withheld_part(parts, self.ALPACA, self.NOW_NS) == [self.minutes(990, 995)]

    def test_a_provider_that_withholds_nothing_never_makes_a_gap_wait(self) -> None:
        coinbase = SOURCE_LIMITS["coinbase_exchange"]
        assert coinbase.recent_history_restriction_minutes is None
        assert withheld_part([self.minutes(990, 1000)], coinbase, self.NOW_NS) == []

    def test_a_provider_with_no_limits_at_all_never_makes_a_gap_wait(self) -> None:
        assert withheld_part([self.minutes(990, 1000)], None, self.NOW_NS) == []


class TestTheWindow:
    def test_a_window_on_bucket_boundaries_is_kept(self) -> None:
        assert window_of(gap(start_ns=600 * NS, end_ns=900 * NS)) == (600 * NS, 900 * NS, 60)

    def test_a_window_inside_buckets_is_widened_outward_to_whole_buckets(self) -> None:
        # 10:00:30 .. 10:03:10 on one-minute buckets covers 10:00 .. 10:04
        assert window_of(gap(start_ns=630 * NS, end_ns=790 * NS)) == (600 * NS, 840 * NS, 60)

    def test_it_follows_the_gaps_own_timeframe(self) -> None:
        assert window_of(gap(start_ns=700 * NS, end_ns=1000 * NS, timeframe_seconds=300)) == (
            600 * NS,
            1200 * NS,
            300,
        )

    @pytest.mark.parametrize("timeframe", [-1, 0])
    def test_a_gap_without_a_timeframe_is_read_as_one_minute(self, timeframe: int) -> None:
        assert window_of(gap(timeframe_seconds=timeframe))[2] == 60

    def test_the_window_always_contains_the_gap(self) -> None:
        g = gap(start_ns=601 * NS + 7, end_ns=1019 * NS + 3)
        start, end, _ = window_of(g)
        assert start <= g.start_ns and g.end_ns <= end


class TestTheJobKey:
    def test_it_names_the_gap_and_its_last_attempt(self) -> None:
        never = gap()
        tried = gap(last_attempt_at=datetime(2026, 11, 6, 11, 0, tzinfo=UTC))
        assert job_key(never) == f"{uuid.UUID(int=7)}:0"
        assert job_key(tried) == f"{uuid.UUID(int=7)}:{int(tried.last_attempt_at.timestamp())}"  # type: ignore[union-attr]
        assert job_key(never) != job_key(tried)


class TestThePayload:
    def test_it_round_trips(self) -> None:
        gap_id = uuid.uuid4()
        assert parse_payload(make_payload(gap_id, demand=True)) == (gap_id, True)
        assert parse_payload(make_payload(gap_id, demand=False)) == (gap_id, False)

    def test_demand_is_only_ever_a_real_true(self) -> None:
        gap_id = str(uuid.uuid4())
        assert parse_payload({"gap_id": gap_id, "demand": "true"})[1] is False
        assert parse_payload({"gap_id": gap_id, "demand": 1})[1] is False
        assert parse_payload({"gap_id": gap_id})[1] is False

    @pytest.mark.parametrize(
        "payload", [{}, {"gap_id": None}, {"gap_id": 5}, {"gap_id": "not-a-uuid"}, {"gap_id": ""}]
    )
    def test_a_payload_without_a_gap_id_is_refused_with_a_plain_reason(
        self, payload: dict[str, Any]
    ) -> None:
        with pytest.raises(GapRepairJobError):
            parse_payload(payload)


def test_the_worker_knows_the_job_and_may_run_it_again_after_a_crash() -> None:
    spec = HANDLERS[GAP_REPAIR_JOB_TYPE]
    assert spec.retry_safe is True
    assert GAP_REPAIR_JOB_TYPE == "market_data.gap_repair"
