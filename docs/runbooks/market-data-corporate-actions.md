# Runbook: corporate actions and the adjusted series (M4.8, M4.40, M4.41; CLOSEOUT 04-06; ADR-0085)

RAW bars are the source of record and are never changed. A split changes what an old price MEANS, so the
adjusted view is a separate, derived series (`DERIVED_CUSTOM`) built from RAW bars plus the corporate actions
this system has stored.

## 1. Fetch the actions (needs the Alpaca keys, OWNER-ACTIONS 2)

```
cd apps/api
uv run trading-platform market-data corporate-actions-refresh --symbols AAPL,MSFT --start 2020-01-01 --end 2020-12-31
uv run trading-platform market-data corporate-actions-refresh --symbols AAPL,MSFT --start 2020-01-01 --end 2020-12-31 --execute
```

The first form lists what is stored and what would be asked and contacts nothing. The second asks Alpaca
(`GET /v1/corporate-actions`, filtered by `process_date`, inclusive, all pages) and stores the answer. Read the
report:

| Line | Meaning |
|---|---|
| `inserted` / `revised` / `unchanged` | new actions / the provider changed one (revision + 1, `first_seen_at` kept) / seen again as before |
| `unmapped` | the symbol is not in the instrument master: kept, mapped on a later refresh once it is |
| warning "NOT guessed" | a symbol names more than one instrument: nothing is mapped until that is resolved (`instrument-reconciliation.md`) |
| warning "not asked for" | actions about other symbols (the new side of a merger): stored, unmapped |
| warning "type(s) this build does not know" / "could not be read" | counted, not stored: report it, do not edit the rows |

A run that fails is rolled back whole. A 403 is reported as it is: Alpaca's page does not say which plans may read
this endpoint.

## 2. Build the split-adjusted series

```
uv run trading-platform market-data adjusted-series --instrument <uuid> --timeframe 86400 --start 2020-01-01 --end 2021-01-01
uv run trading-platform market-data adjusted-series ... --execute [--known-at 2020-09-01]
```

Without `--execute` it lists the splits it would apply. With it, RAW bars in the range are read and the derived
bars written under `DERIVED_CUSTOM`. Only forward and reverse SPLITS are applied; every other known action type is
listed as "not applied" in the report (the documentation does not define how a dividend or a merger adjusts a
price, and this build does not invent it). A bar before a split has its prices divided and its volume multiplied
by the split ratio; the bar on the ex-date and later are untouched.

* A rebuild with nothing new writes nothing. After a new split, each bar it changes is stored as the next
  REVISION (highest revision wins on read); unchanged bars are not rewritten.
* `--known-at` applies only the actions this system had SEEN by then (`first_seen_at`), which is what a
  point-in-time study needs.
* The adjusted series has its own coverage; `market-data coverage --instrument <uuid>` lists it apart from RAW.

## 3. Things to know

* `provider_created_at` is empty on purpose: Alpaca states no creation time, so `first_seen_at` (when this system
  first saw the action) is the only honest "known since". An action that the provider announced on Monday but this
  system first fetched on Friday is "known" from Friday.
* If a split looks wrong, compare `corporate_actions.details` (the provider's object as received) with Alpaca's page;
  do not edit the rate columns.
* Provider-adjusted series (`SPLIT_ADJUSTED`, `DIVIDEND_ADJUSTED`, ...) are fetched like any other series with the
  provider's `adjustment` option; they are different series and are never blended with the derived one.
