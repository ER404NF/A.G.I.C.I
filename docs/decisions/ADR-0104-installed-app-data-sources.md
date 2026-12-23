# ADR-0104 --- Data sources of the installed app: Tiingo in memory only, unclear ones off

Status: Accepted

Date: 2026-12-23

## Context

Version 0.1.0 is given to people we do not know. The terms of each default source were read (`docs/release/data-source-terms.md`). Coinbase's and Alpaca's do not clearly allow an app made for others. Tiingo allows each user's own token, but its free plan forbids storing the data or anything derived from it. The owner decided to ship without crypto prices.

## Decision

- **Coinbase, Alpaca and FRED are off** in the installed app: not offered, not named as available, never contacted. The code stays. One setting, `MARKET_DATA_COINBASE_ENABLED`, turns Coinbase on for development.
- **No instrument list is downloaded** by the installed app (ADR-0103). Nasdaq's site terms cover personal, non-commercial copies only, and without Nasdaq's list the SEC list adds nothing, so the SEC is off there too. The built-in currency pairs are the whole list.
- **Tiingo is memory-only.** `marketdata/session_memory.py` holds quotes, live candles and recent candles, bounded, and is cleared when the live session ends. Every writer of market data refuses the provider (`assert_storable`). Price answers carry `Cache-Control: no-store`.
- **Tiingo is chart-only.** Demo orders, the demo engine and the assistant are refused these prices on the server.
- **Recent candles** come from Tiingo's documented forex price endpoint when a chart opens (`marketdata/fx_history.py`). What is in memory is reused; missed minutes are asked for again; requests stop below the free plan's limits and after a 429. Live minutes continue the newest candle of each size except 1D, because where Tiingo's day begins is not documented. 4h candles are made from 1h candles.
- Bars stored by an earlier build are removed once, only from the installed app's own database.

## Consequences and trade-offs

- There are no crypto or stock prices, so no practice order can be filled in 0.1.0.
- Currency charts need the user's own token and the internet each time the app starts.
- A currency chart cannot be replayed point-in-time later: nothing was kept.
- Built from documentation; not yet tried with a real token. Whether a candle's `date` is its start, and how many rows one answer may hold, are not documented; the adapter states how it handles each.

## Verification

- `apps/api/tests/unit/marketdata/test_fx_history.py`, `test_session_memory.py`
- `apps/api/tests/unit/data_sources/test_coinbase_off.py`
- `apps/api/tests/integration/test_fx_live_postgres.py`, `test_market_data_routes.py`

## Revisit trigger

A written permission from a price source, a paid Tiingo plan that allows storage, or a first run with a real token.
