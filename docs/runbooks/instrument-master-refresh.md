# Runbook --- refresh the instrument master

Sources, URLs and rights notes: `docs/generated/instrument-sources.md`. Nothing here needs a
running API; everything talks to the local database and `DATA_ROOT`.

## First look (safe, changes nothing)

```bash
trading-platform doctor                              # extensions, schemas, snapshot ages, build id
trading-platform instrument-master status            # sources, counts, pending candidates, build id
trading-platform instrument-master source-check nasdaq_listed   # fetch + validate; stores NOTHING
```

`source-check` is the first real network call the project makes; the code was tested only against
a mock transport, and the URLs in `config/instrument_master.yaml` are marked `not verified`.

## Refresh

```bash
trading-platform instrument-master refresh --all                 # nasdaq listed, other listed, SEC
trading-platform instrument-master refresh --source nasdaq_listed
trading-platform instrument-master refresh --source <id> --dry-run        # plan only
trading-platform instrument-master refresh --source <id> --snapshot-only  # store + stage, no reconcile
```

- Each source is processed independently; one failure never blocks or undoes another.
- The SEC is contacted only when `SEC_USER_AGENT_APP_NAME` and `SEC_USER_AGENT_CONTACT_EMAIL` are set.
- A `304 Not Modified` records nothing new. Identical bytes are `UNCHANGED` (idempotent).
- A staged but never-reconciled snapshot (an earlier `--dry-run`) is reconciled by the next real run.

## Offline / manual files

```bash
trading-platform instrument-master import-file --source nasdaq_listed --file ./nasdaqlisted.txt
trading-platform instrument-master import-kap-csv --file ./companies.csv     # see kap-manual-import.md
```

## When a snapshot is REJECTED

The command exits 1 and prints the reasons (`RECORD_COUNT_DROP`, `UNPARSABLE_ROWS`,
`NOT_A_DATA_FILE`, `SCHEMA_MISMATCH`, `EMPTY_SNAPSHOT`, `SYMBOLS_CORRUPTED`). Nothing was reconciled and the
raw file is kept under `data/raw/instrument_master/<source>/...` as evidence.

1. Open the raw file. An HTML body means the source served a challenge/error page: retry later.
2. A real, large change (a genuine 25% drop) is not auto-accepted. Review it, then either fix the
   parser/mapping or, if you are certain, raise `anomaly_gates` in `config/instrument_master.yaml`
   deliberately and re-run. Never edit the raw snapshot.

## After a refresh

The pipeline rebuilds the search projection and prints the new `build_id`. If you changed data by
other means, run `trading-platform instrument-master rebuild-search-index`. Record the `build_id`
with any backtest or experiment (it identifies the exact universe used).

## Alpaca's names for the instruments (CLOSEOUT 03-02, ADR-0088)

```
uv run trading-platform instrument-master alpaca-assets            # asks Alpaca (read-only), reports the plan
uv run trading-platform instrument-master alpaca-assets --execute  # writes provider_instruments rows
```

Needs the Alpaca keys (`docs/evidence/OWNER-ACTIONS.md` item 2); without them it says so and exits 2, and nothing
else depends on it. It never creates or changes an instrument: it records Alpaca's `id`, `symbol`, `exchange`,
`status`, `tradable` and flags beside the instrument it matches (same venue, same U.S.-normalised symbol, one active
instrument). Read the report: `unmatched` (Alpaca lists it, the master does not: nothing is created),
`unmapped_exchange` (OTC, TXSE: left alone), `ambiguous` and `conflicts` (named, never guessed or relinked),
`not_listed_now` (a mapping Alpaca stopped listing keeps its row and status).

## Recovery

The projection is disposable: `rebuild-search-index` recreates it from canonical tables. Canonical
tables can be re-derived from the retained raw snapshots (hash-verified with `SnapshotStore.verify`).
