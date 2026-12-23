"""AI traders (owner only; every change also needs CSRF).

A trader is a named identity bound to one demo wallet. These routes manage the roster and the
retirement review. They place no order and give the AI no authority: the wallet's own limits
(ADR-0101) still approve or refuse everything, and a retired trader keeps all of its history.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_clock, get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.api.routes.local_ai import get_hardware
from trading_platform.api.utc import UtcDatetime
from trading_platform.auth.dependencies import require_csrf, require_owner
from trading_platform.core.clock import Clock
from trading_platform.db.models.user import User
from trading_platform.local_ai.catalog import BY_TAG
from trading_platform.local_ai.hardware import Hardware
from trading_platform.local_ai.recommend import capacity
from trading_platform.traders.models import AiTraderRetirementRow, AiTraderRow
from trading_platform.traders.service import (
    LESSONS_MAX,
    NAME_MAX,
    PLAYBOOK_MAX,
    Review,
    TraderConflict,
    TraderError,
    TraderService,
)

router = APIRouter(prefix="/ai-traders", tags=["ai-traders"])

Owner = Annotated[User, Depends(require_owner)]
Session = Annotated[AsyncSession, Depends(get_db)]
Now = Annotated[Clock, Depends(get_clock)]
Machine = Annotated[Hardware, Depends(get_hardware)]
Csrf = Depends(require_csrf)


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TraderCreate(_Body):
    name: str = Field(min_length=1, max_length=NAME_MAX)
    wallet_id: uuid.UUID
    model_tag: str = Field(min_length=1, max_length=80)
    playbook: str = Field(default="", max_length=PLAYBOOK_MAX)


class TraderUpdate(_Body):
    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX)
    model_tag: str | None = Field(default=None, min_length=1, max_length=80)
    playbook: str | None = Field(default=None, max_length=PLAYBOOK_MAX)


class PausedSet(_Body):
    paused: bool


class TraderOrder(_Body):
    trader_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class RetireBody(_Body):
    lessons: str = Field(min_length=1, max_length=LESSONS_MAX)
    playbook: str = Field(max_length=PLAYBOOK_MAX)


class TraderOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trader_id: uuid.UUID
    name: str
    wallet_id: uuid.UUID
    wallet_name: str
    model_tag: str
    model_name: str
    playbook: str
    status: Literal["ACTIVE", "PAUSED", "RETIRED"]
    created_at: UtcDatetime
    retired_at: UtcDatetime | None


class TraderList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    traders: list[TraderOut]
    limit: int  # how many may be live at once on this computer
    live: int


class HistoryOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    initial_balance: str
    equity: str
    result: str
    realized: str
    orders: int
    filled: int
    rejected: int
    canceled: int
    working: int
    open_positions: int
    first_order_at: str | None
    last_order_at: str | None


class ReviewOut(BaseModel):
    """Step 1 of retiring: what this trader did. Steps 2 and 3 are the lessons and the playbook."""

    model_config = ConfigDict(extra="forbid")

    trader: TraderOut
    history: HistoryOut
    can_retire: bool
    blocker: str | None


class RetirementOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trader: TraderOut
    history: HistoryOut
    lessons: str
    playbook_before: str
    playbook_after: str
    retired_at: UtcDatetime


def _translate(exc: TraderError) -> ApiError:
    if isinstance(exc, TraderConflict):
        return ApiError(ErrorCode.CONFLICT, str(exc))
    missing = str(exc).startswith("unknown")
    return ApiError(
        ErrorCode.RESOURCE_NOT_FOUND if missing else ErrorCode.VALIDATION_ERROR, str(exc)
    )


def _out(row: AiTraderRow, wallet_name: str) -> TraderOut:
    model = BY_TAG.get(row.model_tag)
    return TraderOut(
        trader_id=row.trader_id,
        name=row.name,
        wallet_id=row.wallet_id,
        wallet_name=wallet_name,
        model_tag=row.model_tag,
        model_name=model.name if model else row.model_tag,
        playbook=row.playbook,
        status=row.status,  # type: ignore[arg-type]
        created_at=row.created_at,
        retired_at=row.retired_at,
    )


async def _one(service: TraderService, row: AiTraderRow) -> TraderOut:
    names = await service.wallet_names({row.wallet_id})
    return _out(row, names.get(row.wallet_id, ""))


async def _listing(
    service: TraderService, owner: User, machine: Hardware, *, retired: bool
) -> TraderList:
    rows = await service.traders(owner.id, retired=retired)
    names = await service.wallet_names({r.wallet_id for r in rows})
    live = await service.traders(owner.id) if retired else rows
    return TraderList(
        traders=[_out(r, names.get(r.wallet_id, "")) for r in rows],
        limit=capacity(machine).traders,
        live=len(live),
    )


def _history(review: Review) -> HistoryOut:
    return HistoryOut(**review.snapshot())  # type: ignore[arg-type]


@router.get("", response_model=TraderList)
async def list_traders(owner: Owner, session: Session, machine: Machine) -> TraderList:
    return await _listing(TraderService(session), owner, machine, retired=False)


@router.get("/retired", response_model=TraderList)
async def list_retired(owner: Owner, session: Session, machine: Machine) -> TraderList:
    return await _listing(TraderService(session), owner, machine, retired=True)


@router.post("", response_model=TraderOut, status_code=status.HTTP_201_CREATED, dependencies=[Csrf])
async def create_trader(
    body: TraderCreate, owner: Owner, session: Session, machine: Machine
) -> TraderOut:
    service = TraderService(session)
    try:
        row = await service.create(
            owner.id,
            name=body.name,
            wallet_id=body.wallet_id,
            model_tag=body.model_tag,
            playbook=body.playbook,
            max_live=capacity(machine).traders,
        )
    except TraderError as exc:
        raise _translate(exc) from None
    out = await _one(service, row)
    await session.commit()
    return out


@router.post("/reorder", response_model=TraderList, dependencies=[Csrf])
async def reorder_traders(
    body: TraderOrder, owner: Owner, session: Session, machine: Machine
) -> TraderList:
    service = TraderService(session)
    try:
        await service.reorder(owner.id, body.trader_ids)
    except TraderError as exc:
        raise _translate(exc) from None
    out = await _listing(service, owner, machine, retired=False)
    await session.commit()
    return out


@router.get("/{trader_id}", response_model=TraderOut)
async def get_trader(trader_id: uuid.UUID, owner: Owner, session: Session) -> TraderOut:
    service = TraderService(session)
    try:
        return await _one(service, await service.trader(owner.id, trader_id))
    except TraderError as exc:
        raise _translate(exc) from None


@router.patch("/{trader_id}", response_model=TraderOut, dependencies=[Csrf])
async def update_trader(
    trader_id: uuid.UUID, body: TraderUpdate, owner: Owner, session: Session
) -> TraderOut:
    service = TraderService(session)
    try:
        row = await service.trader(owner.id, trader_id, lock=True)
        await service.update(row, name=body.name, model_tag=body.model_tag, playbook=body.playbook)
    except TraderError as exc:
        raise _translate(exc) from None
    out = await _one(service, row)
    await session.commit()
    return out


@router.put("/{trader_id}/paused", response_model=TraderOut, dependencies=[Csrf])
async def set_paused(
    trader_id: uuid.UUID, body: PausedSet, owner: Owner, session: Session
) -> TraderOut:
    service = TraderService(session)
    try:
        row = await service.trader(owner.id, trader_id, lock=True)
        await service.set_paused(row, body.paused)
    except TraderError as exc:
        raise _translate(exc) from None
    out = await _one(service, row)
    await session.commit()
    return out


@router.get("/{trader_id}/retirement-review", response_model=ReviewOut)
async def retirement_review(
    trader_id: uuid.UUID, owner: Owner, session: Session, clock: Now
) -> ReviewOut:
    service = TraderService(session)
    try:
        row = await service.trader(owner.id, trader_id)
        if row.status == "RETIRED":
            raise TraderConflict("this trader is retired")
        review = await service.review(row, clock.now())
    except TraderError as exc:
        raise _translate(exc) from None
    blocker = None
    if review.open_positions or review.working:
        blocker = "Close its positions and cancel its working orders first."
    out = ReviewOut(
        trader=await _one(service, row),
        history=_history(review),
        can_retire=blocker is None,
        blocker=blocker,
    )
    await session.commit()  # reading an account may start the day's first reading
    return out


@router.post("/{trader_id}/retire", response_model=RetirementOut, dependencies=[Csrf])
async def retire_trader(
    trader_id: uuid.UUID, body: RetireBody, owner: Owner, session: Session, clock: Now
) -> RetirementOut:
    service = TraderService(session)
    try:
        row = await service.trader(owner.id, trader_id, lock=True)
        record = await service.retire(
            row, lessons=body.lessons, playbook=body.playbook, now=clock.now()
        )
    except TraderError as exc:
        raise _translate(exc) from None
    out = await _retirement(service, row, record)
    await session.commit()
    return out


@router.get("/{trader_id}/retirement", response_model=RetirementOut)
async def get_retirement(trader_id: uuid.UUID, owner: Owner, session: Session) -> RetirementOut:
    service = TraderService(session)
    try:
        row = await service.trader(owner.id, trader_id)
        record = await service.retirement(trader_id)
        if record is None:
            raise TraderError("unknown trader retirement")
    except TraderError as exc:
        raise _translate(exc) from None
    return await _retirement(service, row, record)


async def _retirement(
    service: TraderService, row: AiTraderRow, record: AiTraderRetirementRow
) -> RetirementOut:
    return RetirementOut(
        trader=await _one(service, row),
        history=HistoryOut(**record.history),  # type: ignore[arg-type]
        lessons=record.lessons,
        playbook_before=record.playbook_before,
        playbook_after=record.playbook_after,
        retired_at=record.retired_at,
    )
