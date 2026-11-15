"""M1.15/M1.26.1: job state-transition rules — a required *unit* test
per M1.26.1's own test-layer list, deliberately independent of any
database (unlike M1.15.2's real `SKIP LOCKED` claim algorithm).
"""

import pytest

from trading_platform.db.models.job import JOB_STATUSES
from trading_platform.jobs.schemas import (
    InvalidJobStateTransition,
    JobStatus,
    can_requeue_after_lease_expiry,
    can_transition,
    require_transition,
)


def test_job_status_values_match_the_jobs_table_check_constraint() -> None:
    """The pure state machine and the DB model's CHECK constraint must
    never silently drift apart."""
    assert {status.value for status in JobStatus} == set(JOB_STATUSES)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (JobStatus.QUEUED, JobStatus.RUNNING),
        (JobStatus.QUEUED, JobStatus.CANCELLED),
        (JobStatus.RUNNING, JobStatus.SUCCEEDED),
        (JobStatus.RUNNING, JobStatus.FAILED),
        (JobStatus.RUNNING, JobStatus.QUEUED),
    ],
)
def test_allowed_transitions(current: JobStatus, target: JobStatus) -> None:
    assert can_transition(current, target) is True
    require_transition(current, target)  # must not raise


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (JobStatus.QUEUED, JobStatus.SUCCEEDED),
        (JobStatus.QUEUED, JobStatus.FAILED),
        (JobStatus.SUCCEEDED, JobStatus.RUNNING),
        (JobStatus.SUCCEEDED, JobStatus.QUEUED),
        (JobStatus.FAILED, JobStatus.RUNNING),
        (JobStatus.FAILED, JobStatus.QUEUED),
        (JobStatus.CANCELLED, JobStatus.RUNNING),
        (JobStatus.CANCELLED, JobStatus.QUEUED),
        (JobStatus.RUNNING, JobStatus.CANCELLED),
    ],
)
def test_disallowed_transitions(current: JobStatus, target: JobStatus) -> None:
    assert can_transition(current, target) is False
    with pytest.raises(InvalidJobStateTransition):
        require_transition(current, target)


def test_no_status_ever_transitions_out_of_a_terminal_state() -> None:
    for terminal in (JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED):
        for target in JobStatus:
            assert can_transition(terminal, target) is False


def test_can_requeue_after_lease_expiry_requires_retry_safety() -> None:
    assert can_requeue_after_lease_expiry(attempt_count=0, max_attempts=3, retry_safe=True) is True
    assert (
        can_requeue_after_lease_expiry(attempt_count=0, max_attempts=3, retry_safe=False) is False
    )


def test_can_requeue_after_lease_expiry_requires_attempts_remaining() -> None:
    assert can_requeue_after_lease_expiry(attempt_count=2, max_attempts=3, retry_safe=True) is True
    assert can_requeue_after_lease_expiry(attempt_count=3, max_attempts=3, retry_safe=True) is False
    assert can_requeue_after_lease_expiry(attempt_count=4, max_attempts=3, retry_safe=True) is False
