"""M1.23: the audit event catalog and pure construction."""

import uuid
from datetime import UTC, datetime

import pytest

from trading_platform.audit.service import AuditEventName, build_audit_event


def test_all_nine_m1_audit_events_are_present() -> None:
    required = {
        "owner.created",
        "login.succeeded",
        "login.failed",
        "logout",
        "session.revoked",
        "csrf.rejected",
        "job.created",
        "job.cancelled",
        "configuration.security_violation",
        # documented extension (not one of the 9 required): password recovery
        "owner.recovered",
    }
    # M1's set plus the documented extensions (owner.recovered, M3 candidate review, and the M9
    # decisions a person records: a news status change, an event-link correction and an alias
    # added or ended, a calendar entry recorded, a discovery query added or changed and a macro
    # value recorded, ADR-0033/0037/0040/0041/0048/0050)
    assert required <= {event.value for event in AuditEventName}
    extensions = {event.value for event in AuditEventName} - required
    assert extensions == {
        # physical exposure (ADR-0105): switched on or off, holdings changed, an owner match decided
        # or undone; the entries carry no holding or owner name
        "exposure.holdings_changed",
        "exposure.match_confirmed",
        "exposure.match_undone",
        "exposure.switched",
        "instrument.candidate_approved",
        "instrument.candidate_rejected",
        "instrument.lifecycle_set",
        "news.status_recorded",
        "news.link_added",
        "news.link_retracted",
        "news.alias_added",
        "news.alias_retired",
        "news.schedule_recorded",
        "news.discovery_query_added",
        "news.discovery_query_changed",
        "news.macro_value_recorded",
        # the desktop app, ADR-0103
        "owner.create_rejected",
        "owner.recovery_rejected",
        "setup.keys_saved",
        "setup.keys_removed",
        "app.restart_requested",
    }


@pytest.mark.parametrize(
    ("event", "expected_category", "expected_operation"),
    [
        (AuditEventName.OWNER_CREATED, "owner", "created"),
        (AuditEventName.LOGIN_SUCCEEDED, "login", "succeeded"),
        (AuditEventName.LOGIN_FAILED, "login", "failed"),
        (AuditEventName.SESSION_REVOKED, "session", "revoked"),
        (AuditEventName.CSRF_REJECTED, "csrf", "rejected"),
        (AuditEventName.JOB_CREATED, "job", "created"),
        (AuditEventName.JOB_CANCELLED, "job", "cancelled"),
        (AuditEventName.NEWS_STATUS_RECORDED, "news", "status_recorded"),
        (AuditEventName.NEWS_LINK_ADDED, "news", "link_added"),
        (AuditEventName.NEWS_LINK_RETRACTED, "news", "link_retracted"),
        (AuditEventName.NEWS_ALIAS_ADDED, "news", "alias_added"),
        (AuditEventName.NEWS_ALIAS_RETIRED, "news", "alias_retired"),
        (AuditEventName.NEWS_SCHEDULE_RECORDED, "news", "schedule_recorded"),
        (AuditEventName.NEWS_DISCOVERY_QUERY_ADDED, "news", "discovery_query_added"),
        (AuditEventName.NEWS_DISCOVERY_QUERY_CHANGED, "news", "discovery_query_changed"),
        (AuditEventName.NEWS_MACRO_VALUE_RECORDED, "news", "macro_value_recorded"),
        (
            AuditEventName.CONFIGURATION_SECURITY_VIOLATION,
            "configuration",
            "security_violation",
        ),
    ],
)
def test_dotted_event_names_split_into_category_and_operation(
    event: AuditEventName, expected_category: str, expected_operation: str
) -> None:
    record = build_audit_event(
        event,
        occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
        outcome="success",
        severity="info",
        actor_type="user",
    )
    assert record.category == expected_category
    assert record.operation == expected_operation


def test_logout_has_no_dot_so_category_and_operation_are_both_the_whole_name() -> None:
    record = build_audit_event(
        AuditEventName.LOGOUT,
        occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
        outcome="success",
        severity="info",
        actor_type="user",
    )
    assert record.category == "logout"
    assert record.operation == "logout"


def test_build_audit_event_populates_all_fields() -> None:
    actor_id = uuid.uuid4()
    record = build_audit_event(
        AuditEventName.LOGIN_FAILED,
        occurred_at=datetime(2026, 3, 1, 12, tzinfo=UTC),
        outcome="failure",
        severity="warning",
        actor_type="user",
        actor_user_id=actor_id,
        request_id="req-123",
        resource_type="user",
        resource_id=str(actor_id),
        ip_hash="deadbeef",
    )
    assert record.actor_user_id == actor_id
    assert record.request_id == "req-123"
    assert record.resource_type == "user"
    assert record.resource_id == str(actor_id)
    assert record.ip_hash == "deadbeef"
    assert record.outcome == "failure"
    assert record.severity == "warning"
    assert record.actor_type == "user"
    assert isinstance(record.id, uuid.UUID)


def test_build_audit_event_rejects_a_naive_occurred_at() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        build_audit_event(
            AuditEventName.LOGOUT,
            occurred_at=datetime(2026, 1, 1),
            outcome="success",
            severity="info",
            actor_type="user",
        )


def test_build_audit_event_defaults_metadata_to_empty_dict() -> None:
    record = build_audit_event(
        AuditEventName.LOGOUT,
        occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
        outcome="success",
        severity="info",
        actor_type="user",
    )
    assert record.metadata_ == {}


def test_build_audit_event_scrubs_secret_like_metadata_fields() -> None:
    record = build_audit_event(
        AuditEventName.LOGIN_FAILED,
        occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
        outcome="failure",
        severity="warning",
        actor_type="user",
        metadata={"password": "hunter2", "attempted_email": "user@example.com"},
    )
    assert record.metadata_ == {
        "password": "<redacted>",
        "attempted_email": "user@example.com",
    }
