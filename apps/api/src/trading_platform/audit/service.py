"""Audit event catalog + pure construction (M1.23).

Source: spec/milestones/M01.md, M1.23 (Audit log policy). Audit events
are separate from ordinary debug/application logs (M1.19) —
security-sensitive state changes, not general observability.

This module only *constructs* an ``AuditEvent`` ORM instance; it never
persists one. Persisting audit rows "in the same transaction as the
state change" (M1.23's own rule) is the calling service's job — see
``auth/service.py`` and ``cli.py``'s ``create-owner``, which add the
event to the same session they commit.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from trading_platform.core.logging import scrub_secret_like_fields
from trading_platform.db.models.audit_event import AuditEvent


class AuditEventName(StrEnum):
    """The 9 M1-required audit events (M1.23).

    Later milestones extend this table with strategy.*/risk.*/
    broker.*/order.*/kill_switch.* events — deliberately not modeled
    here yet; those milestones haven't defined their own scope, and
    adding placeholder members now would be guessing at it.
    """

    OWNER_CREATED = "owner.created"
    # Not one of M1.23's 9 required events: a documented extension so a
    # `create-owner --recover` password reset is never recorded as a
    # fresh creation.
    OWNER_RECOVERED = "owner.recovered"
    LOGIN_SUCCEEDED = "login.succeeded"
    LOGIN_FAILED = "login.failed"
    LOGOUT = "logout"
    SESSION_REVOKED = "session.revoked"
    CSRF_REJECTED = "csrf.rejected"
    JOB_CREATED = "job.created"
    JOB_CANCELLED = "job.cancelled"
    # M3: a person reviewing a reconciliation candidate is an auditable decision
    INSTRUMENT_CANDIDATE_APPROVED = "instrument.candidate_approved"
    INSTRUMENT_CANDIDATE_REJECTED = "instrument.candidate_rejected"
    INSTRUMENT_LIFECYCLE_SET = "instrument.lifecycle_set"
    # M9: a person recording that a source corrected, retracted or removed an item, and a person
    # correcting which company or instrument an event is about, are auditable decisions (M9.17)
    NEWS_STATUS_RECORDED = "news.status_recorded"
    NEWS_LINK_ADDED = "news.link_added"
    NEWS_LINK_RETRACTED = "news.link_retracted"
    # M9.19: the alias registry decides which names tie text to a company, so a person adding or
    # ending a name is an auditable decision
    NEWS_ALIAS_ADDED = "news.alias_added"
    NEWS_ALIAS_RETIRED = "news.alias_retired"
    # M9.22: a person recording or changing what the calendar says is an auditable decision
    NEWS_SCHEDULE_RECORDED = "news.schedule_recorded"
    # M9.8, M9.30: what discovery asks GDELT is a configuration a person (or, for research, an AI
    # through a person's tool) sets; each change is auditable
    NEWS_DISCOVERY_QUERY_ADDED = "news.discovery_query_added"
    NEWS_DISCOVERY_QUERY_CHANGED = "news.discovery_query_changed"
    # M9.23: a person recording a macro value (an official number or a consensus) is an auditable
    # decision, and the one that says who wrote a consensus
    NEWS_MACRO_VALUE_RECORDED = "news.macro_value_recorded"
    # First-run setup in the desktop app: a refused owner creation, keys saved or removed (names
    # only, never values) and a restart asked for by the owner
    OWNER_CREATE_REJECTED = "owner.create_rejected"
    OWNER_RECOVERY_REJECTED = "owner.recovery_rejected"
    SETUP_KEYS_SAVED = "setup.keys_saved"
    SETUP_KEYS_REMOVED = "setup.keys_removed"
    APP_RESTART_REQUESTED = "app.restart_requested"
    # ADR-0105: turning collection on or off, and changes to holdings and owner matches. Counts and
    # row IDs only: a holding or an owner name is never written to the audit log
    EXPOSURE_SWITCHED = "exposure.switched"
    EXPOSURE_HOLDINGS_CHANGED = "exposure.holdings_changed"
    EXPOSURE_MATCH_CONFIRMED = "exposure.match_confirmed"
    EXPOSURE_MATCH_UNDONE = "exposure.match_undone"
    CONFIGURATION_SECURITY_VIOLATION = "configuration.security_violation"


def _category_and_operation(event: AuditEventName) -> tuple[str, str]:
    """Split a dotted event name into ``(category, operation)``.

    An event name with no dot (only ``logout`` in the M1 set) uses the
    whole name for both fields — the spec doesn't define a finer split
    for it, and inventing one (e.g. grouping it under an unstated
    "auth" category alongside ``login.*``) would be an assumption this
    module shouldn't make silently.
    """

    name = event.value
    if "." in name:
        category, operation = name.split(".", 1)
        return category, operation
    return name, name


def build_audit_event(
    event: AuditEventName,
    *,
    occurred_at: datetime,
    outcome: str,
    severity: str,
    actor_type: str,
    actor_user_id: uuid.UUID | None = None,
    request_id: str | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    ip_hash: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> AuditEvent:
    """Construct (never persists) an ``AuditEvent`` row for one of the
    M1-required events.

    ``occurred_at`` must come from an injected ``Clock`` (M1.16.1) at
    the call site, not ``datetime.now()`` here — this function only
    validates that whatever it's given is timezone-aware (M1.16.2).

    ``metadata`` is scrubbed of secret-looking fields (M1.6.4) before
    being attached: M1.23 — "no secrets or raw broker payloads" belong
    in audit metadata.
    """

    if occurred_at.tzinfo is None:
        raise ValueError("occurred_at must be timezone-aware (M1.16.2 UTC storage)")

    category, operation = _category_and_operation(event)
    scrubbed_metadata = scrub_secret_like_fields(metadata) if metadata else {}

    return AuditEvent(
        id=uuid.uuid4(),
        occurred_at=occurred_at,
        request_id=request_id,
        actor_user_id=actor_user_id,
        actor_type=actor_type,
        category=category,
        operation=operation,
        resource_type=resource_type,
        resource_id=resource_id,
        outcome=outcome,
        severity=severity,
        ip_hash=ip_hash,
        metadata_=scrubbed_metadata,
    )
