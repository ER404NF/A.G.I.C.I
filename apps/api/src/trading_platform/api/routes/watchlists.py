"""``/api/v1/watchlists`` (M3.12.4, M3.12.5, M3.12.10).

Owner-only; every mutation also requires CSRF. Every service call is scoped by the
authenticated user's id, so a list UUID belonging to someone else behaves exactly like a
missing one (404, no content, no mutation). A raw ticker is never accepted as identity:
items are added by ``instrument_id`` only (M3.12.4).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_clock, get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.auth.dependencies import require_csrf, require_owner
from trading_platform.core.clock import Clock
from trading_platform.db.models.user import User
from trading_platform.watchlists import portability
from trading_platform.watchlists.import_service import gather_export, import_watchlists
from trading_platform.watchlists.service import (
    InstrumentNotFoundError,
    InvalidWatchlistNameError,
    ItemView,
    ReorderMismatchError,
    WatchlistNameConflictError,
    WatchlistNotFoundError,
    WatchlistService,
    WatchlistVersionConflictError,
    WatchlistView,
)

router = APIRouter(prefix="/watchlists", tags=["watchlists"])

_NAME_INPUT_CAP = 400  # generous transport cap; the 1-100 character policy is the service's


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WatchlistCreate(_Body):
    name: str = Field(min_length=1, max_length=_NAME_INPUT_CAP)


class WatchlistPatch(_Body):
    name: str = Field(min_length=1, max_length=_NAME_INPUT_CAP)
    expected_version: int = Field(ge=1)


class WatchlistReorder(_Body):
    watchlist_ids: list[uuid.UUID] = Field(max_length=10_000)


class AddItem(_Body):
    instrument_id: uuid.UUID
    after_instrument_id: uuid.UUID | None = None
    note: str | None = Field(default=None, max_length=2000)


class ItemReorder(_Body):
    instrument_ids: list[uuid.UUID] = Field(max_length=100_000)
    expected_version: int = Field(ge=1)


class ItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    watchlist_item_id: uuid.UUID
    instrument_id: uuid.UUID
    position: int
    note: str | None
    added_at: datetime
    symbol: str
    name: str
    instrument_type: str
    market_mic: str | None
    lifecycle_status: str


class WatchlistSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    watchlist_id: uuid.UUID
    name: str
    position: int
    version: int
    item_count: int
    created_at: datetime
    updated_at: datetime


class WatchlistDetail(WatchlistSummary):
    items: list[ItemOut]


class WatchlistList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    watchlists: list[WatchlistSummary]


class AddItemResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    already_present: bool
    watchlist_item_id: uuid.UUID
    version: int


def get_watchlist_service(
    session: Annotated[AsyncSession, Depends(get_db)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> WatchlistService:
    return WatchlistService(session, clock)


def get_watchlist_session(
    session: Annotated[AsyncSession, Depends(get_db)],
) -> AsyncSession:
    return session


def _summary(view: WatchlistView) -> WatchlistSummary:
    return WatchlistSummary(
        watchlist_id=view.watchlist_id,
        name=view.name,
        position=view.sort_order,
        version=view.version,
        item_count=view.item_count,
        created_at=view.created_at,
        updated_at=view.updated_at,
    )


def _item(item: ItemView) -> ItemOut:
    return ItemOut(
        watchlist_item_id=item.watchlist_item_id,
        instrument_id=item.instrument_id,
        position=item.sort_order,
        note=item.note,
        added_at=item.added_at,
        symbol=item.symbol,
        name=item.name,
        instrument_type=item.instrument_type,
        market_mic=item.market_mic,
        lifecycle_status=item.lifecycle_status,
    )


def _detail(view: WatchlistView) -> WatchlistDetail:
    return WatchlistDetail(**_summary(view).model_dump(), items=[_item(i) for i in view.items])


@asynccontextmanager
async def _translated() -> AsyncIterator[None]:
    """Domain errors -> the M1.17 error envelope. Nothing about another user's list ever
    differs from a missing list."""

    try:
        yield
    except WatchlistNotFoundError as exc:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Watchlist not found.") from exc
    except InstrumentNotFoundError as exc:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Instrument not found.") from exc
    except WatchlistVersionConflictError as exc:
        raise ApiError(
            ErrorCode.WATCHLIST_VERSION_CONFLICT,
            "The watchlist changed since it was loaded. Reload and try again.",
            details={"current_version": exc.current_version},
        ) from exc
    except WatchlistNameConflictError as exc:
        raise ApiError(
            ErrorCode.CONFLICT, "You already have an active watchlist with that name."
        ) from exc
    except (InvalidWatchlistNameError, ReorderMismatchError) as exc:
        raise ApiError(ErrorCode.VALIDATION_ERROR, str(exc)) from exc


Owner = Annotated[User, Depends(require_owner)]
Csrf = Depends(require_csrf)
Service = Annotated[WatchlistService, Depends(get_watchlist_service)]
Session = Annotated[AsyncSession, Depends(get_watchlist_session)]


@router.get("", response_model=WatchlistList)
async def list_watchlists(owner: Owner, service: Service) -> WatchlistList:
    views = await service.list_watchlists(owner.id)
    return WatchlistList(watchlists=[_summary(v) for v in views])


@router.post(
    "", response_model=WatchlistSummary, status_code=status.HTTP_201_CREATED, dependencies=[Csrf]
)
async def create_watchlist(
    body: WatchlistCreate, owner: Owner, service: Service, session: Session
) -> WatchlistSummary:
    async with _translated():
        view = await service.create(owner.id, body.name)
        await session.commit()
    return _summary(view)


@router.post("/reorder", response_model=WatchlistList, dependencies=[Csrf])
async def reorder_watchlists(
    body: WatchlistReorder, owner: Owner, service: Service, session: Session
) -> WatchlistList:
    async with _translated():
        views = await service.reorder_watchlists(owner.id, body.watchlist_ids)
        await session.commit()
    return WatchlistList(watchlists=[_summary(v) for v in views])


@router.get("/export", response_model=None)
async def export_watchlists(
    owner: Owner,
    session: Session,
    clock: Annotated[Clock, Depends(get_clock)],
    export_format: Annotated[Literal["json", "csv"], Query(alias="format")] = "json",
) -> Response | dict[str, Any]:
    """Canonical JSON (local UUID + human-recoverable identity) or spreadsheet-safe CSV."""

    lists = await gather_export(session, owner.id)
    if export_format == "csv":
        return Response(
            content=portability.export_csv(lists),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="watchlists.csv"'},
        )
    return portability.export_json(lists, clock.now().isoformat())


@router.post("/import", dependencies=[Csrf])
async def import_watchlist_file(
    request: Request,
    owner: Owner,
    session: Session,
    clock: Annotated[Clock, Depends(get_clock)],
    dry_run: bool = True,
) -> dict[str, Any]:
    """JSON (``application/json``) or CSV (``text/csv``) body. ``dry_run`` defaults to true:
    a real import must be asked for explicitly. Unresolved and ambiguous rows are reported,
    never silently dropped (M3.12.9)."""

    raw = await request.body()
    if len(raw) > portability.MAX_IMPORT_BYTES:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "The upload is too large.")
    is_csv = request.headers.get("content-type", "").split(";")[0].strip().lower() == "text/csv"
    try:
        lists = portability.parse_csv_import(raw) if is_csv else portability.parse_json_import(raw)
    except portability.ImportFormatError as exc:
        raise ApiError(ErrorCode.VALIDATION_ERROR, str(exc)) from exc

    async with _translated():
        report = await import_watchlists(session, clock, owner.id, lists, dry_run=dry_run)
        if dry_run:
            await session.rollback()
        else:
            await session.commit()
    return {
        "dry_run": report.dry_run,
        "totals": report.totals(),
        "watchlists": [entry.as_dict() for entry in report.lists],
    }


@router.get("/archived", response_model=WatchlistList)
async def list_archived_watchlists(owner: Owner, service: Service) -> WatchlistList:
    return WatchlistList(watchlists=[_summary(v) for v in await service.list_archived(owner.id)])


@router.post("/{watchlist_id}/restore", response_model=WatchlistSummary, dependencies=[Csrf])
async def restore_watchlist(
    watchlist_id: uuid.UUID, owner: Owner, service: Service, session: Session
) -> WatchlistSummary:
    async with _translated():
        view = await service.restore(owner.id, watchlist_id)
        await session.commit()
    return _summary(view)


@router.get("/{watchlist_id}", response_model=WatchlistDetail)
async def get_watchlist(watchlist_id: uuid.UUID, owner: Owner, service: Service) -> WatchlistDetail:
    async with _translated():
        return _detail(await service.get(owner.id, watchlist_id))


@router.patch("/{watchlist_id}", response_model=WatchlistSummary, dependencies=[Csrf])
async def rename_watchlist(
    watchlist_id: uuid.UUID,
    body: WatchlistPatch,
    owner: Owner,
    service: Service,
    session: Session,
) -> WatchlistSummary:
    async with _translated():
        view = await service.rename(owner.id, watchlist_id, body.name, body.expected_version)
        await session.commit()
    return _summary(view)


@router.delete("/{watchlist_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Csrf])
async def archive_watchlist(
    watchlist_id: uuid.UUID, owner: Owner, service: Service, session: Session
) -> Response:
    """Archives (M3.12.6); nothing is destroyed."""

    async with _translated():
        await service.archive(owner.id, watchlist_id)
        await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{watchlist_id}/items", response_model=AddItemResult, dependencies=[Csrf])
async def add_watchlist_item(
    watchlist_id: uuid.UUID,
    body: AddItem,
    response: Response,
    owner: Owner,
    service: Service,
    session: Session,
) -> AddItemResult:
    async with _translated():
        result = await service.add_item(
            owner.id,
            watchlist_id,
            body.instrument_id,
            after_instrument_id=body.after_instrument_id,
            note=body.note,
        )
        await session.commit()
    response.status_code = status.HTTP_200_OK if result.already_present else 201
    return AddItemResult(
        already_present=result.already_present,
        watchlist_item_id=result.item.watchlist_item_id,
        version=result.version,
    )


@router.post("/{watchlist_id}/items/reorder", response_model=WatchlistDetail, dependencies=[Csrf])
async def reorder_watchlist_items(
    watchlist_id: uuid.UUID,
    body: ItemReorder,
    owner: Owner,
    service: Service,
    session: Session,
) -> WatchlistDetail:
    async with _translated():
        view = await service.reorder_items(
            owner.id, watchlist_id, body.instrument_ids, body.expected_version
        )
        await session.commit()
    return _detail(view)


@router.delete(
    "/{watchlist_id}/items/{instrument_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Csrf],
)
async def remove_watchlist_item(
    watchlist_id: uuid.UUID,
    instrument_id: uuid.UUID,
    owner: Owner,
    service: Service,
    session: Session,
) -> Response:
    async with _translated():
        await service.remove_item(owner.id, watchlist_id, instrument_id)
        await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
