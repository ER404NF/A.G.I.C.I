"""The AI trader roster and its retirement review. Callers own the commit.

Nothing here trades. Retiring a trader halts its wallet (so nothing can trade there) and writes
down what happened; every order, fill and note stays in the database.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.execution.domain import OrderStatus
from trading_platform.execution.models import (
    PaperFillRow,
    PaperOrderRow,
    PaperPositionRow,
    PaperWalletRow,
)
from trading_platform.execution.service import ExecutionError, PaperService
from trading_platform.local_ai.catalog import BY_TAG
from trading_platform.traders.models import AiTraderRetirementRow, AiTraderRow

NAME_MAX = 80
LESSONS_MAX = 4000
PLAYBOOK_MAX = 8000


class TraderError(ValueError):
    """A request that cannot be served: an unknown trader or a bad value."""


class TraderConflict(TraderError):
    """A valid request that the trader's or wallet's current state does not allow."""


def _money(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f")


@dataclass(frozen=True)
class Review:
    """The first step of retiring: what this trader actually did."""

    initial_balance: Decimal
    equity: Decimal
    realized: Decimal
    orders: int
    filled: int
    rejected: int
    canceled: int
    working: int
    open_positions: int
    first_order_at: datetime | None
    last_order_at: datetime | None

    @property
    def result(self) -> Decimal:
        return self.equity - self.initial_balance

    def snapshot(self) -> dict[str, object]:
        """The review as stored with the retirement (text only, so nothing is rounded twice)."""

        return {
            "initial_balance": _money(self.initial_balance),
            "equity": _money(self.equity),
            "result": _money(self.result),
            "realized": _money(self.realized),
            "orders": self.orders,
            "filled": self.filled,
            "rejected": self.rejected,
            "canceled": self.canceled,
            "working": self.working,
            "open_positions": self.open_positions,
            "first_order_at": self.first_order_at.isoformat() if self.first_order_at else None,
            "last_order_at": self.last_order_at.isoformat() if self.last_order_at else None,
        }


class TraderService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._paper = PaperService(session)

    # -- reading ----------------------------------------------------------------------------
    async def traders(self, user_id: uuid.UUID, *, retired: bool = False) -> list[AiTraderRow]:
        query = select(AiTraderRow).where(AiTraderRow.user_id == user_id)
        if retired:
            query = query.where(AiTraderRow.status == "RETIRED").order_by(
                AiTraderRow.retired_at.desc(), AiTraderRow.trader_id
            )
        else:
            query = query.where(AiTraderRow.status != "RETIRED").order_by(
                AiTraderRow.sort_order, AiTraderRow.created_at, AiTraderRow.trader_id
            )
        return list((await self._session.execute(query)).scalars().all())

    async def trader(
        self, user_id: uuid.UUID, trader_id: uuid.UUID, *, lock: bool = False
    ) -> AiTraderRow:
        query = select(AiTraderRow).where(
            AiTraderRow.trader_id == trader_id, AiTraderRow.user_id == user_id
        )
        if lock:
            query = query.with_for_update()
        found = await self._session.scalar(query)
        if found is None:
            raise TraderError("unknown trader")
        return found

    async def retirement(self, trader_id: uuid.UUID) -> AiTraderRetirementRow | None:
        return await self._session.get(AiTraderRetirementRow, trader_id)

    async def wallet_names(self, wallet_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not wallet_ids:
            return {}
        rows = await self._session.execute(
            select(PaperWalletRow.wallet_id, PaperWalletRow.name).where(
                PaperWalletRow.wallet_id.in_(wallet_ids)
            )
        )
        return {wallet_id: name for wallet_id, name in rows.all()}

    # -- changing ---------------------------------------------------------------------------
    @staticmethod
    def _name(name: str) -> str:
        name = name.strip()
        if not name or len(name) > NAME_MAX:
            raise TraderError(f"a trader name is 1 to {NAME_MAX} characters")
        return name

    @staticmethod
    def _model(tag: str) -> str:
        if tag not in BY_TAG:
            raise TraderError("choose a model from the app's list")
        return tag

    @staticmethod
    def _playbook(text: str) -> str:
        if len(text) > PLAYBOOK_MAX:
            raise TraderError(f"the playbook is at most {PLAYBOOK_MAX} characters")
        return text.strip()

    async def create(
        self,
        user_id: uuid.UUID,
        *,
        name: str,
        wallet_id: uuid.UUID,
        model_tag: str,
        playbook: str,
        max_live: int,
    ) -> AiTraderRow:
        name, model_tag, playbook = (
            self._name(name),
            self._model(model_tag),
            self._playbook(playbook),
        )
        try:
            wallet = await self._paper.wallet(user_id, wallet_id, lock=True)
        except ExecutionError:
            raise TraderError("unknown wallet") from None
        if wallet.archived_at is not None:
            raise TraderConflict("this wallet is archived; restore it first")
        taken = await self._session.scalar(
            select(func.count())
            .select_from(AiTraderRow)
            .where(AiTraderRow.wallet_id == wallet_id, AiTraderRow.status != "RETIRED")
        )
        if taken:
            raise TraderConflict("this wallet already has an AI trader")
        live = await self._session.scalar(
            select(func.count())
            .select_from(AiTraderRow)
            .where(AiTraderRow.user_id == user_id, AiTraderRow.status != "RETIRED")
        )
        if (live or 0) >= max_live:
            raise TraderConflict(
                f"this computer is set for {max_live} AI traders at a time; retire one first"
            )
        top = await self._session.scalar(
            select(func.max(AiTraderRow.sort_order)).where(AiTraderRow.user_id == user_id)
        )
        row = AiTraderRow(
            user_id=user_id,
            wallet_id=wallet_id,
            name=name,
            model_tag=model_tag,
            playbook=playbook,
            sort_order=(top or 0) + 1,
        )
        self._session.add(row)
        await self._session.flush()
        return row

    @staticmethod
    def _live(trader: AiTraderRow) -> None:
        if trader.status == "RETIRED":
            raise TraderConflict("this trader is retired")

    async def update(
        self,
        trader: AiTraderRow,
        *,
        name: str | None,
        model_tag: str | None,
        playbook: str | None,
    ) -> None:
        self._live(trader)
        if name is not None:
            trader.name = self._name(name)
        if model_tag is not None:
            trader.model_tag = self._model(model_tag)
        if playbook is not None:
            trader.playbook = self._playbook(playbook)
        await self._session.flush()

    async def set_paused(self, trader: AiTraderRow, paused: bool) -> None:
        self._live(trader)
        trader.status = "PAUSED" if paused else "ACTIVE"
        await self._session.flush()

    async def reorder(self, user_id: uuid.UUID, trader_ids: list[uuid.UUID]) -> None:
        live = {t.trader_id: t for t in await self.traders(user_id)}
        if len(set(trader_ids)) != len(trader_ids) or set(trader_ids) != set(live):
            raise TraderError("the new order must list every live trader exactly once")
        for position, trader_id in enumerate(trader_ids, start=1):
            live[trader_id].sort_order = position
        await self._session.flush()

    # -- retiring ---------------------------------------------------------------------------
    async def review(self, trader: AiTraderRow, now: datetime) -> Review:
        wallet = await self._paper.wallet(trader.user_id, trader.wallet_id)
        account = (await self._paper.account(wallet, now)).account
        grouped = await self._session.execute(
            select(PaperOrderRow.status, func.count())
            .where(PaperOrderRow.wallet_id == wallet.wallet_id)
            .group_by(PaperOrderRow.status)
        )
        counts: dict[str, int] = {status: int(n) for status, n in grouped.all()}
        span = (
            await self._session.execute(
                select(
                    func.min(PaperOrderRow.created_at), func.max(PaperOrderRow.created_at)
                ).where(PaperOrderRow.wallet_id == wallet.wallet_id)
            )
        ).one()
        realized = await self._session.scalar(
            select(func.coalesce(func.sum(PaperFillRow.realized), 0)).where(
                PaperFillRow.wallet_id == wallet.wallet_id
            )
        )
        open_positions = await self._session.scalar(
            select(func.count())
            .select_from(PaperPositionRow)
            .where(PaperPositionRow.wallet_id == wallet.wallet_id, PaperPositionRow.quantity != 0)
        )
        return Review(
            initial_balance=wallet.initial_balance,
            equity=account.equity,
            realized=Decimal(realized or 0),
            orders=sum(counts.values()),
            filled=counts.get(OrderStatus.FILLED.value, 0),
            rejected=counts.get(OrderStatus.REJECTED.value, 0),
            canceled=counts.get(OrderStatus.CANCELED.value, 0),
            working=counts.get(OrderStatus.WORKING.value, 0),
            open_positions=int(open_positions or 0),
            first_order_at=span[0],
            last_order_at=span[1],
        )

    async def retire(
        self, trader: AiTraderRow, *, lessons: str, playbook: str, now: datetime
    ) -> AiTraderRetirementRow:
        """Steps 2 and 3 of the review, after the owner has seen step 1 (the history)."""

        self._live(trader)
        lessons = lessons.strip()
        if not lessons or len(lessons) > LESSONS_MAX:
            raise TraderError(f"write down what was learned (1 to {LESSONS_MAX} characters)")
        playbook = self._playbook(playbook)
        # locked before it is looked at: no order can slip in between the review and the halt
        wallet = await self._paper.wallet(trader.user_id, trader.wallet_id, lock=True)
        review = await self.review(trader, now)
        if review.open_positions or review.working:
            raise TraderConflict(
                "close this trader's positions and cancel its working orders before retiring it"
            )
        await self._paper.set_halted(wallet, True, now=now)
        record = AiTraderRetirementRow(
            trader_id=trader.trader_id,
            history=review.snapshot(),
            lessons=lessons,
            playbook_before=trader.playbook,
            playbook_after=playbook,
            retired_at=now,
        )
        self._session.add(record)
        trader.playbook = playbook
        trader.status = "RETIRED"
        trader.retired_at = now
        await self._session.flush()
        return record
