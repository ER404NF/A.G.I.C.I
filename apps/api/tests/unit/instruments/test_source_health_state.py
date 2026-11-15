"""M3.15 derived health states (pure)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from trading_platform.instruments.enums import SourceHealthState as S
from trading_platform.instruments.source_health import HealthRow, effective_state

NOW = datetime(2026, 9, 21, 8, 0, tzinfo=UTC)
DAY = timedelta(days=1)


def _row(state: str, success_ago: timedelta | None) -> HealthRow:
    return HealthRow(state, NOW, None if success_ago is None else NOW - success_ago)


def test_no_row_is_never_synced_or_disabled() -> None:
    assert effective_state(None, now=NOW, stale_after=DAY) is S.NEVER_SYNCED
    assert effective_state(None, now=NOW, stale_after=DAY, configured=False) is S.DISABLED


def test_healthy_becomes_stale_only_after_its_window() -> None:
    assert effective_state(_row("HEALTHY", DAY / 2), now=NOW, stale_after=DAY) is S.HEALTHY
    assert effective_state(_row("HEALTHY", DAY * 2), now=NOW, stale_after=DAY) is S.STALE
    assert effective_state(_row("HEALTHY", DAY * 99), now=NOW, stale_after=None) is S.HEALTHY


def test_failed_and_blocked_are_reported_as_recorded_even_when_old() -> None:
    assert effective_state(_row("FAILED", DAY * 9), now=NOW, stale_after=DAY) is S.FAILED
    assert effective_state(_row("BLOCKED", DAY * 9), now=NOW, stale_after=DAY) is S.BLOCKED


def test_healthy_without_any_success_is_never_synced_and_unconfigured_is_disabled() -> None:
    assert effective_state(_row("HEALTHY", None), now=NOW, stale_after=DAY) is S.NEVER_SYNCED
    assert (
        effective_state(_row("HEALTHY", DAY / 2), now=NOW, stale_after=DAY, configured=False)
        is S.DISABLED
    )
