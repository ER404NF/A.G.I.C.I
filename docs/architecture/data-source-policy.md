# Data source policy (DO / DON'T)

Source: `spec/milestones/M00.md` M0.42 (no task packet — documentation of
an already-followed policy, not new code). Each rule below notes where
it's actually enforced in the codebase as it stands.

## DO

- **Prefer regulator/exchange/central-bank sources.** SEC, FRED, ECB,
  Treasury, and Federal Reserve RSS are all `TIER_A_PRIMARY_OFFICIAL` in
  [config/data_sources.yaml](../../config/data_sources.yaml) and are the
  default provider for their asset class.
- **Cache responsibly.** `providers/alpaca/rest.py` caches historical
  ranges once they're past the free-tier restricted window (M0.38).
- **Respect provider rate limits.** Every provider with a documented
  limit has a `TokenBucketRateLimiter` (`data_sources/rate_limit.py`)
  configured below its published maximum (Alpaca 180/200, SEC 8/10, BLS
  40/10s, Twelve Data 8/min).
- **Use official bulk downloads for initialization when available.**
  `providers/sec/archives.py` publishes the bulk companyfacts/submissions
  ZIP URLs for this. The offline import of the two archives exists
  (`fundamentals/ingestion/archive.py`, the `fundamentals` bulk import command); the online
  download is not built (CLOSEOUT 08-02).
- **Retain raw source payloads.** `data/raw/<provider>/` (M0.31).
- **Log the exact provider/feed.** Every canonical contract carries a
  `source` field (e.g. `"alpaca_iex"`, never a bare `"alpaca"`) so IEX vs
  SIP, or ECB vs Frankfurter, is never ambiguous downstream.
- **Expose coverage limitations to the strategy engine.** `Provenance.coverage`
  (`data_sources/provenance.py`) carries labels like `"IEX_ONLY"`.
- **Use manual import as a supported fallback.** `providers/manual_import/`
  (M0.28) — a first-class provider, not an ad-hoc script.
- **Fail loudly when free coverage is unavailable.** `registry.select_provider`
  raises `NoUsableProviderError` rather than silently falling back.

## DON'T

- **Don't scrape TradingView for market data.** Never implemented.
- **Don't treat IEX-only US data as consolidated SIP data.** Alpaca's
  mapper (`providers/alpaca/mapper.py`) rejects any feed other than
  `"iex"` outright.
- **Don't scrape KAP at high intensity.** `providers/kap/` has no HTTP
  client at all — reference URLs only (M0.24).
- **Don't assume Borsa İstanbul DataStore is free.** Classified
  `HISTORICAL_DATASTORE_DATA` in the registry, `enabled: false`.
- **Don't rely on yfinance as a production contractual feed.** Always
  `TIER_D_UNOFFICIAL_RESEARCH`, `production_allowed_for_this_project: false`.
- **Don't use today's revised macro history in a point-in-time backtest
  without flagging it.** FRED's `FredQueryMode` makes this a required,
  explicit choice, not a default (M0.10.5).
- **Don't remove extreme market observations merely because they look
  like outliers.** No adapter or validator filters by magnitude; M0.36's
  bar-quality checks flag, never delete.
- **Don't let the AI choose undocumented endpoints automatically.** Every
  adapter's endpoints were reverified against live documentation before
  being coded (see per-provider `__init__.py` module docstrings and
  `docs/evidence/M00.md`); nothing here was invented from a training-data
  guess.
- **Don't store API keys in the repository.** No adapter takes a
  hardcoded credential; every one takes API keys/secrets as constructor
  arguments the caller is responsible for sourcing from environment
  variables (`env_vars` in the registry).
