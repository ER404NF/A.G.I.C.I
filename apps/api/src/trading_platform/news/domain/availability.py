"""When news was available to the system (M9.14), and the check that keeps research honest.

For news we collected live, it was available the moment we first observed it, whatever the publisher
claimed: ``available_to_system_at = first_observed_at``. For history imported without a real
observation time there is no such moment, so a RECONSTRUCTED availability time must be supplied
explicitly and the item is labelled RECONSTRUCTED: every dataset or backtest that uses one has to
say so.

The anti-lookahead assertion is a hard failure, not a warning (M9.14: "FAIL DATASET BUILD"):
no input to a decision made at time T may have been available after T.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class AvailabilityQuality(StrEnum):
    LIVE = "LIVE"  # we really observed it then
    RECONSTRUCTED = "RECONSTRUCTED"  # an explicitly labelled estimate


@dataclass(frozen=True)
class Availability:
    available_at: datetime
    quality: AvailabilityQuality


class LeakageError(Exception):
    """A dataset would use something that was not available at its decision time."""


def _aware(value: datetime, name: str) -> datetime:
    if value.tzinfo is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value


def availability_for(
    *, first_observed_at: datetime, reconstructed_at: datetime | None = None
) -> Availability:
    """Live items are available at first observation. When ``reconstructed_at`` is given the item
    came from a historical import and the supplied time is used, labelled RECONSTRUCTED."""

    if reconstructed_at is not None:
        return Availability(
            _aware(reconstructed_at, "reconstructed_at"), AvailabilityQuality.RECONSTRUCTED
        )
    return Availability(_aware(first_observed_at, "first_observed_at"), AvailabilityQuality.LIVE)


def assert_no_lookahead(inputs: Iterable[tuple[str, datetime]], decision_time: datetime) -> None:
    """Raise ``LeakageError`` naming every input available after ``decision_time``."""

    cutoff = _aware(decision_time, "decision_time")
    late = [name for name, available_at in inputs if _aware(available_at, name) > cutoff]
    if late:
        shown = ", ".join(late[:5]) + (f" and {len(late) - 5} more" if len(late) > 5 else "")
        raise LeakageError(
            f"look-ahead: {len(late)} input(s) were not available at {cutoff.isoformat()}: {shown}"
        )


def labelled(items: Iterable[Availability]) -> AvailabilityQuality:
    """The label a dataset must carry: RECONSTRUCTED as soon as any input is."""

    for item in items:
        if item.quality is AvailabilityQuality.RECONSTRUCTED:
            return AvailabilityQuality.RECONSTRUCTED
    return AvailabilityQuality.LIVE
