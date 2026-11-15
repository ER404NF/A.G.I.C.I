"""A person's lifecycle decision for one instrument (M3.8.3, M3.18).

Absence from a directory is never proof of delisting, so reconciliation only ever sets the
reversible INACTIVE. DELISTED (and SUSPENDED) come from here: an operator who has confirmed the
fact says so, with a reason, and the decision is a status event plus an audit event. The
instrument keeps its UUID, aliases and watchlist items (history stays resolvable); reconciliation
then reports a re-listing of a DELISTED symbol as a warning instead of reactivating it.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.audit.repository import AuditRepository
from trading_platform.audit.service import AuditEventName, build_audit_event
from trading_platform.instruments.enums import LifecycleStatus, StatusEventType
from trading_platform.instruments.models import Instrument, InstrumentStatusEvent

OPERATOR_SOURCE_ID = "operator"
SETTABLE = (
    LifecycleStatus.ACTIVE,
    LifecycleStatus.INACTIVE,
    LifecycleStatus.SUSPENDED,
    LifecycleStatus.DELISTED,
)
_EVENT_FOR = {
    LifecycleStatus.ACTIVE: StatusEventType.ACTIVATED,
    LifecycleStatus.INACTIVE: StatusEventType.DEACTIVATED,
    LifecycleStatus.DELISTED: StatusEventType.DELISTED,
    LifecycleStatus.SUSPENDED: StatusEventType.UNKNOWN_CHANGE,
}
MAX_REASON = 500


class LifecycleError(Exception):
    """Unknown instrument, unsupported status, or a missing reason."""


async def set_lifecycle(
    session: AsyncSession,
    instrument_id: uuid.UUID,
    status: LifecycleStatus,
    *,
    reason: str,
    now: datetime,
) -> LifecycleStatus:
    """Returns the PREVIOUS status. A no-op (same status) writes nothing."""

    if status not in SETTABLE:
        raise LifecycleError(f"{status.value} cannot be set by hand")
    reason = reason.strip()
    if not reason:
        raise LifecycleError("a reason is required")
    instrument = await session.get(Instrument, instrument_id)
    if instrument is None:
        raise LifecycleError(f"unknown instrument {instrument_id}")
    previous = LifecycleStatus(instrument.lifecycle_status)
    if previous is status:
        return previous

    instrument.lifecycle_status = status.value
    instrument.updated_at = now
    session.add(
        InstrumentStatusEvent(
            instrument_id=instrument_id,
            event_type=_EVENT_FOR[status].value,
            effective_at=None,  # the true effective date is not known; never fabricated
            observed_at=now,
            source_id=OPERATOR_SOURCE_ID,
            details={
                "kind": "MANUAL_LIFECYCLE",
                "from": previous.value,
                "to": status.value,
                "reason": reason[:MAX_REASON],
            },
        )
    )
    AuditRepository(session).add(
        build_audit_event(
            AuditEventName.INSTRUMENT_LIFECYCLE_SET,
            occurred_at=now,
            outcome="success",
            severity="info",
            actor_type="cli",
            resource_type="instrument",
            resource_id=str(instrument_id),
            metadata={
                "symbol": instrument.display_symbol,
                "from": previous.value,
                "to": status.value,
                "reason": reason[:MAX_REASON],
            },
        )
    )
    await session.flush()
    return previous
