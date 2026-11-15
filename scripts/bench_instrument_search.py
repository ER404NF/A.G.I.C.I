"""M3.11.10 search performance benchmark on a SYNTHETIC corpus in a throwaway schema.

    cd apps/api && uv run python ../../scripts/bench_instrument_search.py [--instruments 100000]

Creates a scratch schema (dropped afterwards) in the configured database, loads N synthetic
instruments (invented names, ~3 aliases each), builds the search projection with the real
``rebuild_search_index``, then times ``InstrumentSearchService.search`` over a mix of exact,
prefix, misspelled and Turkish queries, and prints ``EXPLAIN (ANALYZE, BUFFERS)`` for the two
heaviest statements. Spec targets (project targets, not guarantees): DB p50 <= 50 ms,
p95 <= 150 ms. No provider or network is involved.
"""

from __future__ import annotations

import argparse
import asyncio
import random
import statistics
import sys
import time
import uuid
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from trading_platform.core.config import Settings
from trading_platform.db.base import Base
from trading_platform.instruments.search import (
    InstrumentSearchService,
    SearchFilters,
    rebuild_search_index,
)

WORDS = [
    "Acme", "Globex", "Initech", "Hooli", "Umbrella", "Stark", "Wayne", "Soylent", "Wonka",
    "Cyberdyne", "Tyrell", "Aperture", "Massive", "Dynamic", "Vandelay", "Pied", "Piper",
    "Oceanic", "Prestige", "Gringotts", "Duff", "Bluth", "Dunder", "Mifflin", "Sterling",
    "Şişecam", "Türkiye", "Ereğli", "Koç", "Tüpraş", "Örnek", "Çelik", "Güneş", "İstanbul",
    "Anadolu", "Ege", "Marmara", "Karadeniz", "Yıldız", "Boğaziçi", "Akdeniz", "Bereket",
]
SUFFIX = ["Holdings", "Group", "Industries", "Systems", "Energy", "Bank", "Trust", "Partners",
          "Technologies", "Capital", "Motors", "Foods", "A.Ş.", "Inc.", "Corp", "Ltd"]
TYPES = ["EQUITY_COMMON"] * 8 + ["ETF", "WARRANT"]


def symbol_for(index: int) -> str:
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    out, n = [], index
    for _ in range(5):
        out.append(letters[n % 26])
        n //= 26
    return "".join(out)


def percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * pct))]


async def main(count: int, seed: int) -> int:
    rng = random.Random(seed)
    settings = Settings()
    schema = f"bench_{uuid.uuid4().hex[:10]}"
    admin = create_async_engine(settings.database.dsn)
    async with admin.begin() as connection:
        await connection.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_async_engine(
        settings.database.dsn, connect_args={"options": f"-c search_path={schema},public"}
    )
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(lambda c: Base.metadata.create_all(c, checkfirst=False))

        started = time.perf_counter()
        instruments, aliases, names, symbols = [], [], [], []
        now = datetime.now(UTC)
        async with engine.begin() as connection:
            venue_id = uuid.uuid4()
            await connection.execute(
                text(
                    "INSERT INTO venues (venue_id, mic, name, country_code, lifecycle_status, "
                    "source_id, source_observed_at) VALUES (:v, 'XNAS', 'Bench', 'US', 'ACTIVE', 'bench', :n)"
                ),
                {"v": venue_id, "n": now},
            )
            for i in range(count):
                iid = uuid.uuid4()
                symbol = symbol_for(i)
                name = f"{rng.choice(WORDS)} {rng.choice(WORDS)} {rng.choice(SUFFIX)}"
                names.append(name)
                symbols.append(symbol)
                instruments.append(
                    {
                        "i": iid,
                        "t": rng.choice(TYPES),
                        "s": symbol,
                        "n": name,
                        "v": venue_id,
                        "l": "ACTIVE" if rng.random() > 0.05 else "DELISTED",
                    }
                )
                for kind, value in (
                    ("LISTING_SYMBOL", symbol),
                    ("NASDAQ_SYMBOL", symbol[:-1] + "/" + symbol[-1]),
                    ("PROVIDER_SYMBOL", symbol + ".X"),
                ):
                    aliases.append(
                        {
                            "a": uuid.uuid4(),
                            "i": iid,
                            "k": kind,
                            "v": value,
                            "nv": value.upper(),
                            "ve": venue_id,
                        }
                    )
            await connection.execute(
                text(
                    "INSERT INTO instruments (instrument_id, instrument_type, display_symbol, "
                    "display_name, primary_venue_id, lifecycle_status, classification_source, "
                    "classification_confidence, test_instrument) VALUES (:i, :t, :s, :n, :v, :l, "
                    "'bench', 0.9, false)"
                ),
                instruments,
            )
            await connection.execute(
                text(
                    "INSERT INTO instrument_aliases (alias_id, instrument_id, alias_type, "
                    "alias_value, normalized_alias, venue_id, source_id, is_primary) "
                    "VALUES (:a, :i, :k, :v, :nv, :ve, 'bench', false)"
                ),
                aliases,
            )
        print(f"loaded {count} instruments, {len(aliases)} aliases in "
              f"{time.perf_counter() - started:.1f}s")

        started = time.perf_counter()
        async with factory() as session:
            documents = await rebuild_search_index(session, now=now)
            await session.commit()
        print(f"rebuild_search_index: {documents} documents in {time.perf_counter() - started:.1f}s")
        async with engine.begin() as connection:
            await connection.execute(text("ANALYZE"))

        queries: list[tuple[str, str]] = []
        for _ in range(60):
            queries.append(("exact symbol", rng.choice(symbols)))
        for _ in range(60):
            queries.append(("symbol prefix", rng.choice(symbols)[:3]))
        for _ in range(60):
            n = rng.choice(names).split()
            queries.append(("name prefix", " ".join(n[:2])[: rng.randint(4, 9)]))
        for _ in range(60):
            n = rng.choice(names).split()[0]
            queries.append(("misspelled name", n[:-1] + ("x" if n[-1] != "x" else "z")))
        for _ in range(30):
            queries.append(("turkish ascii", rng.choice(["sisecam", "eregli", "tupras", "yildiz", "gunes"])))
        for _ in range(30):
            queries.append(("no match", "zzqxj" + str(rng.randint(0, 999))))

        timings: dict[str, list[float]] = {}
        async with factory() as session:
            service = InstrumentSearchService(session)
            for _, warm in queries[:10]:
                await service.search(warm, SearchFilters())
            for kind, query in queries:
                t0 = time.perf_counter()
                await service.search(query, SearchFilters())
                timings.setdefault(kind, []).append((time.perf_counter() - t0) * 1000)
                await session.rollback()

        print("\nquery kind        n    p50 ms   p95 ms   max ms")
        everything: list[float] = []
        for kind, values in timings.items():
            everything += values
            print(f"{kind:<16}{len(values):>4}  {statistics.median(values):>7.1f}  "
                  f"{percentile(values, 0.95):>7.1f}  {max(values):>7.1f}")
        p50, p95 = statistics.median(everything), percentile(everything, 0.95)
        print(f"{'ALL':<16}{len(everything):>4}  {p50:>7.1f}  {p95:>7.1f}  {max(everything):>7.1f}")
        print(f"targets: p50 <= 50 ms, p95 <= 150 ms -> "
              f"{'PASS' if p50 <= 50 and p95 <= 150 else 'FAIL'}")

        async with engine.begin() as connection:
            await connection.execute(text("SET pg_trgm.word_similarity_threshold = 0.45"))
            for label, sql in (
                ("fuzzy name (word_similarity)",
                 "SELECT d.instrument_id FROM instrument_search_documents d "
                 "WHERE 'globx' <% d.normalized_name AND d.lifecycle_status = 'ACTIVE' "
                 "ORDER BY word_similarity('globx', d.normalized_name) DESC LIMIT 200"),
                ("exact symbol",
                 "SELECT d.instrument_id FROM instrument_search_documents d "
                 "WHERE d.normalized_symbol = 'abcde' AND d.lifecycle_status = 'ACTIVE' LIMIT 200"),
                ("name prefix",
                 "SELECT d.instrument_id FROM instrument_search_documents d "
                 "WHERE d.normalized_name LIKE 'acme g%' AND d.lifecycle_status = 'ACTIVE' "
                 "ORDER BY d.normalized_name LIMIT 200"),
            ):
                rows = (await connection.execute(text("EXPLAIN (ANALYZE, BUFFERS) " + sql))).all()
                print(f"\n-- EXPLAIN (ANALYZE, BUFFERS): {label}")
                for row in rows:
                    print(row[0])
        return 0 if p50 <= 50 and p95 <= 150 else 1
    finally:
        await engine.dispose()
        async with admin.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--instruments", type=int, default=100_000)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    raise SystemExit(asyncio.run(main(args.instruments, args.seed)))
