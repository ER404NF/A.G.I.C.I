# data/

Local data lake for the zero-budget prototype (per `spec/milestones/M00.md`
M0.31/M0.32). Raw and normalized layers stay separate even on one machine:
normalized datasets may be regenerated from raw data + mapper version;
raw payloads are immutable except for retention/cleanup policy.

- `raw/<provider>/...` — immutable raw provider payloads, one subdirectory
  per provider (`alpaca/{bars,quotes}`, `sec/{submissions,companyfacts,filings}`,
  `fred/`, `bls/`, `bea/`, `eia/`, `treasury/`, `ecb/`, `coinbase/`, `gdelt/`,
  `kap/`, `bist/`, `yfinance_research/`). Gitignored.
- `normalized/{instruments,bars,quotes,fundamentals,filings,macro,news,events,corporate_actions}/`
  — canonical-schema data regenerated from `raw/` + mapper version. Gitignored.
- `parquet/` — columnar historical datasets (bars, fundamentals) per M0.32's
  recommended storage format. Gitignored.
- `imports/{inbox,accepted,rejected}/` — manual-import staging area (M0.28).
  Gitignored.
- `manifests/` — dataset manifests (M0.32: manifests are JSON/YAML). Gitignored.

Storage format (M0.32): raw API responses as JSON/compressed JSON;
historical bars and normalized tabular fundamentals as Parquet; large
filing documents through a filesystem/object-store abstraction. Years of
minute bars are not stored as individual database rows when Parquet
suffices for research/backtesting.

Only this README and `.gitkeep` files are tracked; payloads never enter
source control.
