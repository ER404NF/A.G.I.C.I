"""``/api/v1/ai/runs``: reading a run again and stopping it (M10.52, M10.100, M10.101).

A run belongs to the server, not to the connection that started it (``assistant/run_manager.py``).
If that connection drops, the run goes on for as long as its own bounds allow, and the page picks it
up again here: ``GET /ai/runs/{run_id}/events?after=N`` replays what it missed (events with a
sequence above N) and then follows the run to its end. Nothing here starts a model run, so
reconnecting can never create a second one. ``POST /ai/runs/{run_id}/cancel`` stops it: the model's
stream is closed, no further tool runs and the run is recorded CANCELLED.

Owner-only; the cancel also needs CSRF. A run that belongs to someone else, or that has been
forgotten (finished runs are kept five minutes), is a 404, the same for both.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict

from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.api.routes.ai import SSE_HEADERS, get_run_manager, sse_frames
from trading_platform.assistant.run_manager import ActiveRun, RunManager
from trading_platform.auth.dependencies import require_csrf, require_owner
from trading_platform.db.models.user import User

router = APIRouter(prefix="/ai/runs", tags=["ai"])

Owner = Annotated[User, Depends(require_owner)]
Manager = Annotated[RunManager, Depends(get_run_manager)]
Csrf = Depends(require_csrf)


class CancelOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: uuid.UUID
    # STOPPED: it was running and now has ended; ALREADY_ENDED: it had ended on its own
    state: Literal["STOPPED", "ALREADY_ENDED"]


def _own_run(manager: RunManager, run_id: uuid.UUID, owner: User) -> ActiveRun:
    run = manager.get(str(run_id), owner.id)
    if run is None:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Run not found.")
    return run


def _resume_point(after: int, last_event_id: str | None) -> int:
    """Where to read from: the query's ``after``, or the browser's own ``Last-Event-ID`` if that
    is further on (the id of an event is its sequence)."""

    if last_event_id is not None and last_event_id.isdecimal():
        return max(after, int(last_event_id))
    return after


@router.get(
    "/{run_id}/events",
    response_class=StreamingResponse,
    responses={
        200: {"content": {"text/event-stream": {}}, "description": "The rest of a run's events."}
    },
)
async def run_events(
    run_id: uuid.UUID,
    owner: Owner,
    manager: Manager,
    after: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    run = _own_run(manager, run_id, owner)
    return StreamingResponse(
        sse_frames(manager, run, _resume_point(after, last_event_id)),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.post(
    "/{run_id}/cancel",
    response_model=CancelOut,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Csrf],
)
async def cancel_run(run_id: uuid.UUID, owner: Owner, manager: Manager) -> CancelOut:
    run = _own_run(manager, run_id, owner)
    stopped = await manager.cancel(run)
    return CancelOut(run_id=run_id, state="STOPPED" if stopped else "ALREADY_ENDED")
