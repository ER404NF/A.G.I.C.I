"""Demo (PAPER) trading (ADR-0101). Owner-only; every mutation also requires CSRF.

Amounts travel as decimal strings so no number is ever rounded through a float. Nothing here can
reach a broker: there is no live environment to select.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_clock, get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.api.utc import UtcDatetime
from trading_platform.auth.dependencies import require_csrf, require_owner
from trading_platform.core.clock import Clock
from trading_platform.db.models.user import User
from trading_platform.execution.domain import OrderRequest, OrderType, Side, quantity_for_margin
from trading_platform.execution.models import PaperOrderRow, PaperWalletRow
from trading_platform.execution.service import (
    ExecutionConflict,
    ExecutionError,
    PaperService,
    chart_only,
    latest_quote,
)
from trading_platform.instruments.models import Instrument

router = APIRouter(prefix="/demo", tags=["demo-trading"])

Amount = Annotated[Decimal, Field(gt=0, le=Decimal("1000000000000"), allow_inf_nan=False)]
Owner = Annotated[User, Depends(require_owner)]
Session = Annotated[AsyncSession, Depends(get_db)]
Now = Annotated[Clock, Depends(get_clock)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WalletCreate(_Body):
    name: str = Field(min_length=1, max_length=80)
    balance: Amount


class LimitsSet(_Body):
    leverage: int = Field(ge=1, le=500)
    max_order_value: Amount
    max_daily_loss: Amount


class WalletRename(_Body):
    name: str = Field(min_length=1, max_length=80)


class WalletOrder(_Body):
    wallet_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class HaltSet(_Body):
    halted: bool


class OrderCreate(_Body):
    instrument_id: uuid.UUID
    side: Literal["BUY", "SELL"]
    order_type: Literal["MARKET", "LIMIT", "STOP", "STOP_LIMIT"] = "MARKET"
    quantity: Amount | None = None
    margin: Amount | None = None  # "enter with $10": the quantity follows from the leverage
    limit_price: Amount | None = None
    stop_price: Amount | None = None
    stop_loss: Amount | None = None
    take_profit: Amount | None = None
    reduce_only: bool = False
    client_order_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9-]+$")


class PositionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument_id: uuid.UUID
    symbol: str
    quantity: str
    average_price: str
    price: str | None
    unrealized: str
    margin: str
    stale: bool


class OrderOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: uuid.UUID
    instrument_id: uuid.UUID
    symbol: str
    side: str
    order_type: str
    quantity: str
    limit_price: str | None
    stop_price: str | None
    stop_loss: str | None
    take_profit: str | None
    reduce_only: bool
    status: str
    reject_reason: str | None
    reject_detail: str | None
    fill_price: str | None
    created_at: UtcDatetime


class WalletOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    wallet_id: uuid.UUID
    name: str
    environment: Literal["PAPER"]
    currency: str
    initial_balance: str
    balance: str
    equity: str
    used_margin: str
    free_margin: str
    today: str  # change in equity since the first reading of the day (UTC)
    leverage: int | None
    max_order_value: str | None
    max_daily_loss: str | None
    halted: bool
    ready: bool  # limits are set, so the wallet may trade
    archived: bool


class WalletDetail(WalletOut):
    positions: list[PositionOut]
    orders: list[OrderOut]


class WalletList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    wallets: list[WalletOut]


class QuoteOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bid: str | None
    ask: str | None
    at: UtcDatetime | None
    fresh: bool


def _text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _money(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f")


def _translate(exc: ExecutionError) -> ApiError:
    if isinstance(exc, ExecutionConflict):
        return ApiError(ErrorCode.CONFLICT, str(exc))
    missing = str(exc).startswith("unknown")
    code = ErrorCode.RESOURCE_NOT_FOUND if missing else ErrorCode.VALIDATION_ERROR
    return ApiError(code, str(exc))


async def _wallet_out(service: PaperService, wallet: PaperWalletRow, now: datetime) -> WalletOut:
    account = (await service.account(wallet, now)).account
    return WalletOut(
        wallet_id=wallet.wallet_id,
        name=wallet.name,
        environment="PAPER",
        currency=wallet.currency,
        initial_balance=_money(wallet.initial_balance),
        balance=_money(account.balance),
        equity=_money(account.equity),
        used_margin=_money(account.used_margin),
        free_margin=_money(account.free_margin),
        today=_money(account.equity - account.day_start_equity),
        leverage=wallet.leverage,
        max_order_value=_text(wallet.max_order_value),
        max_daily_loss=_text(wallet.max_daily_loss),
        halted=wallet.halted,
        ready=wallet.leverage is not None,
        archived=wallet.archived_at is not None,
    )


def _order_out(order: PaperOrderRow, symbol: str) -> OrderOut:
    return OrderOut(
        order_id=order.order_id,
        instrument_id=order.instrument_id,
        symbol=symbol,
        side=order.side,
        order_type=order.order_type,
        quantity=_text(order.quantity) or "0",
        limit_price=_text(order.limit_price),
        stop_price=_text(order.stop_price),
        stop_loss=_text(order.stop_loss),
        take_profit=_text(order.take_profit),
        reduce_only=order.reduce_only,
        status=order.status,
        reject_reason=order.reject_reason,
        reject_detail=order.reject_detail,
        fill_price=_text(order.fill_price),
        created_at=order.created_at,
    )


async def _detail(
    session: AsyncSession, service: PaperService, wallet: PaperWalletRow, now: datetime
) -> WalletDetail:
    base = await _wallet_out(service, wallet, now)
    view = await service.account(wallet, now)
    rows = await session.execute(
        select(PaperOrderRow, Instrument.display_symbol)
        .join(Instrument, Instrument.instrument_id == PaperOrderRow.instrument_id)
        .where(PaperOrderRow.wallet_id == wallet.wallet_id)
        .order_by(PaperOrderRow.created_at.desc(), PaperOrderRow.order_id)
        .limit(100)
    )
    return WalletDetail(
        **base.model_dump(),
        positions=[
            PositionOut(
                instrument_id=p.instrument_id,
                symbol=p.symbol,
                quantity=_text(p.quantity) or "0",
                average_price=_text(p.average_price) or "0",
                price=_text(p.price),
                unrealized=_money(p.unrealized),
                margin=_money(p.margin),
                stale=p.stale,
            )
            for p in view.positions
        ],
        orders=[_order_out(order, symbol) for order, symbol in rows.all()],
    )


@router.get("/wallets", response_model=WalletList)
async def list_wallets(owner: Owner, session: Session, clock: Now) -> WalletList:
    service = PaperService(session)
    wallets = [await _wallet_out(service, w, clock.now()) for w in await service.wallets(owner.id)]
    await session.commit()
    return WalletList(wallets=wallets)


@router.post(
    "/wallets",
    response_model=WalletOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_csrf)],
)
async def create_wallet(
    body: WalletCreate, owner: Owner, session: Session, clock: Now
) -> WalletOut:
    service = PaperService(session)
    try:
        wallet = await service.create_wallet(owner.id, body.name, body.balance)
    except ExecutionError as exc:
        raise _translate(exc) from None
    out = await _wallet_out(service, wallet, clock.now())
    await session.commit()
    return out


@router.get("/wallets/archived", response_model=WalletList)
async def list_archived_wallets(owner: Owner, session: Session, clock: Now) -> WalletList:
    service = PaperService(session)
    rows = await service.wallets(owner.id, archived=True)
    wallets = [await _wallet_out(service, w, clock.now()) for w in rows]
    await session.commit()
    return WalletList(wallets=wallets)


@router.post("/wallets/reorder", response_model=WalletList, dependencies=[Depends(require_csrf)])
async def reorder_wallets(
    body: WalletOrder, owner: Owner, session: Session, clock: Now
) -> WalletList:
    service = PaperService(session)
    try:
        await service.reorder(owner.id, body.wallet_ids)
    except ExecutionError as exc:
        raise _translate(exc) from None
    wallets = [await _wallet_out(service, w, clock.now()) for w in await service.wallets(owner.id)]
    await session.commit()
    return WalletList(wallets=wallets)


@router.get("/wallets/{wallet_id}", response_model=WalletDetail)
async def get_wallet(
    wallet_id: uuid.UUID, owner: Owner, session: Session, clock: Now
) -> WalletDetail:
    service = PaperService(session)
    try:
        wallet = await service.wallet(owner.id, wallet_id)
    except ExecutionError as exc:
        raise _translate(exc) from None
    out = await _detail(session, service, wallet, clock.now())
    await session.commit()
    return out


@router.patch(
    "/wallets/{wallet_id}",
    response_model=WalletOut,
    dependencies=[Depends(require_csrf)],
)
async def rename_wallet(
    wallet_id: uuid.UUID, body: WalletRename, owner: Owner, session: Session, clock: Now
) -> WalletOut:
    service = PaperService(session)
    try:
        wallet = await service.wallet(owner.id, wallet_id, lock=True)
        await service.rename(wallet, body.name)
    except ExecutionError as exc:
        raise _translate(exc) from None
    out = await _wallet_out(service, wallet, clock.now())
    await session.commit()
    return out


@router.post(
    "/wallets/{wallet_id}/archive",
    response_model=WalletOut,
    dependencies=[Depends(require_csrf)],
)
async def archive_wallet(
    wallet_id: uuid.UUID, owner: Owner, session: Session, clock: Now
) -> WalletOut:
    service = PaperService(session)
    try:
        wallet = await service.wallet(owner.id, wallet_id, lock=True)
        await service.archive(wallet, now=clock.now())
    except ExecutionError as exc:
        raise _translate(exc) from None
    out = await _wallet_out(service, wallet, clock.now())
    await session.commit()
    return out


@router.post(
    "/wallets/{wallet_id}/restore",
    response_model=WalletOut,
    dependencies=[Depends(require_csrf)],
)
async def restore_wallet(
    wallet_id: uuid.UUID, owner: Owner, session: Session, clock: Now
) -> WalletOut:
    service = PaperService(session)
    try:
        wallet = await service.wallet(owner.id, wallet_id, lock=True)
        await service.restore(wallet, user_id=owner.id)
    except ExecutionError as exc:
        raise _translate(exc) from None
    out = await _wallet_out(service, wallet, clock.now())
    await session.commit()
    return out


@router.put(
    "/wallets/{wallet_id}/limits",
    response_model=WalletOut,
    dependencies=[Depends(require_csrf)],
)
async def set_limits(
    wallet_id: uuid.UUID, body: LimitsSet, owner: Owner, session: Session, clock: Now
) -> WalletOut:
    service = PaperService(session)
    try:
        wallet = await service.wallet(owner.id, wallet_id, lock=True)
        await service.set_limits(
            wallet,
            leverage=body.leverage,
            max_order_value=body.max_order_value,
            max_daily_loss=body.max_daily_loss,
        )
    except ExecutionError as exc:
        raise _translate(exc) from None
    out = await _wallet_out(service, wallet, clock.now())
    await session.commit()
    return out


@router.put(
    "/wallets/{wallet_id}/halt",
    response_model=WalletOut,
    dependencies=[Depends(require_csrf)],
)
async def set_halt(
    wallet_id: uuid.UUID, body: HaltSet, owner: Owner, session: Session, clock: Now
) -> WalletOut:
    service = PaperService(session)
    try:
        wallet = await service.wallet(owner.id, wallet_id, lock=True)
    except ExecutionError as exc:
        raise _translate(exc) from None
    await service.set_halted(wallet, body.halted, now=clock.now())
    out = await _wallet_out(service, wallet, clock.now())
    await session.commit()
    return out


@router.get("/quotes/{instrument_id}", response_model=QuoteOut)
async def get_quote(
    instrument_id: uuid.UUID, request: Request, _owner: Owner, session: Session, clock: Now
) -> QuoteOut:
    instrument = await session.get(Instrument, instrument_id)
    if instrument is not None and chart_only(instrument.instrument_type):
        return QuoteOut(bid=None, ask=None, at=None, fresh=False)
    # asking is what makes the price flow: the stream follows what is being looked at
    engine = getattr(request.app.state, "demo_engine", None)
    if engine is not None:
        engine.watch(instrument_id)
    quote = await latest_quote(session, instrument_id)
    if quote is None:
        return QuoteOut(bid=None, ask=None, at=None, fresh=False)
    return QuoteOut(
        bid=_text(quote.bid),
        ask=_text(quote.ask),
        at=quote.at.astimezone(UTC),
        fresh=quote.fresh(clock.now()),
    )


@router.post(
    "/wallets/{wallet_id}/orders",
    response_model=OrderOut,
    dependencies=[Depends(require_csrf)],
)
async def place_order(
    wallet_id: uuid.UUID, body: OrderCreate, owner: Owner, session: Session, clock: Now
) -> OrderOut:
    """A refused order is a 200 with status REJECTED and the reason: it is part of the record."""

    service = PaperService(session)
    if (body.quantity is None) == (body.margin is None):
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Give either a quantity or a money amount.")
    now = clock.now()
    try:
        wallet = await service.wallet(owner.id, wallet_id)
        await service.check_tradable(body.instrument_id)
        quantity = body.quantity
        if quantity is None:
            quote = await latest_quote(session, body.instrument_id)
            price = body.limit_price or body.stop_price
            if price is None and quote is not None:
                price = quote.fill_price(Side(body.side))
            if price is None or wallet.leverage is None:
                raise ApiError(
                    ErrorCode.VALIDATION_ERROR,
                    "A money amount needs a current price and the wallet's limits.",
                )
            quantity = quantity_for_margin(body.margin or Decimal(0), wallet.leverage, price)
        order = await service.place_order(
            owner.id,
            wallet_id,
            body.instrument_id,
            OrderRequest(
                Side(body.side),
                OrderType(body.order_type),
                quantity,
                body.limit_price,
                body.stop_price,
                body.stop_loss,
                body.take_profit,
                body.reduce_only,
            ),
            client_order_id=body.client_order_id,
            now=now,
        )
    except ExecutionError as exc:
        raise _translate(exc) from None
    instrument = await session.get(Instrument, order.instrument_id)
    out = _order_out(order, instrument.display_symbol if instrument else "")
    await session.commit()
    return out


@router.post(
    "/orders/{order_id}/cancel",
    response_model=OrderOut,
    dependencies=[Depends(require_csrf)],
)
async def cancel_order(order_id: uuid.UUID, owner: Owner, session: Session, clock: Now) -> OrderOut:
    try:
        order = await PaperService(session).cancel_order(owner.id, order_id, now=clock.now())
    except ExecutionError as exc:
        raise _translate(exc) from None
    instrument = await session.get(Instrument, order.instrument_id)
    out = _order_out(order, instrument.display_symbol if instrument else "")
    await session.commit()
    return out
