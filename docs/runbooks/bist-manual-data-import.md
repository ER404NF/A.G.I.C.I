# Runbook: Borsa Istanbul data by manual import (M4.149, M0.23, M0.28)

Borsa Istanbul has no free real-time or bulk historical feed the project may scrape (M0.23 says not to build a
high-frequency scraper; the pages carry charts and bulletins for people, "All data are 15 min delayed"; the
historical sets are sold). The supported route is a person saving or exporting data and importing it.

## What exists

`data/imports/{inbox,accepted,rejected}/` and the `manual_csv` provider (`providers/manual_import/`):

* a data file `date,open,high,low,close,volume` (the `ohlcv_v1` layout; the header is the project's documented
  interpretation, M0.28 gives no exact columns) next to a manifest naming `provider`, `source_name`,
  `asset_class`, `market`, `schema: ohlcv_v1`, `symbol`, `currency` (3 letters), `adjustment`, `timezone`,
  `first_row_date`, `last_row_date`, optional `source_url` and `notes`;
* validation (an unknown schema, a reversed date range or a bad currency is rejected, never coerced);
* `accept_import` / `reject_import` move the file and its manifest together; a rejected pair keeps a
  `*.rejection_reason.txt`.

The company directory (not prices) comes from KAP: `docs/runbooks/kap-manual-import.md`.

## Importing a file (CLOSEOUT 04-10, ADR-0087)

```
cd apps/api
uv run trading-platform market-data import-bist-csv --file data/imports/inbox/thyao.csv \
    --manifest data/imports/inbox/thyao.manifest.yaml --instrument <uuid of the XIST instrument>
uv run trading-platform market-data import-bist-csv ... --execute [--official]
```

Without `--execute` every check runs and nothing is stored or moved. The checks, all of which must pass for ANY
bar to be stored (a file is one unit): the manifest loads (YAML or JSON; unknown fields refused); its `market` is
`BIST` or `XIST`; the instrument exists, trades on `XIST` and has the manifest's `symbol`; every row has a real
`YYYY-MM-DD` date, finite numbers, consistent open/high/low/close and a non-negative volume; no date repeats; the
first and last row dates are the manifest's `first_row_date` / `last_row_date`; the manifest's `adjustment` is
`RAW`, `SPLIT_ADJUSTED` or `DIVIDEND_ADJUSTED` (the other two are refused: say which one the file really is).

* On success the bars are stored (provider `borsa_istanbul_import`, feed `manual_csv`, daily), and the pair moves to
  `data/imports/accepted/` byte for byte; the report gives the file's SHA-256.
* On failure nothing is stored; the pair moves to `data/imports/rejected/` with `<name>.rejection_reason.txt`
  listing up to 20 reasons (line numbers included). Fix the file and import again.
* The label is `MANUAL_IMPORTED`. `--official` is YOUR declaration that the file is Borsa Istanbul's own data; it
  makes the label `OFFICIAL_DELAYED_MANUAL`. The system cannot check it. Nothing is ever labelled real time.
* A day is the calendar day of the manifest's `timezone`; the session is stored as `REGULAR` (an assumption, the file
  does not say which hours a day covers).
* The chart then serves the instrument from the import, with the stored label. Importing the same file twice stores
  each bar once.

## What does not exist yet

`market-data import-bist-bulletin --file --kind equity` (M4.27): it needs the layout of a real saved bulletin, which
nobody has supplied, and the spec says to parse only after the actual schema is inspected (OWNER-ACTIONS 11).

## Rules that hold either way

* An imported file is labeled as such, never as exchange data and never as real time.
* Unofficial sources (Yahoo through yfinance) are a separate personal fallback: `yfinance-personal-source.md`.
