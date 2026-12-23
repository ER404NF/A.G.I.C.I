"""The money and order rules of demo trading, with no database or clock of their own (ADR-0101).

All amounts are ``Decimal``. A position is one net quantity per instrument: positive is long,
negative is short. Margin is notional divided by the wallet's leverage.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum

ZERO = Decimal(0)
#: a quote this far from now never fills an order (ADR-0101, rule 5); a project choice
MAX_QUOTE_AGE = timedelta(seconds=10)
_QUANTITY_STEP = Decimal("0.00000001")


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(StrEnum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    STOP = "STOP"
    STOP_LIMIT = "STOP_LIMIT"


class OrderStatus(StrEnum):
    """The M15.6 states this prototype can reach."""

    WORKING = "WORKING"
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"


class RejectReason(StrEnum):
    LIMITS_NOT_SET = "LIMITS_NOT_SET"
    KILL_SWITCH = "KILL_SWITCH"
    STALE_OR_MISSING_QUOTE = "STALE_OR_MISSING_QUOTE"
    INVALID_ORDER = "INVALID_ORDER"
    MAX_ORDER_VALUE = "MAX_ORDER_VALUE"
    INSUFFICIENT_MARGIN = "INSUFFICIENT_MARGIN"
    DAILY_LOSS_LIMIT = "DAILY_LOSS_LIMIT"


@dataclass(frozen=True)
class Quote:
    bid: Decimal
    ask: Decimal
    at: datetime

    def fresh(self, now: datetime) -> bool:
        # abs(): a provider clock a little ahead of ours is still a current quote
        return self.bid > 0 and self.ask >= self.bid and abs(now - self.at) <= MAX_QUOTE_AGE

    def fill_price(self, side: Side) -> Decimal:
        return self.ask if side is Side.BUY else self.bid


@dataclass(frozen=True)
class OrderRequest:
    side: Side
    order_type: OrderType
    quantity: Decimal
    limit_price: Decimal | None = None
    stop_price: Decimal | None = None
    stop_loss: Decimal | None = None
    take_profit: Decimal | None = None
    reduce_only: bool = False


def quantity_for_margin(margin: Decimal, leverage: int, price: Decimal) -> Decimal:
    """ "Enter with $10" at 1:100 is a $1000 position. Rounded DOWN: never more than asked."""

    if margin <= 0 or leverage < 1 or price <= 0:
        raise ValueError("margin, leverage and price must be positive")
    return (margin * leverage / price).quantize(_QUANTITY_STEP, rounding=ROUND_DOWN)


def validate(request: OrderRequest, quote: Quote) -> str | None:
    """Why the order makes no sense, or None."""

    if request.quantity <= 0:
        return "quantity must be above zero"
    needs_limit = request.order_type in (OrderType.LIMIT, OrderType.STOP_LIMIT)
    needs_stop = request.order_type in (OrderType.STOP, OrderType.STOP_LIMIT)
    if needs_limit != (request.limit_price is not None):
        return "a limit price belongs to limit and stop-limit orders, and only to them"
    if needs_stop != (request.stop_price is not None):
        return "a stop price belongs to stop and stop-limit orders, and only to them"
    for price in (request.limit_price, request.stop_price, request.stop_loss, request.take_profit):
        if price is not None and price <= 0:
            return "prices must be above zero"
    buying = request.side is Side.BUY
    if request.stop_price is not None:
        # a stop enters in the direction of the move: above the market to buy, below to sell
        if buying and request.stop_price <= quote.ask:
            return "a buy stop must be above the ask"
        if not buying and request.stop_price >= quote.bid:
            return "a sell stop must be below the bid"
    reference = request.limit_price or request.stop_price or quote.fill_price(request.side)
    if request.stop_loss is not None and (request.stop_loss >= reference) == buying:
        return "the stop loss must be on the losing side of the entry"
    if request.take_profit is not None and (request.take_profit <= reference) == buying:
        return "the take profit must be on the winning side of the entry"
    return None


def triggered(request: OrderRequest, quote: Quote, *, stop_hit: bool = False) -> Decimal | None:
    """The fill price if this quote fills the order, else None.

    A limit fills at the market when the market is at the limit or better, never worse. A stop
    becomes a market order when the price reaches it; a stop-limit becomes a limit order
    (``stop_hit`` remembers that the stop was reached on an earlier quote).
    """

    buying = request.side is Side.BUY
    price = quote.fill_price(request.side)
    if request.order_type in (OrderType.STOP, OrderType.STOP_LIMIT) and not stop_hit:
        if request.stop_price is None:
            raise ValueError("a stop order needs a stop price")
        if not (price >= request.stop_price if buying else price <= request.stop_price):
            return None
    if request.order_type in (OrderType.LIMIT, OrderType.STOP_LIMIT):
        if request.limit_price is None:
            raise ValueError("a limit order needs a limit price")
        if not (price <= request.limit_price if buying else price >= request.limit_price):
            return None
    return price


@dataclass(frozen=True)
class Position:
    quantity: Decimal = ZERO
    average_price: Decimal = ZERO

    def apply(self, side: Side, quantity: Decimal, price: Decimal) -> tuple[Position, Decimal]:
        """The position after a fill, and the profit or loss it realized."""

        signed = quantity if side is Side.BUY else -quantity
        total = self.quantity + signed
        if self.quantity == 0 or (self.quantity > 0) == (signed > 0):
            average = (abs(self.quantity) * self.average_price + quantity * price) / abs(total)
            return Position(total, average), ZERO
        closed = min(quantity, abs(self.quantity))
        direction = 1 if self.quantity > 0 else -1
        realized = (price - self.average_price) * closed * direction
        if total == 0:
            return Position(), realized
        flipped = (total > 0) != (self.quantity > 0)
        return Position(total, price if flipped else self.average_price), realized

    def unrealized(self, quote: Quote) -> Decimal:
        """At the price the position could be closed now."""

        if self.quantity == 0:
            return ZERO
        closing = quote.bid if self.quantity > 0 else quote.ask
        return (closing - self.average_price) * self.quantity

    def margin(self, price: Decimal, leverage: int) -> Decimal:
        return abs(self.quantity) * price / leverage


@dataclass(frozen=True)
class Limits:
    """Set by the wallet's owner; nothing here has a default (M14.6)."""

    leverage: int | None
    max_order_value: Decimal | None
    max_daily_loss: Decimal | None
    halted: bool = False


@dataclass(frozen=True)
class Account:
    balance: Decimal  # cash including realized profit and loss
    equity: Decimal  # balance plus unrealized
    used_margin: Decimal
    day_start_equity: Decimal

    @property
    def free_margin(self) -> Decimal:
        return self.equity - self.used_margin


def check_risk(
    request: OrderRequest,
    *,
    limits: Limits,
    account: Account,
    position: Position,
    price: Decimal,
) -> tuple[RejectReason, str] | None:
    """The deterministic gate every order passes (ADR-0101, rule 3). An order that only reduces
    a position is always allowed to close risk (M14.38), even when halted or past the loss limit."""

    if limits.leverage is None or limits.max_order_value is None or limits.max_daily_loss is None:
        return RejectReason.LIMITS_NOT_SET, "set leverage, largest order and daily loss first"
    signed = request.quantity if request.side is Side.BUY else -request.quantity
    reducing = (
        position.quantity != 0
        and (position.quantity > 0) != (signed > 0)
        and abs(signed) <= abs(position.quantity)
    )
    if request.reduce_only and not reducing:
        return RejectReason.INVALID_ORDER, "there is nothing that size to close"
    if reducing:
        return None
    if limits.halted:
        return RejectReason.KILL_SWITCH, "new orders are halted for this wallet"
    if account.day_start_equity - account.equity >= limits.max_daily_loss:
        return RejectReason.DAILY_LOSS_LIMIT, "today's loss limit is reached"
    value = request.quantity * price
    if value > limits.max_order_value:
        return RejectReason.MAX_ORDER_VALUE, f"the order is worth {value:.2f}, above your limit"
    after = abs(position.quantity + signed) * price / limits.leverage
    needed = after - position.margin(price, limits.leverage)
    if needed > account.free_margin:
        return RejectReason.INSUFFICIENT_MARGIN, f"needs {needed:.2f} margin"
    return None
