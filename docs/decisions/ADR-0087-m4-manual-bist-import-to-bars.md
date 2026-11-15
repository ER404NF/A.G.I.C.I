# ADR-0087 --- M4: a hand-saved Borsa Istanbul daily file becomes bars, labelled by what was declared

Status: Accepted (foundation closeout pass 2, 2026-11-06; M0.23, M0.28, M4.27)

Date: 2026-11-06

## Context

M0.23 forbids a high-frequency Borsa Istanbul scraper and the exchange's free pages are for people (charts and
bulletins, 15 minutes delayed, history sold). M0.28 defines the manual route: a person saves or exports a file and
imports it with a manifest. The project already validated and parked such files (`manual_csv`, layout `ohlcv_v1`,
`accept_import` / `reject_import`) but nothing stored an accepted file's bars, so a hand-saved file never reached a
chart. The policy file already has a rule for the source (`borsa_istanbul_import`, `OFFICIAL_DELAYED_MANUAL`) and
the resolver already knows the idea ("exact imported-bulletin coverage for this instrument") but nothing could set
it for an instrument.

M4.27 separately asks for `import-bist-bulletin --file --kind equity` and says "never guess undocumented direct
download patterns; save official file manually; preserve raw file; parse only after actual file schema is
inspected/versioned". No real saved bulletin has been supplied, so there is no schema to inspect.

## Source requirements

`spec/milestones/M00.md` M0.23, M0.28; `spec/milestones/M04.md` M4.27, M4.3 (quality classes), M4.134 context.

## Decision

1. **Build the M0.28 path, not the bulletin parser.** `market-data import-bist-csv --file F --manifest M
   --instrument ID [--official] [--execute]` stores an `ohlcv_v1` file. The bulletin command (M4.27's own name) is
   NOT built: parsing a layout nobody has inspected is exactly what the spec forbids. A person who has a real saved
   bulletin supplies it (OWNER-ACTIONS 11) and a parser is written against that file.
2. **A file is one unit.** It is checked whole and refused whole; not one bar is stored from a refused file. Checks:
   the manifest loads (YAML or JSON, unknown fields refused); its market is `BIST` / `XIST`; the instrument exists,
   trades on `XIST` and has the manifest's symbol; every row has a real date, finite numbers, consistent OHLC and a
   non-negative volume; no date repeats; the first and last row dates are the ones the manifest declares; the
   manifest's adjustment has an M4 equivalent (RAW, SPLIT_ADJUSTED, DIVIDEND_ADJUSTED; the other two words are
   refused, never mapped by guess). Up to 20 reasons are listed.
3. **Bars.** Provider `borsa_istanbul_import`, feed `manual_csv`, daily, exact `Decimal` from the file's text, no
   VWAP or trade count (the file has none), aggregation origin `MANUAL_IMPORTED`. A day spans the local calendar day
   of the manifest's time zone. The session is `REGULAR`: the file does not say which hours a day covers, so this is
   an assumption, written here, made for the same reason as the Alpaca daily bars (the default chart session filter
   would otherwise hide the series).
4. **The label is what was declared.** `MANUAL_IMPORTED` by default; with `--official` the person declares the file
   is Borsa Istanbul's own data and the label is `OFFICIAL_DELAYED_MANUAL`. The system cannot verify the claim.
   Bars are never labelled real time. When a chart is served, the source quality is the quality STORED with the
   import (the lower claim if both exist), not the policy's best case.
5. **Imports reach the chart through the resolver.** `MarketDataResolver.resolve(..., official_bist_coverage=)` takes
   the answer per instrument; the query service gives it from the coverage table (an import exists for this
   instrument or not). With none, the behaviour is unchanged (no official BIST coverage: the unofficial fallback if a
   person turned it on, else no source).
6. **The raw file is kept.** The pair moves to `data/imports/accepted/` byte for byte only AFTER the bars are stored;
   the report carries the file's SHA-256. A refused pair moves to `data/imports/rejected/` with the reasons beside it.
   Without `--execute` every check runs and nothing is stored or moved.
7. **An import cannot be re-fetched.** The plan for a backfill of such an instrument says it has no feed.

## Consequences

* Re-importing the same file stores each bar once (content-addressed); importing a corrected file for the same days
  writes the changed bars under the same logical keys (the store's revision rules apply).
* Coverage is registered for the declared range, so non-trading days inside it count as covered, like any provider
  answer; no gap is invented for them.
