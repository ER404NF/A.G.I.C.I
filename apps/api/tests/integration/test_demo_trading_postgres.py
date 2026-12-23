"""ADR-0101: demo trading over real PostgreSQL and the real HTTP stack.

Prices are rows in ``latest_market_quotes``, the table the live feed fills; nothing here reaches a
provider or a broker.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from tests.integration.conftest import Factory
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.api.dependencies import get_db
from trading_platform.core.clock import Clock
from trading_platform.db.models.user import User
from trading_platform.execution.domain import OrderRequest, OrderType, Side
from trading_platform.execution.engine import DemoEngine
from trading_platform.execution.models import PaperFillRow, PaperOrderRow, PaperWalletRow
from trading_platform.execution.service import PaperService
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.fx_pairs import ensure_fx_pairs, pair_id
from trading_platform.instruments.models import Instrument
from trading_platform.marketdata.bus import (
    MAX_SUBSCRIPTIONS_PER_REQUEST,
    Channel,
    MarketDataBus,
    Resolution,
)

COOKIE = "trading_session_dev"
BASE = "http://testserver"
BTC = uuid.UUID(int=0xB7C)
YEN = uuid.UUID(int=0x1E2)


@dataclass
class Env:
    client: httpx.AsyncClient
    csrf: dict[str, str]
    owner: uuid.UUID
    factory: Factory
    clock: Clock  # the app's clock: quotes are dated by it

    async def quote(
        self, bid: str, ask: str, *, age: float = 0, instrument: uuid.UUID = BTC
    ) -> None:
        received = int((self.clock.now() - timedelta(seconds=age)).timestamp() * 1e9)
        async with self.factory() as session:
            await session.execute(
                text(
                    "INSERT INTO latest_market_quotes (instrument_id, provider_id, feed_id, "
                    "bid_price, ask_price, event_time_ns, received_at_ns, quality) VALUES "
                    "(:i, 'coinbase_exchange', 'f', :b, :a, :t, :t, 'EXCHANGE_PUBLIC_LIVE') "
                    "ON CONFLICT (instrument_id, provider_id, feed_id) DO UPDATE SET "
                    "bid_price = :b, ask_price = :a, event_time_ns = :t, received_at_ns = :t"
                ),
                {"i": instrument, "b": Decimal(bid), "a": Decimal(ask), "t": received},
            )
            await session.commit()

    async def post(self, path: str, body: dict[str, object]) -> httpx.Response:
        return await self.client.post(f"/api/v1/demo{path}", json=body, headers=self.csrf)

    async def put(self, path: str, body: dict[str, object]) -> httpx.Response:
        return await self.client.put(f"/api/v1/demo{path}", json=body, headers=self.csrf)

    async def wallet(self, *, limits: bool = True, balance: str = "1000") -> str:
        made = await self.post("/wallets", {"name": "Practice", "balance": balance})
        assert made.status_code == 201, made.text
        wallet_id = made.json()["wallet_id"]
        if limits:
            done = await self.put(
                f"/wallets/{wallet_id}/limits",
                {"leverage": 100, "max_order_value": "5000", "max_daily_loss": "200"},
            )
            assert done.status_code == 200, done.text
        return str(wallet_id)

    async def order(self, wallet: str, **body: object) -> dict[str, object]:
        sent = {
            "instrument_id": str(BTC),
            "side": "BUY",
            "client_order_id": uuid.uuid4().hex,
            **body,
        }
        response = await self.post(f"/wallets/{wallet}/orders", sent)
        assert response.status_code == 200, response.text
        return response.json()  # type: ignore[no-any-return]

    async def detail(self, wallet: str) -> dict[str, object]:
        response = await self.client.get(f"/api/v1/demo/wallets/{wallet}")
        assert response.status_code == 200, response.text
        return response.json()  # type: ignore[no-any-return]

    async def engine(self) -> int:
        bus = MarketDataBus(_Accept())
        engine = DemoEngine(self.factory, bus, lambda snapshots: _Accept(), now=self.clock.now)
        return await engine.run_once()


class _Accept:
    def resolve(self, instrument_id: uuid.UUID, channel: Channel) -> Resolution:
        return Resolution(provider_id="coinbase_exchange", feed_id="f", quality=None, rejected=None)


@pytest.fixture
async def env(settings_factory, factory: Factory) -> AsyncIterator[Env]:  # type: ignore[no-untyped-def]
    app, repo, clock, _ = build_auth_app(
        settings_factory, session_cookie_name=COOKIE, session_cookie_secure=False
    )
    owner = next(iter(repo.users.values()))
    async with factory() as session:
        session.add(
            User(id=owner.id, email=owner.email, password_hash="x", updated_at=owner.updated_at)
        )
        for instrument_id, symbol, quote in ((BTC, "BTC-USD", "USD"), (YEN, "USD-JPY", "JPY")):
            session.add(
                Instrument(
                    instrument_id=instrument_id,
                    instrument_type=InstrumentType.CRYPTO_SPOT_PAIR.value,
                    display_symbol=symbol,
                    display_name=symbol,
                    quote_currency=quote,
                    lifecycle_status=LifecycleStatus.ACTIVE.value,
                    classification_source="test",
                    classification_confidence=Decimal(1),
                )
            )
        await session.commit()

    async def _db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _db
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE)
    login = await client.post(
        "/api/v1/auth/login", json={"email": owner.email, "password": PASSWORD}
    )
    assert login.status_code == 200, login.text
    try:
        csrf = {"X-CSRF-Token": client.cookies["trading_csrf"]}
        yield Env(client, csrf, owner.id, factory, clock)
    finally:
        await client.aclose()


async def test_the_routes_need_the_owner_and_csrf(env: Env) -> None:
    anonymous = httpx.AsyncClient(transport=env.client._transport, base_url=BASE)  # noqa: SLF001
    assert (await anonymous.get("/api/v1/demo/wallets")).status_code == 401
    refused = await env.client.post("/api/v1/demo/wallets", json={"name": "x", "balance": "1"})
    assert refused.status_code == 403
    await anonymous.aclose()


async def test_a_wallet_cannot_trade_until_its_owner_sets_limits(env: Env) -> None:
    wallet = await env.wallet(limits=False)
    await env.quote("100", "101")
    order = await env.order(wallet, quantity="1")
    assert (order["status"], order["reject_reason"]) == ("REJECTED", "LIMITS_NOT_SET")
    body = await env.detail(wallet)
    assert body["ready"] is False and body["environment"] == "PAPER" and body["positions"] == []


async def test_no_current_price_means_no_fill(env: Env) -> None:
    wallet = await env.wallet()
    assert (await env.order(wallet, quantity="1"))["reject_reason"] == "STALE_OR_MISSING_QUOTE"
    await env.quote("100", "101", age=60)
    assert (await env.order(wallet, quantity="1"))["reject_reason"] == "STALE_OR_MISSING_QUOTE"


async def test_ten_dollars_buys_a_thousand_dollar_position_and_closes_at_the_bid(env: Env) -> None:
    wallet = await env.wallet()
    await env.quote("99", "100")
    bought = await env.order(wallet, margin="10")
    assert (bought["status"], bought["quantity"], bought["fill_price"]) == ("FILLED", "10", "100")
    held = await env.detail(wallet)
    assert held["positions"][0]["quantity"] == "10"  # type: ignore[index]
    assert held["positions"][0]["unrealized"] == "-10.00"  # type: ignore[index]
    assert held["used_margin"] == "9.90" and held["equity"] == "990.00"

    await env.quote("110", "111")
    sold = await env.order(wallet, side="SELL", quantity="10", reduce_only=True)
    after = await env.detail(wallet)
    assert sold["fill_price"] == "110" and after["positions"] == []
    assert after["balance"] == after["equity"] == "1100.00" and after["used_margin"] == "0.00"


async def test_the_same_client_order_id_is_one_order(env: Env) -> None:
    wallet = await env.wallet()
    await env.quote("99", "100")
    first = await env.order(wallet, quantity="1", client_order_id="same-id-0001")
    again = await env.order(wallet, quantity="1", client_order_id="same-id-0001")
    assert first["order_id"] == again["order_id"]
    async with env.factory() as session:
        assert await session.scalar(select(func.count()).select_from(PaperFillRow)) == 1


async def test_a_stop_loss_closes_the_position_and_cancels_the_take_profit(env: Env) -> None:
    wallet = await env.wallet()
    await env.quote("99", "100")
    entry = await env.order(wallet, quantity="10", stop_loss="95", take_profit="120")
    assert entry["status"] == "FILLED"
    assert await env.engine() == 0  # nothing reached yet
    await env.quote("94", "95")
    assert await env.engine() == 1
    body = await env.detail(wallet)
    assert body["positions"] == [] and body["balance"] == "940.00"
    exits = {o["order_type"]: o["status"] for o in body["orders"] if o["reduce_only"]}  # type: ignore[attr-defined]
    assert exits == {"STOP": "FILLED", "LIMIT": "CANCELED"}


async def test_a_limit_order_waits_for_its_price_and_can_be_canceled(env: Env) -> None:
    wallet = await env.wallet()
    await env.quote("99", "100")
    waiting = await env.order(wallet, order_type="LIMIT", quantity="1", limit_price="90")
    other = await env.order(wallet, order_type="LIMIT", quantity="1", limit_price="80")
    assert waiting["status"] == "WORKING"
    canceled = await env.post(f"/orders/{other['order_id']}/cancel", {})
    assert canceled.json()["status"] == "CANCELED"
    await env.quote("89", "90")
    assert await env.engine() == 1
    async with env.factory() as session:
        row = await session.get(PaperOrderRow, uuid.UUID(str(waiting["order_id"])))
    assert row is not None and row.status == "FILLED" and row.fill_price == Decimal(90)


async def test_the_kill_switch_stops_new_risk_but_lets_you_close(env: Env) -> None:
    wallet = await env.wallet()
    await env.quote("99", "100")
    await env.order(wallet, quantity="2")
    resting = await env.order(wallet, order_type="LIMIT", quantity="1", limit_price="90")
    halted = await env.put(f"/wallets/{wallet}/halt", {"halted": True})
    assert halted.json()["halted"] is True
    assert (await env.order(wallet, quantity="1"))["reject_reason"] == "KILL_SWITCH"
    assert (await env.order(wallet, side="SELL", quantity="2", reduce_only=True))[
        "status"
    ] == "FILLED"
    body = await env.detail(wallet)
    status = {o["order_id"]: o["status"] for o in body["orders"]}  # type: ignore[attr-defined]
    assert status[resting["order_id"]] == "CANCELED"


async def test_limits_refuse_too_large_and_after_the_daily_loss(env: Env) -> None:
    wallet = await env.wallet()
    await env.quote("99", "100")
    assert (await env.order(wallet, quantity="51"))["reject_reason"] == "MAX_ORDER_VALUE"
    await env.order(wallet, quantity="40")
    await env.quote("94", "95")  # 40 x (94 - 100) = -240, past the 200 limit
    assert (await env.order(wallet, quantity="1"))["reject_reason"] == "DAILY_LOSS_LIMIT"


async def test_only_dollar_priced_instruments_and_only_your_own_wallet(env: Env) -> None:
    wallet = await env.wallet()
    await env.quote("150", "151", instrument=YEN)
    refused = await env.post(
        f"/wallets/{wallet}/orders",
        {
            "instrument_id": str(YEN),
            "side": "BUY",
            "quantity": "1",
            "client_order_id": "yen-000001",
        },
    )
    assert refused.status_code == 422 and "US dollars" in refused.text
    async with env.factory() as session:
        with pytest.raises(ValueError, match="unknown wallet"):
            await PaperService(session).place_order(
                uuid.uuid4(),
                uuid.UUID(wallet),
                BTC,
                OrderRequest(Side.BUY, OrderType.MARKET, Decimal(1)),
                client_order_id="someone-else",
                now=env.clock.now(),
            )
    assert (await env.client.get(f"/api/v1/demo/wallets/{uuid.uuid4()}")).status_code == 404


async def _rows(env: Env) -> dict[str, PaperOrderRow]:
    async with env.factory() as session:
        found = await session.execute(select(PaperOrderRow))
        return {o.client_order_id: o for o in found.scalars().all()}


async def test_an_order_that_only_reduces_a_position_leaves_no_exits_behind(env: Env) -> None:
    """Its "exits" would be buys on top of a long position, with every risk check skipped."""

    wallet = await env.wallet()
    await env.quote("99", "100")
    await env.order(wallet, quantity="10")
    sold = await env.order(wallet, side="SELL", quantity="4", stop_loss="110", take_profit="80")
    assert sold["status"] == "FILLED"
    assert not [o for o in (await _rows(env)).values() if o.reduce_only]
    await env.quote("111", "112")  # where that "stop loss" would have bought
    assert await env.engine() == 0
    assert (await env.detail(wallet))["positions"][0]["quantity"] == "6"  # type: ignore[index]


async def test_an_entry_that_flips_a_position_protects_only_what_it_opened(env: Env) -> None:
    wallet = await env.wallet()
    await env.quote("99", "100")
    await env.order(wallet, quantity="10")
    await env.order(wallet, side="SELL", quantity="15", stop_loss="110", take_profit="80")
    exits = [o for o in (await _rows(env)).values() if o.reduce_only]
    assert [o.quantity for o in exits] == [Decimal(5), Decimal(5)]


async def test_a_reduce_only_order_never_adds_to_a_position(env: Env) -> None:
    wallet = await env.wallet()
    await env.quote("99", "100")
    await env.order(wallet, quantity="10")
    async with env.factory() as session:  # as a database written by an earlier version holds it
        session.add(
            PaperOrderRow(
                wallet_id=uuid.UUID(wallet),
                client_order_id="wrong-side",
                instrument_id=BTC,
                side="BUY",
                order_type="LIMIT",
                quantity=Decimal(10),
                limit_price=Decimal(200),
                reduce_only=True,
                status="WORKING",
                created_at=env.clock.now(),
                updated_at=env.clock.now(),
            )
        )
        await session.commit()
    assert await env.engine() == 0
    assert (await _rows(env))["wrong-side"].status == "CANCELED"
    assert (await env.detail(wallet))["positions"][0]["quantity"] == "10"  # type: ignore[index]


async def test_two_orders_at_once_both_count_in_the_balance(env: Env) -> None:
    """The second waits for the wallet's lock; it must then work from the balance the first left."""

    wallet = uuid.UUID(await env.wallet())
    await env.quote("99", "100")
    await env.order(str(wallet), quantity="10")
    await env.quote("110", "111")

    def close(session: AsyncSession, key: str):  # type: ignore[no-untyped-def]
        return PaperService(session).place_order(
            env.owner,
            wallet,
            BTC,
            OrderRequest(Side.SELL, OrderType.MARKET, Decimal(5), reduce_only=True),
            client_order_id=key,
            now=env.clock.now(),
        )

    async with env.factory() as first, env.factory() as second:
        # the route reads the wallet before it asks for the lock
        held = await PaperService(second).wallet(env.owner, wallet)
        await close(first, "close-one")
        waiting = asyncio.create_task(close(second, "close-two"))
        await asyncio.sleep(0.2)
        assert not waiting.done()
        await first.commit()
        await waiting
        await second.commit()
        assert held.balance == Decimal(1100)
    body = await env.detail(str(wallet))
    assert body["positions"] == [] and body["balance"] == "1100.00"


async def test_one_broken_wallet_does_not_stop_the_stop_losses_of_another(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken, healthy = await env.wallet(), await env.wallet()
    await env.quote("99", "100")
    for wallet in (broken, healthy):
        await env.order(wallet, quantity="10", stop_loss="95")
    await env.quote("94", "95")
    real = PaperService.evaluate

    async def evaluate(self: PaperService, wallet_id: uuid.UUID, now):  # type: ignore[no-untyped-def]
        if wallet_id == uuid.UUID(broken):
            raise RuntimeError("bad row")
        return await real(self, wallet_id, now)

    async def broken_first(self: PaperService) -> list[uuid.UUID]:
        return [uuid.UUID(broken), uuid.UUID(healthy)]

    monkeypatch.setattr(PaperService, "evaluate", evaluate)
    monkeypatch.setattr(PaperService, "wallets_with_working_orders", broken_first)
    assert await env.engine() == 1
    assert (await env.detail(healthy))["positions"] == []


async def test_following_more_prices_than_one_request_allows(env: Env) -> None:
    bus = MarketDataBus(_Accept())
    engine = DemoEngine(env.factory, bus, lambda snapshots: _Accept(), now=env.clock.now)
    wanted = {uuid.uuid4() for _ in range(MAX_SUBSCRIPTIONS_PER_REQUEST + 5)}
    async with env.factory() as session:
        await engine._follow(session, wanted)  # noqa: SLF001
        assert all(bus.refcount(i, Channel.QUOTE) == 1 for i in wanted)
        await engine._follow(session, set())  # noqa: SLF001
    assert not any(bus.refcount(i, Channel.QUOTE) for i in wanted)


async def test_the_day_opens_for_a_held_position_without_anyone_looking(env: Env) -> None:
    """Otherwise a loss made before the first look of the day would not count against the limit."""

    wallet = uuid.UUID(await env.wallet())
    await env.quote("99", "100")
    await env.order(str(wallet), quantity="10")
    today = env.clock.now().date()
    async with env.factory() as session:
        row = await session.get(PaperWalletRow, wallet)
        assert row is not None
        row.day, row.day_start_equity = today - timedelta(days=1), Decimal(5000)
        await session.commit()
    await env.engine()
    async with env.factory() as session:
        row = await session.get(PaperWalletRow, wallet)
        assert row is not None and (row.day, row.day_start_equity) == (today, Decimal(990))


async def test_forex_cannot_be_traded_or_priced_here_because_its_source_is_for_charts(
    env: Env,
) -> None:
    """Even with a current price in the table: the source's terms decide, not the data."""

    async with env.factory() as session, session.begin():
        await ensure_fx_pairs(session, now=env.clock.now())
    euro = pair_id("EUR/USD")
    await env.quote("1.1", "1.2", instrument=euro)
    wallet = await env.wallet()
    for extra in ({"quantity": "1"}, {"margin": "10"}):
        sent = {
            "instrument_id": str(euro),
            "side": "BUY",
            "client_order_id": uuid.uuid4().hex,
            **extra,
        }
        refused = await env.post(f"/wallets/{wallet}/orders", sent)
        assert refused.status_code == 409, refused.text
        assert "chart only" in refused.text
    asked = await env.client.get(f"/api/v1/demo/quotes/{euro}")
    assert asked.status_code == 200, asked.text
    assert asked.json()["bid"] is None and asked.json()["ask"] is None
    assert (await env.detail(wallet))["positions"] == []
