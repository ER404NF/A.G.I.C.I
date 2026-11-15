"""WebSocket message envelope contract (M1.14).

Source: spec/milestones/M01.md, M1.14 (WebSocket foundation): "M1 does
not stream prices yet, but it must establish the connection contract
for future milestones... Future market/news events must reuse this
envelope rather than invent new top-level shapes." This module is
exactly that contract — established ahead of the full feature, the
same way M1.17's error codes and M1.19's `LogEvent` catalog were.

The `WS /api/v1/ws/system` endpoint that speaks this contract lives in
`api/system_ws.py` (authenticated users only, per M1.14).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator

from trading_platform.core.ids import new_id


class WSEnvelope(BaseModel):
    """The one top-level shape every WebSocket message must use (M1.14).
    Field names and the ``version``/``type``/``event_id``/``occurred_at``/
    ``payload`` shape follow the spec's own example verbatim.
    """

    model_config = ConfigDict(extra="forbid")

    version: int = 1
    type: str
    event_id: str
    occurred_at: datetime
    payload: dict[str, Any]

    @field_validator("occurred_at")
    @classmethod
    def _occurred_at_must_be_timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("occurred_at must be timezone-aware (M1.16.2 UTC storage)")
        return value


def build_system_hello_envelope(*, connection_id: str, occurred_at: datetime) -> WSEnvelope:
    """The exact first message a client receives after a successful
    connection (M1.14's ``system.hello`` example)."""

    return WSEnvelope(
        type="system.hello",
        event_id=new_id(),
        occurred_at=occurred_at,
        payload={"connection_id": connection_id},
    )


def build_system_heartbeat_envelope(*, connection_id: str, occurred_at: datetime) -> WSEnvelope:
    """The periodic server->client liveness message (M1.14: "server
    sends a heartbeat/system message every configured interval")."""

    return WSEnvelope(
        type="system.heartbeat",
        event_id=new_id(),
        occurred_at=occurred_at,
        payload={"connection_id": connection_id},
    )


def build_system_pong_envelope(*, connection_id: str, occurred_at: datetime) -> WSEnvelope:
    """The reply to a client ``{"type": "ping"}`` (M1.14: "or responds to ping")."""

    return WSEnvelope(
        type="system.pong",
        event_id=new_id(),
        occurred_at=occurred_at,
        payload={"connection_id": connection_id},
    )


def build_system_resync_envelope(*, occurred_at: datetime) -> WSEnvelope:
    """Tells a client it missed events (its bounded queue overflowed): refetch, do not patch."""

    return WSEnvelope(type="system.resync", event_id=new_id(), occurred_at=occurred_at, payload={})


def build_market_event_created_envelope(
    *,
    event_id: str,
    event_type: str,
    first_observed_at: datetime,
    persisted_at: datetime,
    instrument_ids: list[str],
) -> WSEnvelope:
    """M9.27: a market event was created. The spec's ``market_event_created`` is dotted like every
    other envelope type (``market_event.created``). The message names the event and says when this
    system first knew of it and which instruments it concerns; it carries no article text, so the
    browser refetches from the REST API. ``persisted_at`` (not in the spec's example) is when the
    row was written, which is what the envelope's ``occurred_at`` is and what the delivery latency
    is measured from."""

    return WSEnvelope(
        type="market_event.created",
        event_id=new_id(),
        occurred_at=persisted_at,
        payload={
            "event_id": event_id,
            "event_type": event_type,
            "first_observed_at": first_observed_at.isoformat(),
            "persisted_at": persisted_at.isoformat(),
            "instrument_ids": instrument_ids,
        },
    )


def build_drawing_changed_envelope(
    *,
    drawing_id: str,
    instrument_id: str,
    version: int,
    operation: str,
    occurred_at: datetime,
) -> WSEnvelope:
    """M7.87: another tab or device changed a drawing. The type is dotted like every other
    envelope type (the spec's ``drawing_changed`` becomes ``drawing.changed``). Other tabs refetch
    the canonical object; the message carries no drawing content."""

    return WSEnvelope(
        type="drawing.changed",
        event_id=new_id(),
        occurred_at=occurred_at,
        payload={
            "drawing_id": drawing_id,
            "instrument_id": instrument_id,
            "version": version,
            "operation": operation,
        },
    )
