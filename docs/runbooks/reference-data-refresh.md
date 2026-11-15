# Runbook: reference-data refresh, ECB and U.S. Treasury (M4.149)

Reference observations are not bars and not quotes: ECB euro foreign-exchange reference rates and Treasury
daily par yield curve rates are stored as observations (`reference_series` / `observations` tables) with a
`REFERENCE_ANALYSIS`-only policy. They are never charted as tradable prices.

```
cd apps/api
uv run trading-platform reference-data --json refresh --all
uv run trading-platform reference-data --json refresh --source ecb --days 30
uv run trading-platform reference-data --json refresh --source us_treasury --year 2026
```

The command contacts the real sources (no key), stores new and changed observations, and is idempotent: a
rerun reports nothing new. Verified live (2026-10-10, `docs/evidence/M04-gate.md`): 13 Treasury tenors x 195
trading days = 2535 observations persisted, a rerun added none.

* `--days` is the ECB lookback (a default applies); `--year` is the Treasury year (default: now).
* A source that answers an HTML page, a changed header or an empty body is a failure of that source only; the
  other source still runs.
* Observations keep the publisher's date as a date; no time is invented.

If a series stops updating: `GET /api/v1/market-data/sources` shows the provider's state; rerun the refresh;
if the source changed shape, the parser's failure names the field (`docs/runbooks/instrument-master-refresh.md`
has the same pattern for identities).
