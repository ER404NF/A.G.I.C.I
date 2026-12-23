"""Demo trading against the database (ADR-0101). Every method takes the clock reading from the
caller and leaves commit to it. Fills come only from a current quote; nothing is ever invented.

The wallet row is locked for the length of an order or an evaluation, so two requests cannot
spend the same margin.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.execution.domain import (
    ZERO,
    Account,
    Limits,
    OrderRequest,
    OrderStatus,
    OrderType,
    Position,
    Quote,
    RejectReason,
    Side,
    check_risk,
    triggered,
    validate,
)
from trading_platform.execution.models import (
    PaperFillRow,
    PaperOrderEventRow,
    PaperOrderRow,
    PaperPositionRow,
    PaperWalletRow,
)
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import Instrument
from trading_platform.marketdata.db_models import LatestMarketQuote
from trading_platform.marketdata.session_memory import CHART_ONLY

NS = 1_000_000_000


class ExecutionError(ValueError):
    """A request that cannot be served: an unknown wallet or order, or a bad value."""


class ExecutionConflict(ExecutionError):  # noqa: N818 - reads as a kind of ExecutionError
    """A request that is valid but not allowed in the wallet's current state."""


@dataclass(frozen=True)
class PositionView:
    instrument_id: uuid.UUID
    symbol: str
    quantity: Decimal
    average_price: Decimal
    price: Decimal | None  # where it could be closed now; None without any quote
    unrealized: Decimal
    margin: Decimal
    stale: bool


@dataclass(frozen=True)
class AccountView:
    account: Account
    positions: list[PositionView]


async def latest_quote(session: AsyncSession, instrument_id: uuid.UUID) -> Quote | None:
    """The most recently received two-sided quote for an instrument, from any provider."""

    row = await session.scalar(
        select(LatestMarketQuote)
        .where(
            LatestMarketQuote.instrument_id == instrument_id,
            LatestMarketQuote.bid_price.is_not(None),
            LatestMarketQuote.ask_price.is_not(None),
        )
        .order_by(LatestMarketQuote.received_at_ns.desc())
        .limit(1)
    )
    if row is None or row.bid_price is None or row.ask_price is None:
        return None
    return Quote(row.bid_price, row.ask_price, datetime.fromtimestamp(row.received_at_ns / NS, UTC))


def chart_only(instrument_type: str) -> bool:
    """Currency pairs have one price source, and its terms keep it out of wallets."""

    return instrument_type == InstrumentType.FX_SPOT_PAIR.value


class PaperService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # -- wallets ----------------------------------------------------------------------------
    async def create_wallet(
        self, user_id: uuid.UUID, name: str, balance: Decimal
    ) -> PaperWalletRow:
        if balance <= 0 or balance > Decimal("1000000000"):
            raise ExecutionError("the starting amount must be above zero and at most 1,000,000,000")
        top = await self._session.scalar(
            select(func.max(PaperWalletRow.sort_order)).where(PaperWalletRow.user_id == user_id)
        )
        wallet = PaperWalletRow(
            user_id=user_id,
            name=name.strip(),
            initial_balance=balance,
            balance=balance,
            sort_order=(top or 0) + 1,
        )
        self._session.add(wallet)
        await self._session.flush()
        return wallet

    async def wallets(self, user_id: uuid.UUID, *, archived: bool = False) -> list[PaperWalletRow]:
        """The wallets in tab order: the open ones, or (``archived``) the put-away ones."""

        query = select(PaperWalletRow).where(PaperWalletRow.user_id == user_id)
        query = query.where(
            PaperWalletRow.archived_at.is_not(None)
            if archived
            else PaperWalletRow.archived_at.is_(None)
        )
        rows = await self._session.execute(
            query.order_by(
                PaperWalletRow.sort_order, PaperWalletRow.created_at, PaperWalletRow.wallet_id
            )
        )
        return list(rows.scalars().all())

    async def rename(self, wallet: PaperWalletRow, name: str) -> None:
        name = name.strip()
        if not name or len(name) > 80:
            raise ExecutionError("a wallet name is 1 to 80 characters")
        wallet.name = name
        await self._session.flush()

    async def archive(self, wallet: PaperWalletRow, *, now: datetime) -> None:
        """Put a wallet away. Refused while it holds a position or a working order: closing
        those is a trading decision, so it is never made here. Nothing is deleted."""

        if wallet.archived_at is not None:
            return
        positions = await self._session.scalar(
            select(func.count())
            .select_from(PaperPositionRow)
            .where(PaperPositionRow.wallet_id == wallet.wallet_id, PaperPositionRow.quantity != 0)
        )
        working = await self._session.scalar(
            select(func.count())
            .select_from(PaperOrderRow)
            .where(
                PaperOrderRow.wallet_id == wallet.wallet_id,
                PaperOrderRow.status == OrderStatus.WORKING.value,
            )
        )
        if positions or working:
            raise ExecutionConflict(
                "close this wallet's positions and cancel its working orders before archiving it"
            )
        wallet.archived_at = now
        await self._session.flush()

    async def restore(self, wallet: PaperWalletRow, *, user_id: uuid.UUID) -> None:
        wallet.archived_at = None
        top = await self._session.scalar(
            select(func.max(PaperWalletRow.sort_order)).where(PaperWalletRow.user_id == user_id)
        )
        wallet.sort_order = (top or 0) + 1  # back at the end of the tabs
        await self._session.flush()

    async def reorder(self, user_id: uuid.UUID, wallet_ids: list[uuid.UUID]) -> None:
        """Set the tab order. The list must name every open wallet exactly once."""

        open_ids = {w.wallet_id: w for w in await self.wallets(user_id)}
        if len(set(wallet_ids)) != len(wallet_ids) or set(wallet_ids) != set(open_ids):
            raise ExecutionError("the new order must list every open wallet exactly once")
        for position, wallet_id in enumerate(wallet_ids, start=1):
            open_ids[wallet_id].sort_order = position
        await self._session.flush()

    async def wallet(
        self, user_id: uuid.UUID | None, wallet_id: uuid.UUID, *, lock: bool = False
    ) -> PaperWalletRow:
        query = select(PaperWalletRow).where(PaperWalletRow.wallet_id == wallet_id)
        if user_id is not None:
            query = query.where(PaperWalletRow.user_id == user_id)
        if lock:
            # populate_existing: a wallet read earlier in this session is stale once the lock is
            # granted, and writing its old balance back would lose the fill that held the lock
            query = query.with_for_update().execution_options(populate_existing=True)
        found = await self._session.scalar(query)
        if found is None:
            raise ExecutionError("unknown wallet")
        return found

    async def set_limits(
        self,
        wallet: PaperWalletRow,
        *,
        leverage: int,
        max_order_value: Decimal,
        max_daily_loss: Decimal,
    ) -> None:
        if not 1 <= leverage <= 500:
            raise ExecutionError("leverage must be from 1 to 500")
        if max_order_value <= 0 or max_daily_loss <= 0:
            raise ExecutionError("the limits must be above zero")
        wallet.leverage = leverage
        wallet.max_order_value = max_order_value
        wallet.max_daily_loss = max_daily_loss
        await self._session.flush()

    # -- account ----------------------------------------------------------------------------
    async def account(self, wallet: PaperWalletRow, now: datetime) -> AccountView:
        today = now.astimezone(UTC).date()
        if wallet.day != today or wallet.day_start_equity is None:
            # the day's first reading is written down, so it must not mix the balance from before
            # a fill with the positions from after it
            await self._session.refresh(wallet, with_for_update=True)
        rows = await self._session.execute(
            select(PaperPositionRow, Instrument.display_symbol)
            .join(Instrument, Instrument.instrument_id == PaperPositionRow.instrument_id)
            .where(PaperPositionRow.wallet_id == wallet.wallet_id)
            .order_by(Instrument.display_symbol)
            .execution_options(populate_existing=True)
        )
        views: list[PositionView] = []
        for row, symbol in rows.all():
            position = Position(row.quantity, row.average_price)
            quote = await latest_quote(self._session, row.instrument_id)
            price = None
            unrealized = ZERO
            if quote is not None:
                price = quote.bid if position.quantity > 0 else quote.ask
                unrealized = position.unrealized(quote)
            views.append(
                PositionView(
                    row.instrument_id,
                    symbol,
                    position.quantity,
                    position.average_price,
                    price,
                    unrealized,
                    position.margin(price or position.average_price, wallet.leverage or 1),
                    stale=quote is None or not quote.fresh(now),
                )
            )
        equity = wallet.balance + sum((v.unrealized for v in views), ZERO)
        used = sum((v.margin for v in views), ZERO)
        if wallet.day != today or wallet.day_start_equity is None:
            wallet.day, wallet.day_start_equity = today, equity
            await self._session.flush()
        return AccountView(Account(wallet.balance, equity, used, wallet.day_start_equity), views)

    async def _position(self, wallet_id: uuid.UUID, instrument_id: uuid.UUID) -> Position:
        row = await self._session.get(PaperPositionRow, (wallet_id, instrument_id))
        return Position() if row is None else Position(row.quantity, row.average_price)

    # -- orders -----------------------------------------------------------------------------
    async def check_tradable(self, instrument_id: uuid.UUID) -> Instrument:
        instrument = await self._session.get(Instrument, instrument_id)
        if instrument is None or instrument.lifecycle_status != LifecycleStatus.ACTIVE.value:
            raise ExecutionError("unknown or inactive instrument")
        if chart_only(instrument.instrument_type):
            raise ExecutionConflict(CHART_ONLY)
        if (instrument.quote_currency or instrument.currency) != "USD":
            raise ExecutionError("demo trading covers instruments priced in US dollars only")
        return instrument

    def _event(
        self,
        order: PaperOrderRow,
        kind: str,
        now: datetime,
        price: Decimal | None = None,
        detail: str | None = None,
    ) -> None:
        order.updated_at = now
        self._session.add(
            PaperOrderEventRow(
                order_id=order.order_id, event_type=kind, at=now, price=price, detail=detail
            )
        )

    def _reject(
        self, order: PaperOrderRow, reason: RejectReason, detail: str, now: datetime
    ) -> None:
        order.status = OrderStatus.REJECTED.value
        order.reject_reason = reason.value
        order.reject_detail = detail
        self._event(order, "REJECTED", now, detail=f"{reason.value}: {detail}")

    @staticmethod
    def _request(order: PaperOrderRow) -> OrderRequest:
        return OrderRequest(
            Side(order.side),
            OrderType(order.order_type),
            order.quantity,
            order.limit_price,
            order.stop_price,
            order.stop_loss,
            order.take_profit,
            order.reduce_only,
        )

    async def _risk(
        self, wallet: PaperWalletRow, order: PaperOrderRow, price: Decimal, now: datetime
    ) -> tuple[RejectReason, str] | None:
        view = await self.account(wallet, now)
        return check_risk(
            self._request(order),
            limits=Limits(
                wallet.leverage, wallet.max_order_value, wallet.max_daily_loss, wallet.halted
            ),
            account=view.account,
            position=await self._position(wallet.wallet_id, order.instrument_id),
            price=price,
        )

    async def place_order(
        self,
        user_id: uuid.UUID,
        wallet_id: uuid.UUID,
        instrument_id: uuid.UUID,
        request: OrderRequest,
        *,
        client_order_id: str,
        now: datetime,
    ) -> PaperOrderRow:
        """Accept, fill or reject. The same ``client_order_id`` returns the first answer."""

        wallet = await self.wallet(user_id, wallet_id, lock=True)
        if wallet.archived_at is not None:
            raise ExecutionConflict("this wallet is archived; restore it to trade")
        existing = await self._session.scalar(
            select(PaperOrderRow).where(
                PaperOrderRow.wallet_id == wallet_id,
                PaperOrderRow.client_order_id == client_order_id,
            )
        )
        if existing is not None:
            return existing
        await self.check_tradable(instrument_id)
        order = PaperOrderRow(
            order_id=uuid.uuid4(),
            wallet_id=wallet_id,
            client_order_id=client_order_id,
            instrument_id=instrument_id,
            side=request.side.value,
            order_type=request.order_type.value,
            quantity=request.quantity,
            limit_price=request.limit_price,
            stop_price=request.stop_price,
            stop_loss=request.stop_loss,
            take_profit=request.take_profit,
            reduce_only=request.reduce_only,
            status=OrderStatus.WORKING.value,
            created_at=now,
            updated_at=now,
        )
        self._session.add(order)
        await self._session.flush()
        self._event(order, "CREATED", now)

        quote = await latest_quote(self._session, instrument_id)
        if quote is None or not quote.fresh(now):
            self._reject(
                order,
                RejectReason.STALE_OR_MISSING_QUOTE,
                "there is no current price; open the chart and wait for live data",
                now,
            )
        elif (problem := validate(request, quote)) is not None:
            self._reject(order, RejectReason.INVALID_ORDER, problem, now)
        else:
            # value a resting order at its own price, a market order at today's
            price = request.limit_price or request.stop_price or quote.fill_price(request.side)
            refused = await self._risk(wallet, order, price, now)
            if refused is not None:
                self._reject(order, *refused, now)
            else:
                self._event(order, "RISK_AUTHORIZED", now, price)
                fill = triggered(request, quote)
                if fill is not None:
                    await self._fill(wallet, order, fill, now)
        await self._session.flush()
        return order

    async def cancel_order(
        self, user_id: uuid.UUID, order_id: uuid.UUID, *, now: datetime
    ) -> PaperOrderRow:
        order = await self._session.get(PaperOrderRow, order_id)
        if order is None:
            raise ExecutionError("unknown order")
        await self.wallet(user_id, order.wallet_id, lock=True)
        await self._session.refresh(order)
        if order.status == OrderStatus.WORKING.value:
            order.status = OrderStatus.CANCELED.value
            self._event(order, "CANCELED", now)
            await self._session.flush()
        return order

    async def set_halted(self, wallet: PaperWalletRow, halted: bool, *, now: datetime) -> int:
        """The kill switch (M14.52): halting also cancels every working order that adds risk."""

        wallet.halted = halted
        canceled = 0
        if halted:
            rows = await self._session.execute(
                select(PaperOrderRow).where(
                    PaperOrderRow.wallet_id == wallet.wallet_id,
                    PaperOrderRow.status == OrderStatus.WORKING.value,
                    PaperOrderRow.reduce_only.is_(False),
                )
            )
            for order in rows.scalars().all():
                order.status = OrderStatus.CANCELED.value
                self._event(order, "CANCELED", now, detail="kill switch")
                canceled += 1
        await self._session.flush()
        return canceled

    async def _fill(
        self, wallet: PaperWalletRow, order: PaperOrderRow, price: Decimal, now: datetime
    ) -> None:
        side = Side(order.side)
        position = await self._position(wallet.wallet_id, order.instrument_id)
        after, realized = position.apply(side, order.quantity, price)
        row = await self._session.get(PaperPositionRow, (wallet.wallet_id, order.instrument_id))
        if after.quantity == 0:
            if row is not None:
                await self._session.delete(row)
        elif row is None:
            self._session.add(
                PaperPositionRow(
                    wallet_id=wallet.wallet_id,
                    instrument_id=order.instrument_id,
                    quantity=after.quantity,
                    average_price=after.average_price,
                )
            )
        else:
            row.quantity, row.average_price = after.quantity, after.average_price
        wallet.balance += realized
        order.status = OrderStatus.FILLED.value
        order.fill_price = price
        self._event(order, "FILLED", now, price)
        self._session.add(
            PaperFillRow(
                order_id=order.order_id,
                wallet_id=wallet.wallet_id,
                instrument_id=order.instrument_id,
                side=order.side,
                quantity=order.quantity,
                price=price,
                realized=realized,
                executed_at=now,
            )
        )
        await self._session.flush()
        await self._cancel_exits(order, after, now)
        if not order.reduce_only:
            await self._add_exits(order, after, now)
        await self._session.flush()

    async def _cancel_exits(self, filled: PaperOrderRow, after: Position, now: datetime) -> None:
        """The other half of an exit pair, and every exit once there is nothing left to close."""

        rows = await self._session.execute(
            select(PaperOrderRow).where(
                PaperOrderRow.wallet_id == filled.wallet_id,
                PaperOrderRow.instrument_id == filled.instrument_id,
                PaperOrderRow.status == OrderStatus.WORKING.value,
                PaperOrderRow.reduce_only.is_(True),
            )
        )
        for order in rows.scalars().all():
            closes_nothing = after.quantity == 0 or (order.side == Side.SELL.value) != (
                after.quantity > 0
            )
            sibling = filled.exit_group is not None and order.exit_group == filled.exit_group
            if sibling or closes_nothing:
                order.status = OrderStatus.CANCELED.value
                self._event(order, "CANCELED", now, detail="nothing left to protect")

    async def _add_exits(self, entry: PaperOrderRow, after: Position, now: datetime) -> None:
        """The stop loss and take profit of a filled entry, as reduce-only orders. An order that
        only reduced the opposite position opened nothing, so it has nothing to protect."""

        if after.quantity == 0 or (entry.side == Side.BUY.value) != (after.quantity > 0):
            return
        group = uuid.uuid4()
        side = Side.SELL if entry.side == Side.BUY.value else Side.BUY
        for kind, price, label in (
            (OrderType.STOP, entry.stop_loss, "sl"),
            (OrderType.LIMIT, entry.take_profit, "tp"),
        ):
            if price is None:
                continue
            order = PaperOrderRow(
                order_id=uuid.uuid4(),
                wallet_id=entry.wallet_id,
                client_order_id=f"{entry.client_order_id}:{label}",
                instrument_id=entry.instrument_id,
                side=side.value,
                order_type=kind.value,
                quantity=min(entry.quantity, abs(after.quantity)),
                limit_price=price if kind is OrderType.LIMIT else None,
                stop_price=price if kind is OrderType.STOP else None,
                reduce_only=True,
                exit_group=group,
                status=OrderStatus.WORKING.value,
                created_at=now,
                updated_at=now,
            )
            self._session.add(order)
            await self._session.flush()  # the order exists before its history does
            self._event(order, "CREATED", now, price, "exit of an entry")

    # -- the engine -------------------------------------------------------------------------
    async def evaluate(self, wallet_id: uuid.UUID, now: datetime) -> int:
        """Fill what the current quotes reach. Returns how many orders filled."""

        wallet = await self.wallet(None, wallet_id, lock=True)
        rows = await self._session.execute(
            select(PaperOrderRow)
            .where(
                PaperOrderRow.wallet_id == wallet_id,
                PaperOrderRow.status == OrderStatus.WORKING.value,
            )
            .order_by(PaperOrderRow.created_at, PaperOrderRow.order_id)
        )
        filled = 0
        for order in list(rows.scalars().all()):
            if order.status != OrderStatus.WORKING.value:
                continue  # canceled by an earlier fill in this pass
            quote = await latest_quote(self._session, order.instrument_id)
            if quote is None or not quote.fresh(now):
                continue
            request = self._request(order)
            price = triggered(request, quote, stop_hit=order.stop_hit)
            if price is None:
                if request.order_type is OrderType.STOP_LIMIT and not order.stop_hit:
                    reached = quote.fill_price(request.side)
                    stop = request.stop_price or ZERO
                    if (reached >= stop) if request.side is Side.BUY else (reached <= stop):
                        order.stop_hit = True
                        self._event(order, "STOP_REACHED", now, reached)
                continue
            position = await self._position(wallet_id, order.instrument_id)
            if order.reduce_only:
                # same side as the position: it would add to it, past every risk check
                if position.quantity == 0 or (order.side == Side.BUY.value) == (
                    position.quantity > 0
                ):
                    order.status = OrderStatus.CANCELED.value
                    self._event(order, "CANCELED", now, detail="nothing left to protect")
                    continue
                order.quantity = min(order.quantity, abs(position.quantity))
            elif (refused := await self._risk(wallet, order, price, now)) is not None:
                self._reject(order, *refused, now)  # M15.15: checked again before it fills
                continue
            await self._fill(wallet, order, price, now)
            filled += 1
        await self._session.flush()
        return filled

    async def active_instruments(self) -> list[uuid.UUID]:
        """Instruments that need a live price: working orders and open positions."""

        orders = await self._session.execute(
            select(PaperOrderRow.instrument_id)
            .where(PaperOrderRow.status == OrderStatus.WORKING.value)
            .distinct()
        )
        positions = await self._session.execute(select(PaperPositionRow.instrument_id).distinct())
        return sorted({*orders.scalars().all(), *positions.scalars().all()}, key=str)

    async def wallets_to_roll(self, now: datetime) -> list[uuid.UUID]:
        """Wallets holding a position whose day has not been opened yet. Without this the daily
        loss limit would start counting only when somebody looks at the wallet."""

        today = now.astimezone(UTC).date()
        rows = await self._session.execute(
            select(PaperWalletRow.wallet_id)
            .join(PaperPositionRow, PaperPositionRow.wallet_id == PaperWalletRow.wallet_id)
            .where(PaperWalletRow.day.is_distinct_from(today))
            .distinct()
        )
        return list(rows.scalars().all())

    async def wallets_with_working_orders(self) -> list[uuid.UUID]:
        rows = await self._session.execute(
            select(PaperOrderRow.wallet_id)
            .where(PaperOrderRow.status == OrderStatus.WORKING.value)
            .distinct()
        )
        return list(rows.scalars().all())
