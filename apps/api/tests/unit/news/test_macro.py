"""Macro release values and surprises (M9.23): periods, when a consensus may be compared with an
actual, the standardized surprise, and what a release looks like as known at a moment."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from trading_platform.news.macro import (
    MIN_HISTORY,
    MacroError,
    MacroReason,
    Point,
    Surprise,
    assemble,
    latest,
    parse_period,
    standardized,
    surprise,
)

T0 = datetime(2026, 10, 14, 12, 30, tzinfo=UTC)


def point(
    kind: str = "ACTUAL",
    value: str = "3.1",
    *,
    n: int = 0,
    period: str = "2026-09",
    release_period: str | None = None,
    unit: str = "PERCENT",
    sa: str = "SA",
    release_time: datetime = T0,
    observed_at: datetime | None = None,
    source: str = "Bureau",
    series: str = "us.cpi.yoy",
) -> Point:
    return Point(
        value_id=uuid.UUID(int=n + 1),
        series_key=series,
        release_period=release_period or period,
        period=period,
        kind=kind,
        value=Decimal(value),
        unit=unit,
        seasonal_adjustment=sa,
        release_time=release_time,
        observed_at=observed_at or release_time + timedelta(minutes=1),
        source_name=source,
        source_url="https://example.gov/release",
        news_id=None,
        origin="PERSON",
    )


def forecast(value: str = "3.0", **kw: object) -> Point:
    """A consensus taken two hours before the release and recorded an hour before it."""

    return point(
        "CONSENSUS",
        value,
        release_time=T0 - timedelta(hours=2),
        observed_at=T0 - timedelta(hours=1),
        **kw,  # type: ignore[arg-type]
    )


class TestPeriods:
    @pytest.mark.parametrize(
        ("label", "expected"),
        [
            ("2026", ("2026", date(2026, 1, 1), date(2026, 12, 31))),
            ("2026-09", ("2026-09", date(2026, 9, 1), date(2026, 9, 30))),
            ("2026-02", ("2026-02", date(2026, 2, 1), date(2026, 2, 28))),
            ("2028-02", ("2028-02", date(2028, 2, 1), date(2028, 2, 29))),
            ("2026-Q1", ("2026-Q1", date(2026, 1, 1), date(2026, 3, 31))),
            ("2026-Q3", ("2026-Q3", date(2026, 7, 1), date(2026, 9, 30))),
            ("2026-Q4", ("2026-Q4", date(2026, 10, 1), date(2026, 12, 31))),
            ("2026-09-15", ("2026-09-15", date(2026, 9, 15), date(2026, 9, 15))),
            (" 2026-09 ", ("2026-09", date(2026, 9, 1), date(2026, 9, 30))),
        ],
    )
    def test_a_period_is_a_label_and_its_first_and_last_day(
        self, label: str, expected: tuple[str, date, date]
    ) -> None:
        assert parse_period(label) == expected

    @pytest.mark.parametrize(
        "label",
        [
            "",
            "26",
            "2026-13",
            "2026-00",
            "2026-Q5",
            "2026-Q0",
            "2026-02-30",
            "2026/09",
            "2026-9",
            "x",
        ],
    )
    def test_anything_else_is_not_a_period(self, label: str) -> None:
        with pytest.raises(MacroError):
            parse_period(label)


class TestWhenAConsensusMayBeCompared:
    def test_the_surprise_is_the_actual_minus_the_consensus_exactly(self) -> None:
        result = surprise(point(value="0.3"), forecast("0.2"))
        assert result == Surprise(Decimal("0.1"), None)

    def test_a_miss_in_the_other_direction_is_negative(self) -> None:
        assert surprise(point(value="2.9"), forecast("3.2")).value == Decimal("-0.3")

    def test_without_an_actual_or_a_consensus_there_is_no_surprise_and_the_reason_is_said(
        self,
    ) -> None:
        assert surprise(None, point("CONSENSUS")) == Surprise(None, MacroReason.NO_ACTUAL)
        assert surprise(point(), None) == Surprise(None, MacroReason.NO_CONSENSUS)
        assert surprise(None, None).reason is MacroReason.NO_ACTUAL

    def test_a_different_unit_is_not_comparable(self) -> None:
        result = surprise(point(unit="PERCENT"), point("CONSENSUS", unit="BASIS_POINTS"))
        assert result == Surprise(None, MacroReason.UNIT_MISMATCH)

    def test_a_different_seasonal_adjustment_is_not_comparable(self) -> None:
        assert (
            surprise(point(sa="SA"), point("CONSENSUS", sa="NSA")).reason
            is MacroReason.ADJUSTMENT_MISMATCH
        )

    def test_an_unknown_adjustment_is_not_the_same_as_anything_not_even_itself(self) -> None:
        assert (
            surprise(point(sa="UNKNOWN"), point("CONSENSUS", sa="UNKNOWN")).reason
            is MacroReason.ADJUSTMENT_UNKNOWN
        )
        assert (
            surprise(point(sa="SA"), point("CONSENSUS", sa="UNKNOWN")).reason
            is MacroReason.ADJUSTMENT_UNKNOWN
        )

    def test_a_series_with_no_adjustment_compares_with_itself(self) -> None:
        result = surprise(point(sa="NOT_APPLICABLE"), forecast(sa="NOT_APPLICABLE"))
        assert result.value == Decimal("0.1") and result.reason is None

    def test_a_consensus_recorded_after_the_release_is_not_a_forecast(self) -> None:
        late = point("CONSENSUS", observed_at=T0 + timedelta(seconds=1))
        assert surprise(point(), late) == Surprise(None, MacroReason.CONSENSUS_AFTER_RELEASE)

    def test_a_consensus_recorded_at_the_very_moment_of_the_release_still_counts(self) -> None:
        on_time = point("CONSENSUS", "3.0", release_time=T0 - timedelta(hours=1), observed_at=T0)
        assert surprise(point(value="3.1"), on_time).value == Decimal("0.1")

    def test_a_forecast_taken_at_the_very_moment_of_the_release_still_counts(self) -> None:
        at_release = point("CONSENSUS", "3.0", release_time=T0, observed_at=T0 - timedelta(hours=1))
        assert surprise(point(value="3.1"), at_release).value == Decimal("0.1")

    def test_a_forecast_taken_after_the_release_is_not_a_forecast_whenever_it_was_recorded(
        self,
    ) -> None:
        taken_later = point("CONSENSUS", release_time=T0 + timedelta(minutes=5), observed_at=T0)
        assert surprise(point(), taken_later).reason is MacroReason.CONSENSUS_AFTER_RELEASE

    def test_a_zero_surprise_is_a_zero_and_not_a_missing_one(self) -> None:
        result = surprise(point(value="3.1"), forecast("3.1"))
        assert result.value == Decimal("0.0") and result.reason is None


class TestStandardized:
    HISTORY = [Decimal(x) for x in (1, -1, 1, -1, 1, -1, 1, -1)]

    def test_it_is_the_surprise_over_the_sample_deviation_of_the_earlier_ones(self) -> None:
        result = standardized(Surprise(Decimal("2"), None), self.HISTORY)
        # sample deviation of eight ones with alternating signs: sqrt(8 / 7)
        assert result.value == Decimal("1.8708")
        assert result.reason is None and result.history == 8

    def test_it_takes_the_sign_of_the_surprise(self) -> None:
        assert standardized(Surprise(Decimal("-2"), None), self.HISTORY).value == Decimal("-1.8708")

    def test_the_minimum_history_is_eight(self) -> None:
        assert MIN_HISTORY == 8
        short = standardized(Surprise(Decimal("2"), None), self.HISTORY[:7])
        assert (short.value, short.reason, short.history) == (
            None,
            MacroReason.TOO_LITTLE_HISTORY,
            7,
        )
        assert (
            standardized(Surprise(Decimal("2"), None), []).reason is MacroReason.TOO_LITTLE_HISTORY
        )

    def test_a_series_that_has_never_surprised_has_nothing_to_measure_against(self) -> None:
        flat = [Decimal("0.1")] * 8
        assert (
            standardized(Surprise(Decimal("2"), None), flat).reason is MacroReason.ZERO_DISPERSION
        )

    def test_no_surprise_is_no_standardized_one_whatever_the_history(self) -> None:
        result = standardized(Surprise(None, MacroReason.NO_CONSENSUS), self.HISTORY)
        assert (result.value, result.reason) == (None, MacroReason.NO_SURPRISE)


def month(n: int) -> str:
    return f"2025-{n:02d}" if n <= 12 else f"2026-{n - 12:02d}"


def release_points(n: int, actual: str, consensus: str | None, **kw: object) -> list[Point]:
    """The points of the n-th monthly release (released a month after its period, at 12:30)."""

    period = month(n)
    released = datetime(2025, 1, 14, 12, 30, tzinfo=UTC) + timedelta(days=31 * n)
    points = [point("ACTUAL", actual, n=10 * n, period=period, release_time=released, **kw)]  # type: ignore[arg-type]
    if consensus is not None:
        points.append(
            point(
                "CONSENSUS",
                consensus,
                n=10 * n + 1,
                period=period,
                release_time=released - timedelta(days=1),
                observed_at=released - timedelta(hours=2),
                **kw,  # type: ignore[arg-type]
            )
        )
    return points


class TestAReleaseAsKnownThen:
    def surprises(self) -> list[Point]:
        out: list[Point] = []
        for n in range(1, 11):
            actual = "3.1" if n % 2 else "2.9"  # surprises of +0.1 and -0.1 against a 3.0 consensus
            out += release_points(n, actual, "3.0")
        return out

    def test_releases_come_newest_first_with_a_surprise_each(self) -> None:
        found = assemble(self.surprises(), None)
        assert [r.release_period for r in found] == [month(n) for n in range(10, 0, -1)]
        assert all(r.surprise.value is not None for r in found)
        assert found[0].surprise.value == Decimal("-0.1")  # n = 10 is even: 2.9 against 3.0
        assert found[1].surprise.value == Decimal("0.1")

    def test_the_standardized_surprise_waits_for_eight_earlier_ones_and_never_counts_itself(
        self,
    ) -> None:
        found = list(reversed(assemble(self.surprises(), None)))
        assert [r.standardized.history for r in found] == [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]
        assert all(r.standardized.reason is MacroReason.TOO_LITTLE_HISTORY for r in found[:8])
        ninth, tenth = found[8], found[9]
        assert ninth.standardized.value is not None and ninth.standardized.history == 8
        # earlier surprises alternate +0.1/-0.1, so the ninth (+0.1) is 0.1 over sqrt(8/7) * 0.1
        assert ninth.standardized.value == Decimal("0.9354")
        assert tenth.standardized.history == 9
        assert tenth.standardized.value is not None and tenth.standardized.value < 0

    def test_a_view_from_before_a_release_does_not_have_it(self) -> None:
        points = self.surprises()
        third_release = datetime(2025, 1, 14, 12, 30, tzinfo=UTC) + timedelta(days=31 * 3)
        found = assemble(points, third_release + timedelta(minutes=1))
        assert [r.release_period for r in found] == [month(3), month(2), month(1)]
        assert assemble(points, third_release - timedelta(days=40)) == assemble(
            points, third_release - timedelta(days=40)
        )
        before_any = datetime(2025, 1, 1, tzinfo=UTC)
        assert assemble(points, before_any) == []

    def test_a_revised_value_is_a_new_row_and_the_past_keeps_the_old_one(self) -> None:
        points = release_points(1, "3.1", "3.0")
        released = points[0].release_time
        correction = point(
            "ACTUAL",
            "3.2",
            n=99,
            period=month(1),
            release_time=released,
            observed_at=released + timedelta(days=2),
        )
        later = assemble([*points, correction], None)
        assert later[0].actual is not None and later[0].actual.value == Decimal("3.2")
        assert later[0].surprise.value == Decimal("0.2")
        then = assemble([*points, correction], released + timedelta(days=1))
        assert then[0].actual is not None and then[0].actual.value == Decimal("3.1")
        assert then[0].surprise.value == Decimal("0.1")

    def test_the_previous_and_its_revision_belong_to_the_release_that_stated_them(self) -> None:
        points = release_points(2, "3.1", "3.0")
        released = points[0].release_time
        points += [
            point(
                "PREVIOUS",
                "2.9",
                n=50,
                period=month(1),
                release_period=month(2),
                release_time=released,
            ),
            point(
                "REVISED_PREVIOUS",
                "3.0",
                n=51,
                period=month(1),
                release_period=month(2),
                release_time=released,
            ),
        ]
        (release,) = assemble(points, None)
        assert release.previous is not None and release.previous.value == Decimal("2.9")
        assert release.revised_previous is not None and release.revised_previous.value == Decimal(
            "3.0"
        )
        assert release.previous.period == month(1) and release.release_period == month(2)

    def test_a_previous_with_no_actual_is_not_a_release(self) -> None:
        only_previous = point("PREVIOUS", "2.9", period=month(1), release_period=month(2))
        assert assemble([only_previous], None) == []

    def test_the_consensus_that_was_on_record_when_the_number_came_out_is_the_one_used(
        self,
    ) -> None:
        points = release_points(1, "3.1", "3.0")
        released = points[0].release_time
        # an update before the release replaces the first forecast; one written after it does not
        points.append(
            point(
                "CONSENSUS",
                "3.05",
                n=70,
                period=month(1),
                release_time=released - timedelta(hours=1),
                observed_at=released - timedelta(minutes=30),
            )
        )
        points.append(
            point(
                "CONSENSUS",
                "3.10",
                n=71,
                period=month(1),
                release_time=released - timedelta(hours=1),
                observed_at=released + timedelta(hours=3),
            )
        )
        (release,) = assemble(points, None)
        assert release.consensus is not None and release.consensus.value == Decimal("3.05")
        assert release.surprise.value == Decimal("0.05")

    def test_a_consensus_written_only_after_the_release_gives_no_surprise_but_is_shown(
        self,
    ) -> None:
        released = datetime(2026, 10, 14, 12, 30, tzinfo=UTC)
        late = point(
            "CONSENSUS",
            "3.1",
            n=2,
            release_time=released - timedelta(hours=1),
            observed_at=released + timedelta(hours=1),
        )
        (release,) = assemble([point(release_time=released, observed_at=released), late], None)
        assert release.consensus == late
        assert release.surprise == Surprise(None, MacroReason.CONSENSUS_AFTER_RELEASE)

    def test_a_consensus_recorded_at_the_very_moment_of_the_release_is_the_one_in_force(
        self,
    ) -> None:
        points = release_points(1, "3.1", "3.0")
        released = points[0].release_time
        points.append(
            point(
                "CONSENSUS",
                "3.05",
                n=70,
                period=month(1),
                release_time=released - timedelta(hours=1),
                observed_at=released,
            )
        )
        (release,) = assemble(points, None)
        assert release.consensus is not None and release.consensus.value == Decimal("3.05")

    def test_a_release_recorded_late_is_still_in_its_place_by_the_time_it_came_out(self) -> None:
        points = self.surprises()
        in_order = assemble(points, None)
        backwards = assemble(list(reversed(points)), None)
        assert [r.release_period for r in backwards] == [month(n) for n in range(10, 0, -1)]
        assert (
            backwards == in_order
        )  # the history of each is the same whatever order they arrive in
        assert [r.standardized.history for r in reversed(backwards)] == list(range(10))

    def test_releases_that_have_no_surprise_are_not_part_of_anyones_history(self) -> None:
        points: list[Point] = []
        for n in range(1, 12):
            points += release_points(n, "3.1" if n % 2 else "2.9", None if n <= 3 else "3.0")
        newest = assemble(points, None)[0]
        assert newest.release_period == month(11)
        assert newest.standardized.history == 7 and newest.standardized.value is None
        points += release_points(12, "3.1", "3.0")
        newest = assemble(points, None)[0]
        assert newest.standardized.history == 8 and newest.standardized.value is not None

    def test_the_standardized_history_only_uses_surprises_in_the_same_adjustment(self) -> None:
        points: list[Point] = []
        for n in range(1, 10):
            points += release_points(n, "3.1" if n % 2 else "2.9", "3.0", sa="NSA")
        points += release_points(10, "3.1", "3.0", sa="SA")
        newest = assemble(points, None)[0]
        assert newest.standardized.history == 0 and newest.surprise.value == Decimal("0.1")

    def test_the_standardized_history_only_uses_surprises_in_the_same_unit(self) -> None:
        points: list[Point] = []
        for n in range(1, 10):  # nine releases in basis points, then one in percent
            points += release_points(n, "3.1" if n % 2 else "2.9", "3.0", unit="BASIS_POINTS")
        points += release_points(10, "3.1", "3.0", unit="PERCENT")
        newest = assemble(points, None)[0]
        assert (
            newest.standardized.reason is MacroReason.TOO_LITTLE_HISTORY
            and newest.standardized.history == 0
        )

    def test_nothing_is_a_release_in_an_empty_series(self) -> None:
        assert assemble([], None) == []

    def test_latest_is_the_row_recorded_last_by_the_moment(self) -> None:
        old = point(n=1, observed_at=T0)
        new = point(n=2, value="3.3", observed_at=T0 + timedelta(days=1))
        assert latest([old, new], None) == new
        assert latest([old, new], T0 + timedelta(hours=1)) == old
        assert latest([old, new], T0 - timedelta(hours=1)) is None
        assert latest([], None) is None
