"""M1.16.1/M1.16.2: clock abstraction and UTC-only storage."""

from datetime import UTC, datetime, timedelta

import pytest

from trading_platform.core.clock import Clock, FrozenClock, SystemClock


def test_system_clock_returns_timezone_aware_utc_now() -> None:
    clock: Clock = SystemClock()
    before = datetime.now(UTC)
    result = clock.now()
    after = datetime.now(UTC)
    assert result.tzinfo is not None
    assert result.utcoffset() == timedelta(0)
    assert before <= result <= after


def test_frozen_clock_returns_the_same_instant_repeatedly() -> None:
    fixed = datetime(2026, 1, 1, tzinfo=UTC)
    clock: Clock = FrozenClock(fixed)
    assert clock.now() == fixed
    assert clock.now() == fixed


def test_frozen_clock_rejects_naive_datetime() -> None:
    with pytest.raises(ValueError, match="naive datetimes"):
        FrozenClock(datetime(2026, 1, 1))


def test_frozen_clock_set_rejects_naive_datetime() -> None:
    clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
    with pytest.raises(ValueError, match="naive datetimes"):
        clock.set(datetime(2026, 1, 2))


def test_frozen_clock_advance_moves_time_forward_deterministically() -> None:
    clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
    clock.advance(timedelta(days=1, hours=2))
    assert clock.now() == datetime(2026, 1, 2, 2, tzinfo=UTC)


def test_frozen_clock_set_replaces_the_instant() -> None:
    clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
    clock.set(datetime(2030, 6, 1, tzinfo=UTC))
    assert clock.now() == datetime(2030, 6, 1, tzinfo=UTC)
