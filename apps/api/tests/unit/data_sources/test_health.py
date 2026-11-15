from datetime import UTC, datetime

from trading_platform.data_sources.health import check_health


def test_check_health_reports_up_on_success() -> None:
    clock_values = iter([0.0, 0.01])
    health = check_health(
        ping=lambda: None,
        clock=lambda: next(clock_values),
        now=lambda: datetime(2026, 9, 10, tzinfo=UTC),
    )
    assert health.status == "UP"
    assert health.error is None
    assert health.latency_ms == 10.0


def test_check_health_reports_down_on_exception_without_raising() -> None:
    def failing_ping() -> None:
        raise RuntimeError("connection refused")

    health = check_health(ping=failing_ping, now=lambda: datetime(2026, 9, 10, tzinfo=UTC))
    assert health.status == "DOWN"
    assert "connection refused" in health.error


def test_check_health_reports_degraded_when_quota_exhausted() -> None:
    health = check_health(
        ping=lambda: None,
        rate_limit_remaining=0,
        now=lambda: datetime(2026, 9, 10, tzinfo=UTC),
    )
    assert health.status == "DEGRADED"
