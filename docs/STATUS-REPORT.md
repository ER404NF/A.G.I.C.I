# Status report by milestone (2026-12-23)

Branch `codex/post-rust-followup`, with a large amount of uncommitted work (the first public release, 0.1.0).

**How to read this.** The milestone table and its row counts come from the gate files in `docs/evidence/` and were last
gone through on 2026-12-12 (M07 and M08: 2026-12-13); the rows were not checked again one by one. "The public release"
and "Checks run" below are from 2026-12-23. "Closed" means the gate file or an owner decision says so.

## The public release (0.1.0, Windows, PAPER only)

- **Prices:** only currency pairs, from Tiingo with the user's own free token, for charts only and held in memory only.
  Not yet tried with a real token. Coinbase, Alpaca, FRED, the SEC and Nasdaq's list are off in the installed app
  (`docs/release/data-source-terms.md`, ADR-0104).
- **Wallets:** built and tested, but no practice order can be filled in this version, because no price source may be
  used for it.
- **AI traders:** a name, a model and a wallet. They run no model and place no order.
- **News:** the Federal Reserve and the European Central Bank, on by default.
- **LIVE trading:** cannot be enabled.

## Summary

| Milestone | Subject | State | Gate count (pass incl. caveats / open) |
|---|---|---|---|
| M00 | Free data sources and registry | **Done (GO)** | 18 items, GO |
| M01 | Engineering foundation | Built; waiting for your GO | no open rows |
| M02 | Login and app shell | Built; manual checks and your GO | 1 open |
| M03 | Instruments, search, watchlists | Built except two sources | 128 / 2 |
| M04 | Market data and storage | Built; US equities unproven | 42 / 0, 1 partial |
| M05 | Chart engine | Built; one manual check | DoD 72 / 0, tests 194 / 0, 1 owner each |
| M06 | Indicators | **Not closed** | 263 / 38 |
| M07 | Drawing tools and Fibonacci | **Closed** 2026-12-13 | 269 / 0, 3 excluded |
| M08 | Fundamentals and filings | **Not closed**, nearly done offline | 257 / 5, 1 owner |
| M09 | News and events | **Not closed**, mostly done | 158 / 15, 1 excluded |
| M10 | AI assistant | Prototype only | no acceptance yet |
| M11 | AI research agent | Not started | |
| M12 | Strategy language / compiler | Not started | |
| M13 | Backtesting and validation | Not started | |
| M14 | Portfolio risk and sizing | Not started | |
| M15 | Paper trading and broker layer | Not started; a demo-wallet prototype exists outside it (ADR-0101) | |
| M16 | Governance, security, live gate | Not started (LIVE stays locked) | |
| M17 | End-to-end integration | Not started | |

## Milestone by milestone

**M00 - data sources. Done.** Source registry and clients are built. Several need your free API keys before any live
call (FRED, BEA, EIA, Twelve Data, KAP/MKK), and SEC/BLS need a contact email you choose.

**M01 - foundation. Built.** Config, database, login base, jobs, health, CI. Left: your GO decision, and a real Docker
run (Docker is not installed on this machine). GitHub Actions has now run on `main` (per the handoff).

**M02 - login and shell. Built.** Left: screen-reader and colour judgement by a person, Linux visual baselines, your GO.

**M03 - instruments. Built.** Left: the Nasdaq funds file (not published by Nasdaq) and Alpaca asset mapping as recorded
in the gate. Your local database has no instruments imported yet, so search is empty until a refresh is run.

**M04 - market data. Built.** Coinbase history and live feed were proven against the real service; Coinbase is now off
unless `MARKET_DATA_COINBASE_ENABLED=true` is set in a checkout. Left: US equities
through Alpaca, built from documentation and never run because it needs your keys.

**M05 - chart. Built.** Left: a manual screen-reader pass. Firefox cannot start on this machine (needs the Visual C++
redistributable).

**M06 - indicators. Not closed.** The engine, API and chart controls work; Codex added doctor, runbooks and decisions.
Left (38 rows): mostly performance/reliability (9), rendering/UI (7), security (4), checkpoint storage, and reference
vectors. The owner waived TradingView comparisons, so no TradingView match may be claimed.

**M07 - drawings. Closed.** The three TradingView comparisons are excluded by the owner's decision, so no compatibility
with TradingView is claimed.

**M08 - fundamentals. Not closed.** The SEC and KAP sides are built and tested offline with synthetic data; neither has
contacted the real service. Left (5 rows): currency, scale and financial facts from KAP, which need a real response, and
the closing row. The 99.5% ingestion figure needs real SEC filings.

**M09 - news. Not closed.** Collector, corrections, entity links, replay, live delivery and doctor work. Left
(15 rows): KAP adapter, failed-item recovery and reprocessing, parse limits, some health fields, latency and soak checks.

**M10 - AI assistant. Prototype.** Tools, grounded citations, conversations and the panel exist and were tested against a
scripted model only. No model key, so no live call has been made. Still missing: structured answers, summarising,
retrieval, telemetry, evaluation corpus.

**M11-M17. Not started.** No broker code and no backtester. Demo wallets exist as a separate prototype (ADR-0101).
LIVE cannot be enabled.

## Work outside the milestones

**Rust migration (ADR-0090 to 0097).** Merged into `main`. Coinbase backfills run in the Rust worker; everything else
is Python. Nothing but `scripts/dev.ps1` / `dev.sh` starts the Rust worker.

## Checks run on 2026-12-23

| Check | Result |
|---|---|
| Backend, full suite, in independent parts | 7,200 passed, 11 skipped (9 use the network, 1 needs an optional package, 1 opt-in speed test), 0 failed. One part was repeated after a test-only fix |
| Ruff, format, mypy (505 source files) | pass |
| Migrations on throwaway databases | empty to newest, and the previous version with rows in 51 tables to newest: no rows lost |
| News collector, 4,000 simulated one-minute rounds | memory stayed level, no error (made-up feed) |
| News collector against the real public feeds | 6 of 6 requests answered |
| Rust format, clippy, tests | pass: 65 passed, 1 opt-in live test ignored |
| Tiingo with a real token | **not run** |

Not run by this check: the web tests, the browser tests, the packaged app, Docker, a dependency audit of the Rust worker
(no audit tool installed; the worker is not shipped).

## Only you can do these

GO decisions for M01 and M02; API keys and a contact email; screen-reader pass; a first try with a
real Tiingo token; decide when to publish. The old database password in the git history of `transfer/` is no longer used. Full list:
`docs/evidence/OWNER-ACTIONS.md` (some of its entries, such as "commit the work", are now out of date).
