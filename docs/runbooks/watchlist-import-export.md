# Runbook --- watchlist import and export

Watchlists are your local data (ADR-0016). The UI is at **Watchlists -> Manage** (`/app/watchlists`);
the API is `GET /api/v1/watchlists/export` and `POST /api/v1/watchlists/import`.

## Export

- **JSON** (`schema_version: 1`): each item carries the local instrument UUID plus symbol, name, market
  (MIC), type and external identifiers (CUSIP, SEC CIK when the database has them), so a list can be
  restored into a different database where the UUIDs do not exist.
- **CSV**: columns `watchlist_name, position, instrument_id, symbol, name, market_mic, instrument_type,
  cusip, sec_cik, provider_hint, note`. Any text cell that starts with `= + - @`, tab or CR is prefixed
  with a single quote so a spreadsheet cannot run it as a formula; importing our own export removes
  that guard again.

## Import

Always **check first**. The API's `dry_run` defaults to true; the UI has a "Check file" button and
only enables "Import N instruments" after a check found something to add.

Rows are resolved in this order and never by company name:

1. the same local instrument UUID;
2. a stable external identifier (CUSIP, or SEC CIK via the issuer), narrowed by market/type/symbol
   when it maps to several instruments (share classes);
3. exact current symbol + market (MIC), optionally + type;
4. a provider mapping (`provider_hint` = `provider_id:provider_symbol`);
5. otherwise unresolved.

A ticker with no market (or one that matches several instruments) is reported **ambiguous** with the
candidates; an unmatched row is reported **not found** with the reason. Neither is silently dropped or
guessed. Fix the file (add `market_mic`, an identifier or the UUID) and check again.

Importing the same file twice is safe: existing lists are merged into, and rows already present are
reported `already present`. Limits: 5 MB, 20,000 items, 1,000 lists per import.

## Manage

Rename and reorder carry the version they were rendered from. If another tab changed the list you get
"changed elsewhere" instead of an overwrite: reload and retry. Archiving hides a list (its name becomes
reusable) and never touches instruments or other lists; there is no UI to restore one yet.
