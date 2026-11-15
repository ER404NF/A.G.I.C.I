# Runbook: yfinance as a personal, unofficial source (M4.149, M0.27)

yfinance reads Yahoo Finance pages that Yahoo does not offer as a supported API. The project treats it as a
personal research fallback, never as a source of record.

## What it is in this project

* An OPTIONAL dependency: `uv sync --locked --extra analytics-foundation --extra research-fallback` (locked:
  yfinance 1.7.0). Without the extra the code is not importable and nothing can reach it.
* Off unless `enabled: true` for `yfinance_research` in `config/data_sources.yaml`; the provider cannot be built
  while it is disabled (`providers/yfinance_research/live.py`).
* Its quality class is `UNOFFICIAL_PERSONAL` (market-data policy) and its bars are labeled
  `TIER_D_UNOFFICIAL_RESEARCH` (and `PROVIDER_ADJUSTED_UNKNOWN` when auto-adjusted). It is refused in the
  PUBLIC deployment mode. The chart's wording (`chart-status.ts`) says "research data - delayed/unofficial" for it; the page does not show that badge yet (M05-gate 05-B5).
* A changed Yahoo frame (a column renamed or missing) is a named failure, not a guess; a row without a price is
  dropped and counted.

Checked live once on 2026-11-03: THYAO.IS, 14 daily bars, health UP (`docs/evidence/M00.md`).

## When it breaks

1. Reinstall the extra and rerun `tests/unit/providers/yfinance_research`.
2. If the frame changed, the failure names the column; adapt the mapper and its fixture from a real response,
   never from memory.
3. If Yahoo blocks the client, switch it off (`enabled: false`); the manual CSV route
   (`bist-manual-data-import.md`) is the supported one for Borsa Istanbul.

Never present its data as exchange data, never feed it to an execution path.
