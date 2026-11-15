# ADR-0088 --- M3: Alpaca's asset list becomes a provider mapping of the instrument master

Status: Accepted (foundation closeout pass 2, 2026-11-06; M3.5.7, M3.8)

Date: 2026-11-06

## Context

The M3 schema has `provider_instruments` (one row per provider's own name for an instrument: symbol, asset id,
exchange, status, tradable, data availability, temporal first / last seen) but nothing filled it for Alpaca:
mappings were seeded by tests only. M3 gate rows 015 / 016 ask that Alpaca enrichment not fail a bootstrap without
credentials and that "Alpaca mapping stays provider-specific"; 038 / 039 ask for one issuer with many instruments
and one instrument with many provider mappings.

Alpaca's own page (`GET https://paper-api.alpaca.markets/v2/assets`, docs read 2026-11-06) answers a JSON array of
assets sorted by class, exchange and symbol: `id`, `class`, `exchange`, `symbol`, `name`, `status`, `tradable`,
`marginable`, `shortable`, `fractionable`, optional `cusip`, `borrow_status`, `attributes`. It states no page
size, number of assets, rate limit, share-class spelling or symbol-change handling.

## Source requirements

`spec/milestones/M03.md` M3.5.7 (provider availability is temporal and never deletes identity), M3.8 (enrichment is
conservative); `docs/evidence/M03-gate.md` rows 015, 016, 038, 039.

## Decision

1. **The mapping is provider knowledge beside the instrument.** `instrument-master alpaca-assets [--execute]` asks
   Alpaca for the `us_equity` assets (every status) and writes `provider_instruments` rows with provider `alpaca`:
   Alpaca's symbol, asset id, exchange, class, status, `tradable`, and in `metadata` its name, margin / short /
   fractional flags, borrow status, attributes and CUSIP. The instrument, its symbol and its aliases are never
   touched. `data_available` stays empty: the list does not say whether market data exists for an asset.
2. **Conservative matching, as in the SEC enrichment.** The asset's `exchange` becomes a MIC by a project mapping
   (NASDAQ XNAS, NYSE XNYS, AMEX XASE, ARCA and NYSEARCA ARCX, BATS BATS); OTC and TXSE have none and are counted,
   never matched on the symbol alone. One ACTIVE instrument on that venue with that U.S.-normalised symbol is mapped;
   none is `unmatched` (nothing is created in the master from Alpaca's list); several are `ambiguous` and not
   guessed. An Alpaca asset id already mapped to a DIFFERENT instrument is a conflict, reported and not relinked.
3. **Re-runs are idempotent and temporal.** An unchanged asset only moves `last_seen_at`; a changed field is an
   update with `first_seen_at` kept; a mapping Alpaca no longer lists keeps its row untouched and is counted as
   `not_listed_now`, because Alpaca said nothing new about it.
4. **Without keys nothing fails**: the command says the keys are not configured (OWNER-ACTIONS 2) and exits with 2;
   no bootstrap or other command needs it.
5. Without `--execute` Alpaca is still asked (read-only) and the plan is reported; the database is not changed.

## Alternatives considered

* Creating instruments from Alpaca's list: it would let a provider decide what exists; identity comes from the
  directories (Nasdaq, SEC), and Alpaca's list only says what Alpaca can trade.
* Matching on the symbol alone: ticker reuse across venues makes it wrong.

## Consequences

* The client has never called Alpaca (keys needed); it is tested on documented-shape bodies. The first live run
  shows how many assets there are, which exchange values appear that are not mapped, and whether share classes
  match (the page does not say how they are spelled; the normaliser treats `.`, `-`, `/` and a space as one).
* `provider_instruments.provider_asset_id` is the join key for later features (order routing is out of scope).
