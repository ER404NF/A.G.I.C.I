"""Differential tests: the Rust Coinbase candles core against the Python adapter (ADR-0092).

The real ``CoinbaseExchangeProvider`` runs behind an ``httpx`` mock; the Rust core gets the same
response bodies. Whenever Rust answers, its bars and its rejected count must equal the adapter's
exactly (the numbers as decimals, never floats); when it steps aside (returns None) the adapter
decides and there is nothing to compare.
Skipped without the compiled extension.
"""

from __future__ import annotations

import random
import re
import uuid
from decimal import Decimal

import httpx
import pytest

from trading_platform.marketdata.chunking import plan_chunks
from trading_platform.marketdata.enums import BarSettlementState
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.providers.coinbase_exchange import (
    MAX_CANDLES,
    CoinbaseExchangeProvider,
    _iso,
)
from trading_platform.marketdata.providers.contracts import BarFetchRequest
from trading_platform.marketdata.providers.errors import ProviderError

agici_native = pytest.importorskip("agici_native")

T0 = 1_767_225_600
TIMEFRAMES = [60, 300, 900, 3600, 21600, 86400]
SETTLE = 90


def number(rng: random.Random, low: float = 0, high: float = 1000) -> str:
    kind = rng.random()
    if kind < 0.45:
        return str(rng.randint(int(low), int(high)))
    if kind < 0.85:
        digits = rng.randint(1, 12)
        return f"{rng.randint(int(low), int(high))}.{rng.randint(0, 10**digits - 1):0{digits}d}"
    if kind < 0.93:
        return f"{rng.randint(1, 99)}e{rng.randint(-3, 3)}"
    if kind < 0.97:
        return f"{rng.randint(1, 99)}.{rng.randint(0, 99):02d}E+{rng.randint(0, 2)}"
    return str(-rng.randint(0, 5))  # negative: a bad volume or price


def row(rng: random.Random, time_text: str) -> str:
    base = rng.randint(10, 500)
    low, high = base, base + rng.randint(0, 30)
    cells = [time_text]
    if rng.random() < 0.15:  # random numbers: OHLC often broken
        cells += [number(rng) for _ in range(5)]
    else:
        pick = lambda: str(rng.randint(low, high))  # noqa: E731
        cells += [str(low), str(high), pick(), pick(), number(rng, 0, 50)]
    if rng.random() < 0.05:
        cells.append("7")  # a seventh cell is ignored
    return "[" + ", ".join(cells) + "]"


def body_for(rng: random.Random, chunk_start_s: int, chunk_end_s: int, tf: int) -> str:
    rows = []
    for _ in range(rng.randint(0, 12)):
        kind = rng.random()
        if kind < 0.7:
            time_text = str(rng.randrange(chunk_start_s, chunk_end_s, tf))
        elif kind < 0.8:
            time_text = str(rng.choice([chunk_start_s - tf, chunk_end_s, chunk_end_s + tf]))
        elif kind < 0.85:
            time_text = f"{rng.randrange(chunk_start_s, chunk_end_s, tf)}.0"
        elif kind < 0.88:
            time_text = "1.7e9"
        elif kind < 0.9:
            time_text = str(-rng.randint(1, 100))
        elif kind < 0.95 and rows:
            time_text = re.match(r"\[(\S+?),", rng.choice(rows)).group(1)  # a repeat
        else:
            time_text = str(rng.randrange(chunk_start_s, chunk_end_s, tf))
        rows.append(row(rng, time_text))
    sep = rng.choice([",", ", ", ",\n"])
    return rng.choice(["[", "[ "]) + sep.join(rows) + rng.choice(["]", " ]", "]\n"])


def adapter_result(tf: int, start_ns: int, end_ns: int, now_ns: int, bodies: dict[str, str]):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=bodies[request.url.params["start"]].encode())

    client = httpx.AsyncClient(
        base_url="https://api.exchange.coinbase.com", transport=httpx.MockTransport(handler)
    )
    provider = CoinbaseExchangeProvider(
        client=client, clock_ns=lambda: now_ns, settle_after_seconds=SETTLE
    )
    request = BarFetchRequest(
        instrument_id=uuid.uuid4(),
        provider_symbol="BTC-USD",
        timeframe_seconds=tf,
        start_ns=start_ns,
        end_ns=end_ns,
    )
    return provider.fetch_bars(request)


async def compare(rng: random.Random) -> bool:
    """One generated request; returns whether Rust answered."""

    tf = rng.choice(TIMEFRAMES)
    start_s = T0 + rng.randrange(0, 40) * tf + rng.choice([0, 0, 17])
    candles = rng.choice([1, 5, 40, 299, 300, 301, 650])
    start_ns = start_s * NS_PER_SECOND
    end_ns = (start_s + candles * tf + rng.choice([0, 0, 5])) * NS_PER_SECOND
    now_ns = (start_s + rng.randint(0, 3 * candles) * tf) * NS_PER_SECOND
    chunks = plan_chunks(start_ns, end_ns, tf, MAX_CANDLES)

    native_plan = agici_native.coinbase_plan(tf, start_ns, end_ns)
    expected_plan = [
        (c.start_ns, c.end_ns, _iso(c.start_ns), _iso(c.end_ns - NS_PER_SECOND)) for c in chunks
    ]
    assert native_plan == expected_plan, (tf, start_ns, end_ns)

    bodies = {
        _iso(c.start_ns): body_for(rng, c.start_ns // NS_PER_SECOND, c.end_ns // NS_PER_SECOND, tf)
        for c in chunks
    }
    ordered = [bodies[_iso(c.start_ns)] for c in chunks]
    native = agici_native.coinbase_map_bars(tf, start_ns, end_ns, now_ns, SETTLE, ordered)
    try:
        result = await adapter_result(tf, start_ns, end_ns, now_ns, bodies)
    except ProviderError:
        assert native is None, "Rust answered where the adapter raises"
        return False
    if native is None:
        return False
    bars, rejected = native
    expected_rejected = 0
    for warning in result.warnings:
        expected_rejected = int(re.match(r"(\d+) candle", warning).group(1))
    assert rejected == expected_rejected, (ordered, rejected, expected_rejected)
    assert len(bars) == len(result.bars), ordered
    for mine, theirs in zip(bars, result.bars, strict=True):
        start, end, o, h, low, c, v, provisional = mine
        assert (start, end) == (theirs.bar_start_ns, theirs.bar_end_ns)
        assert (Decimal(o), Decimal(h), Decimal(low), Decimal(c), Decimal(v)) == (
            theirs.open,
            theirs.high,
            theirs.low,
            theirs.close,
            theirs.volume,
        )
        assert provisional == (theirs.settlement_state is BarSettlementState.PROVISIONAL)
    return True


async def test_rust_and_the_adapter_agree_on_generated_candles() -> None:
    rng = random.Random(20261120)
    answered = 0
    total = 1500
    for _ in range(total):
        answered += await compare(rng)
    assert answered > 0.5 * total, f"Rust should answer most of these ({answered}/{total})"


async def test_exact_digits_survive() -> None:
    body = f"[[{T0}, 0.10000001, 0.30000001, 0.20000001, 0.25000001, 12.500000010000001]]"
    start, end = T0 * NS_PER_SECOND, (T0 + 600) * NS_PER_SECOND
    bars, rejected = agici_native.coinbase_map_bars(60, start, end, 0, SETTLE, [body])
    assert rejected == 0
    assert (bars[0][2], bars[0][6]) == ("0.20000001", "12.500000010000001")


RETRY_AFTER_FORMS = [
    None, "", "3", "3.5", " 4 ", "abc", "-1", "+5", ".5", "5.", "1e2", "1E-1", "inf", "-inf", "nan",
    "Infinity", "1_0", "1__0", "_1", "1_", "1_0.5_5", "0x10", "3 s", "1,5",
]  # fmt: skip


def test_status_classification_matches_the_adapter_for_every_status_and_header() -> None:
    mismatches = []
    for status in range(100, 600):
        for header in RETRY_AFTER_FORMS:
            headers = {} if header is None else {"retry-after": header}
            response = httpx.Response(status, headers=headers)
            try:
                CoinbaseExchangeProvider._raise_for_status(response)
                expected = None
            except ProviderError as error:
                expected = (error.category.value, error.http_status, error.retry_after_seconds)
            native = agici_native.coinbase_classify(status, header)
            mine = None
            if native is not None:
                mine = (native[0], status, native[2])
            same = mine == expected or (
                mine is not None
                and expected is not None
                and mine[:2] == expected[:2]
                and all(x != x for x in (mine[2], expected[2]))  # NaN equals NaN here
            )
            if not same:
                mismatches.append((status, header, mine, expected))
    assert not mismatches, mismatches[:8]
