"""ADR-0101: the money and order rules of demo trading."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from trading_platform.execution.domain import (
    Account,
    Limits,
    OrderRequest,
    OrderType,
    Position,
    Quote,
    RejectReason,
    Side,
    check_risk,
    quantity_for_margin,
    triggered,
    validate,
)

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
QUOTE = Quote(bid=D("1.1000"), ask=D("1.1002"), at=NOW)
LIMITS = Limits(leverage=30, max_order_value=D(5000), max_daily_loss=D(100))
FLAT = Account(balance=D(1000), equity=D(1000), used_margin=D(0), day_start_equity=D(1000))


def order(
    side: Side = Side.BUY, kind: OrderType = OrderType.MARKET, **changes: object
) -> OrderRequest:
    return replace(OrderRequest(side, kind, D(100)), **changes)  # type: ignore[arg-type]


def test_ten_dollars_at_leverage_100_is_a_thousand_dollar_position() -> None:
    quantity = quantity_for_margin(D(10), 100, D("1.1002"))
    assert quantity == D("908.92564988")
    assert quantity * D("1.1002") <= D(1000)  # rounded down, never more than asked
    with pytest.raises(ValueError):
        quantity_for_margin(D(0), 100, D(1))


@pytest.mark.parametrize(
    ("age", "fresh"), [(0, True), (10, True), (11, False), (-10, True), (-11, False)]
)
def test_only_a_current_quote_counts(age: int, fresh: bool) -> None:
    assert QUOTE.fresh(NOW + timedelta(seconds=age)) is fresh


def test_a_crossed_or_empty_quote_is_never_used() -> None:
    assert not Quote(D("1.2"), D("1.1"), NOW).fresh(NOW)
    assert not Quote(D(0), D("1.1"), NOW).fresh(NOW)


def test_a_buy_pays_the_ask_and_a_sell_gets_the_bid() -> None:
    assert triggered(order(), QUOTE) == D("1.1002")
    assert triggered(order(Side.SELL), QUOTE) == D("1.1000")


@pytest.mark.parametrize(
    ("side", "kind", "prices", "fills"),
    [
        (Side.BUY, OrderType.LIMIT, {"limit_price": D("1.1001")}, False),
        (Side.BUY, OrderType.LIMIT, {"limit_price": D("1.1002")}, True),
        (Side.SELL, OrderType.LIMIT, {"limit_price": D("1.1001")}, False),
        (Side.SELL, OrderType.LIMIT, {"limit_price": D("1.0999")}, True),
        (Side.BUY, OrderType.STOP, {"stop_price": D("1.1002")}, True),
        (Side.BUY, OrderType.STOP, {"stop_price": D("1.1003")}, False),
        (Side.SELL, OrderType.STOP, {"stop_price": D("1.1000")}, True),
        (
            Side.BUY,
            OrderType.STOP_LIMIT,
            {"stop_price": D("1.1001"), "limit_price": D("1.1001")},
            False,
        ),
    ],
)
def test_resting_orders_fill_only_at_their_price_or_better(
    side: Side, kind: OrderType, prices: dict[str, D], fills: bool
) -> None:
    assert (triggered(order(side, kind, **prices), QUOTE) is not None) is fills


def test_a_stop_limit_remembers_that_its_stop_was_reached() -> None:
    request = order(kind=OrderType.STOP_LIMIT, stop_price=D("1.1010"), limit_price=D("1.1005"))
    assert triggered(request, QUOTE) is None  # stop not reached
    assert triggered(request, QUOTE, stop_hit=True) == D("1.1002")


@pytest.mark.parametrize(
    "request_",
    [
        order(quantity=D(0)),
        order(limit_price=D(1)),
        order(kind=OrderType.LIMIT),
        order(kind=OrderType.STOP, stop_price=D("1.0")),
        order(stop_loss=D("1.2")),
        order(take_profit=D("1.0")),
        order(Side.SELL, stop_loss=D("1.0")),
    ],
)
def test_orders_that_make_no_sense_are_named(request_: OrderRequest) -> None:
    assert validate(request_, QUOTE) is not None


def test_a_sensible_order_with_both_exits_passes() -> None:
    assert validate(order(stop_loss=D("1.09"), take_profit=D("1.11")), QUOTE) is None


def test_positions_average_realize_and_flip() -> None:
    position, realized = Position().apply(Side.BUY, D(100), D(10))
    position, realized = position.apply(Side.BUY, D(100), D(12))
    assert (position.quantity, position.average_price, realized) == (D(200), D(11), 0)
    position, realized = position.apply(Side.SELL, D(50), D(13))
    assert (position.quantity, position.average_price, realized) == (D(150), D(11), D(100))
    position, realized = position.apply(Side.SELL, D(250), D(9))
    assert (position.quantity, position.average_price, realized) == (D(-100), D(9), D(-300))
    assert position.unrealized(Quote(D(7), D(8), NOW)) == D(100)  # a short closes at the ask
    closed, realized = position.apply(Side.BUY, D(100), D(8))
    assert closed == Position() and realized == D(100)


@pytest.mark.parametrize(
    ("limits", "account", "request_", "reason"),
    [
        (Limits(None, D(1), D(1)), FLAT, order(), RejectReason.LIMITS_NOT_SET),
        (replace(LIMITS, halted=True), FLAT, order(), RejectReason.KILL_SWITCH),
        (LIMITS, replace(FLAT, equity=D(900)), order(), RejectReason.DAILY_LOSS_LIMIT),
        (LIMITS, FLAT, order(quantity=D(10000)), RejectReason.MAX_ORDER_VALUE),
        (
            LIMITS,
            replace(FLAT, equity=D(1000), used_margin=D(999)),
            order(),
            RejectReason.INSUFFICIENT_MARGIN,
        ),
        (LIMITS, FLAT, order(reduce_only=True), RejectReason.INVALID_ORDER),
    ],
)
def test_every_order_passes_the_risk_gate(
    limits: Limits, account: Account, request_: OrderRequest, reason: RejectReason
) -> None:
    result = check_risk(
        request_, limits=limits, account=account, position=Position(), price=D("1.1002")
    )
    assert result is not None and result[0] is reason


def test_closing_risk_is_always_allowed_even_when_halted_and_past_the_limit() -> None:
    result = check_risk(
        order(Side.SELL, reduce_only=True),
        limits=replace(LIMITS, halted=True),
        account=replace(FLAT, equity=D(10), used_margin=D(999)),
        position=Position(D(100), D("1.2")),
        price=D("1.1"),
    )
    assert result is None


def test_selling_more_than_is_held_is_new_risk_not_a_close() -> None:
    result = check_risk(
        order(Side.SELL, quantity=D(101)),
        limits=replace(LIMITS, halted=True),
        account=FLAT,
        position=Position(D(100), D(1)),
        price=D("1.1"),
    )
    assert result is not None and result[0] is RejectReason.KILL_SWITCH
