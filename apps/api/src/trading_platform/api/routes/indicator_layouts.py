"""``/api/v1/chart-indicator-layouts`` (M6.191-M6.198).

Owner-only; every mutation also requires CSRF and carries ``expected_version`` (409
``CHART_LAYOUT_VERSION_CONFLICT`` when another tab changed the layout). A layout id that belongs to
someone else behaves like a missing one (404). Parameters are validated by the indicator registry;
style is presentation only.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_clock, get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.auth.dependencies import require_csrf, require_owner
from trading_platform.auth.service import AuthenticatedSession
from trading_platform.core.clock import Clock
from trading_platform.db.models.user import User
from trading_platform.indicators.layout_service import (
    InstanceNotFoundError,
    InvalidLayoutError,
    LayoutNotFoundError,
    LayoutService,
    LayoutVersionConflictError,
    LayoutView,
)

router = APIRouter(prefix="/chart-indicator-layouts", tags=["chart-indicator-layouts"])

_INSTANCE_ERRORS = (
    LayoutNotFoundError,
    InstanceNotFoundError,
    LayoutVersionConflictError,
    InvalidLayoutError,
)

Scalar = str | int | float | bool | None


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LayoutCreate(_Body):
    name: str = Field(min_length=1, max_length=400)
    is_default: bool = False


class LayoutPatch(_Body):
    expected_version: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=400)
    is_default: bool | None = None


class LayoutArchive(_Body):
    expected_version: int = Field(ge=1)


class InstanceCreate(_Body):
    expected_version: int = Field(ge=1)
    indicator_id: str = Field(min_length=1, max_length=32)
    parameters: dict[str, Scalar] = Field(default_factory=dict)
    style: dict[str, Any] = Field(default_factory=dict)
    visible: bool = True


class InstancePatch(_Body):
    expected_version: int = Field(ge=1)
    parameters: dict[str, Scalar] | None = None
    style: dict[str, Any] | None = None
    visible: bool | None = None
    collapsed: bool | None = None


class InstanceDelete(_Body):
    expected_version: int = Field(ge=1)


class Reorder(_Body):
    expected_version: int = Field(ge=1)
    instance_ids: list[uuid.UUID] = Field(max_length=100)


class InstanceOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instance_id: uuid.UUID
    indicator_id: str
    parameters: dict[str, Any]
    style: dict[str, Any]
    pane_order: int
    visible: bool
    collapsed: bool


class LayoutOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    layout_id: uuid.UUID
    name: str
    is_default: bool
    version: int
    instances: list[InstanceOut]


class LayoutList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    layouts: list[LayoutOut]


def get_layout_service(
    session: Annotated[AsyncSession, Depends(get_db)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> LayoutService:
    return LayoutService(session, clock)


def _out(view: LayoutView) -> LayoutOut:
    return LayoutOut(
        layout_id=view.layout_id,
        name=view.name,
        is_default=view.is_default,
        version=view.version,
        instances=[
            InstanceOut(
                instance_id=i.instance_id,
                indicator_id=i.indicator_id,
                parameters=i.parameters,
                style=i.style,
                pane_order=i.pane_order,
                visible=i.visible,
                collapsed=i.collapsed,
            )
            for i in view.instances
        ],
    )


def _translate(exc: Exception) -> ApiError:
    if isinstance(exc, LayoutNotFoundError):
        return ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Indicator layout not found.")
    if isinstance(exc, InstanceNotFoundError):
        return ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Indicator not found in this layout.")
    if isinstance(exc, LayoutVersionConflictError):
        return ApiError(
            ErrorCode.CHART_LAYOUT_VERSION_CONFLICT,
            "The layout was changed elsewhere. Reload it and try again.",
            details={"current_version": exc.current_version},
        )
    if isinstance(exc, InvalidLayoutError):
        return ApiError(ErrorCode.VALIDATION_ERROR, str(exc))
    raise exc


@router.get("", response_model=LayoutList)
async def list_layouts(
    owner: Annotated[User, Depends(require_owner)],
    service: Annotated[LayoutService, Depends(get_layout_service)],
) -> LayoutList:
    return LayoutList(layouts=[_out(v) for v in await service.list_layouts(owner.id)])


@router.post("", response_model=LayoutOut, status_code=status.HTTP_201_CREATED)
async def create_layout(
    body: LayoutCreate,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    owner: Annotated[User, Depends(require_owner)],
    service: Annotated[LayoutService, Depends(get_layout_service)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> LayoutOut:
    try:
        view = await service.create(owner.id, body.name, is_default=body.is_default)
    except (InvalidLayoutError, LayoutNotFoundError) as exc:
        raise _translate(exc) from exc
    await session.commit()
    return _out(view)


@router.get("/{layout_id}", response_model=LayoutOut)
async def get_layout(
    layout_id: uuid.UUID,
    owner: Annotated[User, Depends(require_owner)],
    service: Annotated[LayoutService, Depends(get_layout_service)],
) -> LayoutOut:
    try:
        return _out(await service.get(owner.id, layout_id))
    except LayoutNotFoundError as exc:
        raise _translate(exc) from exc


@router.patch("/{layout_id}", response_model=LayoutOut)
async def patch_layout(
    layout_id: uuid.UUID,
    body: LayoutPatch,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    owner: Annotated[User, Depends(require_owner)],
    service: Annotated[LayoutService, Depends(get_layout_service)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> LayoutOut:
    try:
        view = await service.update(
            owner.id,
            layout_id,
            expected_version=body.expected_version,
            name=body.name,
            is_default=body.is_default,
        )
    except _INSTANCE_ERRORS as exc:
        raise _translate(exc) from exc
    await session.commit()
    return _out(view)


@router.post("/{layout_id}/archive", status_code=status.HTTP_204_NO_CONTENT)
async def archive_layout(
    layout_id: uuid.UUID,
    body: LayoutArchive,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    owner: Annotated[User, Depends(require_owner)],
    service: Annotated[LayoutService, Depends(get_layout_service)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    try:
        await service.archive(owner.id, layout_id, expected_version=body.expected_version)
    except (LayoutNotFoundError, LayoutVersionConflictError) as exc:
        raise _translate(exc) from exc
    await session.commit()


@router.post(
    "/{layout_id}/instances", response_model=LayoutOut, status_code=status.HTTP_201_CREATED
)
async def add_instance(
    layout_id: uuid.UUID,
    body: InstanceCreate,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    owner: Annotated[User, Depends(require_owner)],
    service: Annotated[LayoutService, Depends(get_layout_service)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> LayoutOut:
    try:
        view = await service.add_instance(
            owner.id,
            layout_id,
            expected_version=body.expected_version,
            indicator_id=body.indicator_id,
            parameters=dict(body.parameters),
            style=body.style,
            visible=body.visible,
        )
    except _INSTANCE_ERRORS as exc:
        raise _translate(exc) from exc
    await session.commit()
    return _out(view)


@router.patch("/{layout_id}/instances/{instance_id}", response_model=LayoutOut)
async def patch_instance(
    layout_id: uuid.UUID,
    instance_id: uuid.UUID,
    body: InstancePatch,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    owner: Annotated[User, Depends(require_owner)],
    service: Annotated[LayoutService, Depends(get_layout_service)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> LayoutOut:
    try:
        view = await service.update_instance(
            owner.id,
            layout_id,
            instance_id,
            expected_version=body.expected_version,
            parameters=None if body.parameters is None else dict(body.parameters),
            style=body.style,
            visible=body.visible,
            collapsed=body.collapsed,
        )
    except _INSTANCE_ERRORS as exc:
        raise _translate(exc) from exc
    await session.commit()
    return _out(view)


@router.delete("/{layout_id}/instances/{instance_id}", response_model=LayoutOut)
async def delete_instance(
    layout_id: uuid.UUID,
    instance_id: uuid.UUID,
    expected_version: int,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    owner: Annotated[User, Depends(require_owner)],
    service: Annotated[LayoutService, Depends(get_layout_service)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> LayoutOut:
    if expected_version < 1:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "`expected_version` must be at least 1.")
    try:
        view = await service.remove_instance(
            owner.id, layout_id, instance_id, expected_version=expected_version
        )
    except _INSTANCE_ERRORS as exc:
        raise _translate(exc) from exc
    await session.commit()
    return _out(view)


@router.post("/{layout_id}/reorder", response_model=LayoutOut)
async def reorder_instances(
    layout_id: uuid.UUID,
    body: Reorder,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    owner: Annotated[User, Depends(require_owner)],
    service: Annotated[LayoutService, Depends(get_layout_service)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> LayoutOut:
    try:
        view = await service.reorder(
            owner.id, layout_id, body.instance_ids, expected_version=body.expected_version
        )
    except _INSTANCE_ERRORS as exc:
        raise _translate(exc) from exc
    await session.commit()
    return _out(view)
