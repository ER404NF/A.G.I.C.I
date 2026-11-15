"""Server-sent events for a run (M10.51, M10.100): one text frame per run event.

The frame is ``event: <type>`` and ``data: <JSON>``, preceded by ``id: <sequence>`` when the event
has one (so a client that reconnects can say where it stopped); the JSON is the event's own form
(``runs.event_to_dict``) with every non-ASCII character escaped, so a frame is always lines of ASCII
and nothing in an answer or a title can end the frame early or start another.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from trading_platform.assistant.runs import RunEvent, event_to_dict


def format_sse(event: RunEvent | Mapping[str, Any]) -> str:
    """The frame of an event, or of an event already in its JSON form (a numbered one)."""

    body = dict(event) if isinstance(event, Mapping) else event_to_dict(event)
    data = json.dumps(body, ensure_ascii=True, separators=(",", ":"))
    sequence = body.get("sequence")
    ident = f"id: {sequence}\n" if isinstance(sequence, int) else ""
    return f"{ident}event: {body['type']}\ndata: {data}\n\n"
