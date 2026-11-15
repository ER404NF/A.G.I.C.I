"""``/api/v1/drawings`` (M7.83-M7.86).

Owner-only; every mutation also requires CSRF, and PATCH/DELETE/reorder carry ``expected_version``
(409 ``DRAWING_VERSION_CONFLICT`` when another tab changed the drawing). A drawing that belongs to
someone else behaves like a missing one (404). Bodies are strict: unknown fields are refused, and
the per-type schema in ``drawings.validation`` decides what a drawing may contain.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_clock, get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.api.user_events import UserEventHub, get_user_event_hub
from trading_platform.api.ws_envelope import build_drawing_changed_envelope
from trading_platform.auth.dependencies import require_csrf, require_owner
from trading_platform.auth.service import AuthenticatedSession
from trading_platform.core.clock import Clock
from trading_platform.db.models.user import User
from trading_platform.drawings.service import (
    DrawingNotFoundError,
    DrawingService,
    DrawingVersionConflictError,
    DrawingView,
)
from trading_platform.drawings.validation import MAX_TEXT_CHARS, InvalidDrawingError

router = APIRouter(prefix="/drawings", tags=["drawings"])


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DrawingCreate(_Body):
    instrument_id: uuid.UUID
    drawing_type: str = Field(min_length=1, max_length=32)
    scope: str = Field(default="GLOBAL_SYMBOL", max_length=16)
    layout_id: uuid.UUID | None = None
    chart_slot_id: str | None = Field(default=None, max_length=64)
    anchors: list[dict[str, Any]] = Field(max_length=3)
    geometry_options: dict[str, Any] = Field(default_factory=dict)
    style: dict[str, Any] = Field(default_factory=dict)
    visibility: dict[str, Any] = Field(default_factory=dict)
    price_basis: str = Field(default="RAW", max_length=60)
    text: str | None = Field(default=None, max_length=MAX_TEXT_CHARS)
    locked: bool = False
    hidden: bool = False
    z_index: int | None = None


class DrawingPatch(_Body):
    expected_version: int = Field(ge=1)
    anchors: list[dict[str, Any]] | None = Field(default=None, max_length=3)
    geometry_options: dict[str, Any] | None = None
    style: dict[str, Any] | None = None
    visibility: dict[str, Any] | None = None
    price_basis: str | None = Field(default=None, max_length=60)
    text: str | None = Field(default=None, max_length=MAX_TEXT_CHARS)
    locked: bool | None = None
    hidden: bool | None = None
    z_index: int | None = None
    scope: str | None = Field(default=None, max_length=16)
    layout_id: uuid.UUID | None = None
    chart_slot_id: str | None = Field(default=None, max_length=64)

    def changes(self) -> dict[str, Any]:
        """Only what the caller actually sent, so an omitted field is left alone and an explicit
        null (clearing text, moving to a global scope) is honoured."""

        return {
            k: v
            for k, v in self.model_dump(exclude={"expected_version", "drawing_id"}).items()
            if k in self.model_fields_set
        }


class DrawingDeleteItem(_Body):
    drawing_id: uuid.UUID
    expected_version: int = Field(ge=1)


class DrawingUpdateItem(DrawingPatch):
    drawing_id: uuid.UUID


class DrawingBatch(_Body):
    creates: list[DrawingCreate] = Field(default_factory=list, max_length=100)
    updates: list[DrawingUpdateItem] = Field(default_factory=list, max_length=100)
    deletes: list[DrawingDeleteItem] = Field(default_factory=list, max_length=100)


class ReorderItem(_Body):
    drawing_id: uuid.UUID
    expected_version: int = Field(ge=1)
    z_index: int


class ReorderBody(_Body):
    items: list[ReorderItem] = Field(min_length=1, max_length=100)


class DrawingOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    drawing_id: uuid.UUID
    instrument_id: uuid.UUID
    drawing_type: str
    scope: str
    layout_id: uuid.UUID | None
    chart_slot_id: str | None
    pane_role: str
    anchors: list[dict[str, Any]]
    geometry_options: dict[str, Any]
    style: dict[str, Any]
    visibility: dict[str, Any]
    price_basis: str
    text: str | None
    locked: bool
    hidden: bool
    z_index: int
    version: int
    created_at: datetime
    updated_at: datetime


class DrawingList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    drawings: list[DrawingOut]


class BatchOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    created: list[DrawingOut]
    updated: list[DrawingOut]
    deleted: list[uuid.UUID]


def get_drawing_service(
    session: Annotated[AsyncSession, Depends(get_db)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> DrawingService:
    return DrawingService(session, clock)


def _announce(
    hub: UserEventHub,
    clock: Clock,
    user_id: uuid.UUID,
    operation: str,
    views: list[DrawingView],
) -> None:
    """M7.87: tell the caller's OTHER open tabs (after the commit) to refetch. Best effort: a
    failed notification never fails a save that already succeeded."""

    for view in views:
        hub.publish(
            user_id,
            build_drawing_changed_envelope(
                drawing_id=str(view.drawing_id),
                instrument_id=str(view.instrument_id),
                version=view.version,
                operation=operation,
                occurred_at=clock.now(),
            ),
        )


def _out(view: DrawingView) -> DrawingOut:
    return DrawingOut(**view.__dict__)


def _translate(exc: Exception) -> ApiError:
    if isinstance(exc, DrawingNotFoundError):
        return ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Drawing not found.")
    if isinstance(exc, DrawingVersionConflictError):
        return ApiError(
            ErrorCode.DRAWING_VERSION_CONFLICT,
            "The drawing was changed elsewhere. Reload it and try again.",
            details={"drawing_id": str(exc.drawing_id), "current_version": exc.current_version},
        )
    if isinstance(exc, InvalidDrawingError):
        return ApiError(ErrorCode.VALIDATION_ERROR, str(exc))
    raise exc


_DOMAIN_ERRORS = (DrawingNotFoundError, DrawingVersionConflictError, InvalidDrawingError)


@router.get("", response_model=DrawingList)
async def list_drawings(
    instrument_id: uuid.UUID,
    owner: Annotated[User, Depends(require_owner)],
    service: Annotated[DrawingService, Depends(get_drawing_service)],
    layout_id: Annotated[uuid.UUID | None, Query()] = None,
    chart_slot_id: Annotated[str | None, Query(max_length=64)] = None,
) -> DrawingList:
    views = await service.list_for_instrument(
        owner.id, instrument_id, layout_id=layout_id, chart_slot_id=chart_slot_id
    )
    return DrawingList(drawings=[_out(v) for v in views])


@router.post("", response_model=DrawingOut, status_code=status.HTTP_201_CREATED)
async def create_drawing(
    body: DrawingCreate,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    owner: Annotated[User, Depends(require_owner)],
    service: Annotated[DrawingService, Depends(get_drawing_service)],
    session: Annotated[AsyncSession, Depends(get_db)],
    hub: Annotated[UserEventHub, Depends(get_user_event_hub)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> DrawingOut:
    fields = body.model_dump(exclude_none=False)
    if fields.get("z_index") is None:
        fields.pop("z_index", None)
    try:
        view = await service.create(owner.id, fields)
    except _DOMAIN_ERRORS as exc:
        raise _translate(exc) from exc
    await session.commit()
    _announce(hub, clock, owner.id, "CREATE", [view])
    return _out(view)


@router.post("/batch", response_model=BatchOut)
async def batch_drawings(
    body: DrawingBatch,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    owner: Annotated[User, Depends(require_owner)],
    service: Annotated[DrawingService, Depends(get_drawing_service)],
    session: Annotated[AsyncSession, Depends(get_db)],
    hub: Annotated[UserEventHub, Depends(get_user_event_hub)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> BatchOut:
    creates = []
    for item in body.creates:
        fields = item.model_dump()
        if fields.get("z_index") is None:
            fields.pop("z_index", None)
        creates.append(fields)
    try:
        created, updated, deleted = await service.batch(
            owner.id,
            creates=creates,
            updates=[(u.drawing_id, u.expected_version, u.changes()) for u in body.updates],
            deletes=[(d.drawing_id, d.expected_version) for d in body.deletes],
        )
    except _DOMAIN_ERRORS as exc:
        raise _translate(exc) from exc
    await session.commit()
    _announce(hub, clock, owner.id, "CREATE", created)
    _announce(hub, clock, owner.id, "UPDATE", updated)
    _announce(hub, clock, owner.id, "DELETE", deleted)
    return BatchOut(
        created=[_out(v) for v in created],
        updated=[_out(v) for v in updated],
        deleted=[v.drawing_id for v in deleted],
    )


@router.post("/reorder", response_model=DrawingList)
async def reorder_drawings(
    body: ReorderBody,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    owner: Annotated[User, Depends(require_owner)],
    service: Annotated[DrawingService, Depends(get_drawing_service)],
    session: Annotated[AsyncSession, Depends(get_db)],
    hub: Annotated[UserEventHub, Depends(get_user_event_hub)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> DrawingList:
    try:
        views = await service.reorder(
            owner.id, [(i.drawing_id, i.expected_version, i.z_index) for i in body.items]
        )
    except _DOMAIN_ERRORS as exc:
        raise _translate(exc) from exc
    await session.commit()
    _announce(hub, clock, owner.id, "UPDATE", views)
    return DrawingList(drawings=[_out(v) for v in views])


@router.get("/{drawing_id}", response_model=DrawingOut)
async def get_drawing(
    drawing_id: uuid.UUID,
    owner: Annotated[User, Depends(require_owner)],
    service: Annotated[DrawingService, Depends(get_drawing_service)],
) -> DrawingOut:
    try:
        return _out(await service.get(owner.id, drawing_id))
    except DrawingNotFoundError as exc:
        raise _translate(exc) from exc


@router.patch("/{drawing_id}", response_model=DrawingOut)
async def patch_drawing(
    drawing_id: uuid.UUID,
    body: DrawingPatch,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    owner: Annotated[User, Depends(require_owner)],
    service: Annotated[DrawingService, Depends(get_drawing_service)],
    session: Annotated[AsyncSession, Depends(get_db)],
    hub: Annotated[UserEventHub, Depends(get_user_event_hub)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> DrawingOut:
    try:
        view = await service.update(
            owner.id, drawing_id, expected_version=body.expected_version, changes=body.changes()
        )
    except _DOMAIN_ERRORS as exc:
        raise _translate(exc) from exc
    await session.commit()
    _announce(hub, clock, owner.id, "UPDATE", [view])
    return _out(view)


@router.delete("/{drawing_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_drawing(
    drawing_id: uuid.UUID,
    expected_version: int,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    owner: Annotated[User, Depends(require_owner)],
    service: Annotated[DrawingService, Depends(get_drawing_service)],
    session: Annotated[AsyncSession, Depends(get_db)],
    hub: Annotated[UserEventHub, Depends(get_user_event_hub)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> None:
    if expected_version < 1:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "`expected_version` must be at least 1.")
    try:
        view = await service.delete(owner.id, drawing_id, expected_version=expected_version)
    except _DOMAIN_ERRORS as exc:
        raise _translate(exc) from exc
    await session.commit()
    _announce(hub, clock, owner.id, "DELETE", [view])
