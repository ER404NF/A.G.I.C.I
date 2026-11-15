"""M1.16.3: opaque UUID-based ID constructors."""

import uuid

from trading_platform.core.ids import new_id, new_request_id


def test_new_id_is_a_valid_uuid4_string() -> None:
    value = new_id()
    parsed = uuid.UUID(value)
    assert parsed.version == 4
    assert str(parsed) == value


def test_new_id_is_unique_across_calls() -> None:
    assert new_id() != new_id()


def test_new_request_id_is_also_a_valid_uuid4() -> None:
    value = new_request_id()
    assert uuid.UUID(value).version == 4
