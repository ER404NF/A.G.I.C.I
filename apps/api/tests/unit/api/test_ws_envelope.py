"""M1.14: the WebSocket message envelope contract — established ahead
of the actual (still-blocked, needs auth) `/api/v1/ws/system` endpoint.
"""

import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from trading_platform.api.ws_envelope import WSEnvelope, build_system_hello_envelope


def test_envelope_matches_the_spec_shape_exactly() -> None:
    envelope = WSEnvelope(
        type="system.hello",
        event_id="11111111-1111-1111-1111-111111111111",
        occurred_at=datetime(2026, 9, 10, 8, 0, 0, tzinfo=UTC),
        payload={"connection_id": "22222222-2222-2222-2222-222222222222"},
    )
    assert envelope.model_dump() == {
        "version": 1,
        "type": "system.hello",
        "event_id": "11111111-1111-1111-1111-111111111111",
        "occurred_at": datetime(2026, 9, 10, 8, 0, 0, tzinfo=UTC),
        "payload": {"connection_id": "22222222-2222-2222-2222-222222222222"},
    }


def test_envelope_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        WSEnvelope(
            type="system.hello",
            event_id="x",
            occurred_at=datetime.now(UTC),
            payload={},
            unexpected="not allowed",
        )


def test_envelope_rejects_naive_occurred_at() -> None:
    with pytest.raises(ValidationError, match="timezone-aware"):
        WSEnvelope(
            type="system.hello",
            event_id="x",
            occurred_at=datetime(2026, 9, 10, 8, 0, 0),  # naive
            payload={},
        )


def test_build_system_hello_envelope_has_the_expected_type_and_payload() -> None:
    now = datetime.now(UTC)
    envelope = build_system_hello_envelope(connection_id="conn-123", occurred_at=now)

    assert envelope.version == 1
    assert envelope.type == "system.hello"
    assert envelope.occurred_at == now
    assert envelope.payload == {"connection_id": "conn-123"}
    assert uuid.UUID(envelope.event_id)  # opaque UUID, per M1.16.3


def test_build_system_hello_envelope_generates_a_fresh_event_id_each_time() -> None:
    now = datetime.now(UTC)
    first = build_system_hello_envelope(connection_id="conn-123", occurred_at=now)
    second = build_system_hello_envelope(connection_id="conn-123", occurred_at=now)
    assert first.event_id != second.event_id
