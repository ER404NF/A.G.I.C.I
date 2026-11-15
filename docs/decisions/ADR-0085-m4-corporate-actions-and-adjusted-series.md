# ADR-0085 --- M4: corporate actions as stated by the provider, and a derived split-adjusted series beside RAW

Status: Accepted (foundation closeout pass 2, 2026-11-06; M4.8, M4.40, M4.41)

Date: 2026-11-06

## Context

M4.40 lists the adjustment modes and says RAW is the source of record; M4.41 says a corporate action keeps
`effective_date`, `provider_created_at`, `first_seen_at` and `ingested_at` ("an economic effective date is not
necessarily when the information first became available") and that raw bars are never overwritten by adjusted
values; M4.1 says raw and adjusted bars never collide. The separation existed (`adjustment_mode` is part of
every series key and `AlpacaMarketDataProvider` can fetch a provider-adjusted series) but nothing stored a
corporate action, so nothing could say WHEN a split became known, and no adjusted series could be built from
local facts.

Alpaca's own page (`GET https://data.alpaca.markets/v1/corporate-actions`, read 2026-11-06) answers sixteen
action types with their own field lists, dates `ex_date`, `record_date`, `payable_date`, `process_date`,
`effective_date`, and states that it "has no guarantees on the creation time of corporate actions". It states
no plan restriction, no rate limit number and no earliest date.

## Source requirements

`spec/milestones/M04.md` M4.7 (the endpoint), M4.8 (canonical history is RAW, adjusted variants are separate
series), M4.40, M4.41, M4.120 (a migration for canonical corporate-action fields), and the Definition-of-Done box
"corporate-action adjustments never overwrite raw history".

## Decision

1. **A corporate action is stored as the provider states it** (`corporate_actions`, migration `a1c3e5f70026`):
   one row per `(provider_id, provider_action_id)` with every date and rate the provider gave and the whole
   provider object (numbers as exact strings). All sixteen types are parsed; a type key this build does not know
   and an item that cannot be read are COUNTED and reported, never dropped silently.
2. **The four times are kept apart.** `effective_date` is the provider's own where it has one, else the
   `ex_date`. `provider_created_at` stays EMPTY because the provider states none: it is not invented from
   `process_date`. `first_seen_at` is when this system first saw the action and never moves; `ingested_at` is
   when the current version was stored; `last_seen_at` moves on every sighting.
3. **A changed action is a new revision** of the same row (`revision` + 1, `first_seen_at` kept); an unchanged
   one only moves `last_seen_at`. Content is compared by a hash of the normalised object, so `4` and `4.0` are one
   number. Nothing is deleted: the run never decides an action the provider no longer lists is gone.
4. **A symbol the instrument master lacks is stored unmapped and counted**; a symbol that names more than one
   instrument is NOT guessed: it is stored unmapped and the ambiguity is reported. The row is mapped the first
   time a refresh sees the symbol in the master.
5. **The adjusted series is DERIVED locally and kept beside RAW**: `adjustment_mode = DERIVED_CUSTOM`,
   `aggregation_origin = DERIVED_LOCAL`, so its key differs from RAW and from a provider's own `SPLIT_ADJUSTED`
   series. RAW is only read. Prices are divided and volume multiplied by the product of the ratios of the
   splits that take effect AFTER the bar's trading date in the exchange's time zone (a bar on the ex-date is
   already at the new price); a 4-for-1 split is ratio 4 and a 1-for-10 reverse split 0.1. Exact `Decimal`
   division at the context's 28 digits.
6. **Splits only.** Dividends, spin-offs, mergers and the rest are counted and listed as "not applied": the
   documentation does not define the adjustment each would need and this build does not invent one. A
   provider's own dividend- or all-adjusted series is a different series, fetched with the provider's
   `adjustment` option.
7. **Point in time.** `--known-at` / `known_at` applies only actions whose `first_seen_at` is at or before
   that moment, never one announced later. A rebuild after a new split stores each changed bar as the next
   REVISION of the same logical bar (highest revision wins on read, M4.14); unchanged bars are not rewritten, so
   a rebuild with nothing new writes nothing.
8. **Commands.** `market-data corporate-actions-refresh --symbols A,B --start D --end D [--execute]` (without
   `--execute` nothing is contacted or changed; a failed run is rolled back) and
   `market-data adjusted-series --instrument ID --timeframe S --start T --end T [--known-at T] [--execute]`.

## Alternatives considered

* Filling `provider_created_at` from `process_date`: a guess presented as a fact.
* Overwriting RAW with adjusted values or fetching only the provider's adjusted series: breaks the RAW source of
  record rule and cannot be made point-in-time.
* Adjusting for cash dividends with a total-return formula: the project would be inventing an adjustment the
  provider's documentation does not define.

## Consequences

* The fetch client has never called Alpaca (it needs the owner's keys, OWNER-ACTIONS 2); it is tested on
  documented-shape bodies written from the page, and an opt-in live test exists for the first real call.
* `data_quality=complete` (the documented default, sent explicitly) leaves out actions still missing a required
  field; they appear on a later refresh once complete.
* A bar stamped in the exchange's time zone near midnight uses the exchange's date; a 24/7 instrument has no
  splits, so the default zone never touches crypto.
