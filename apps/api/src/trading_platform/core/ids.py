"""Opaque ID constructors (M1.16.3).

Source: spec/milestones/M01.md, M1.16.3 (IDs): use UUIDs for M1 objects;
never expose sequential database IDs through public APIs. Every
string-typed identifier constructed at the API/observability layer
(request IDs, WebSocket envelope event IDs) is built here rather than
by scattering ``uuid.uuid4()`` calls, so that rule has one enforcement
point for those.

``db/models/*.py``'s ORM primary keys (``users.id``, `auth_sessions.id`
etc.) deliberately call ``uuid.uuid4`` directly as their
``mapped_column(default=...)`` instead of going through ``new_id()``
here — SQLAlchemy's native ``Uuid`` column type needs a callable
returning a ``uuid.UUID`` *object*, while ``new_id()`` returns its
*string* form for JSON/log-friendly use elsewhere. Both paths produce
the same opaque, non-sequential UUID4 the spec requires; this is a
type-shape split, not a second enforcement point drifting from this
one.
"""

from __future__ import annotations

import uuid


def new_id() -> str:
    """A new opaque identifier for an M1 object (UUID4, string form)."""

    return str(uuid.uuid4())


def new_request_id() -> str:
    """Used when no trusted incoming ``X-Request-ID`` is present (M1.18)."""

    return new_id()
