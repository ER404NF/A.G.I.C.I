# ADR-0089 --- M4: four corrections to the live Coinbase path, found by watching the real feed on the chart

Status: Accepted (foundation closeout pass 2, 2026-11-06; M4.21, M4.15, M5.151)

Date: 2026-11-06

## Context

Closing M5 (05-05, "verify against real M04 data") meant opening the 1m BTC-USD chart against the live Coinbase
Exchange feed through the application's own socket. Unit and fake-socket tests of the live runtime (ADR-0082) had
passed; the real feed showed four defects, each of which made the chart say something untrue or show nothing:

1. **Healthy stream, gap on every message.** The runtime reported 525 sequence gaps for 436 events on a connection
   with no reconnect, raised a persisted gap roughly every second, and 27 gaps stayed open in the e2e database. The
   chart's banner would have said "Data gap: N missing intervals" about a feed that lost nothing.
2. **Real matches discarded.** 963 messages produced 436 events: matches were thrown away as "duplicate / out of
   order".
3. **Every bar behind one bar stuck.** One minute of trades averaged to a repeating decimal (28 digits); the parquet
   store refuses to round, the writer re-queued the bar and retried it every second, and no bar after it was
   stored.
4. **Live bars invisible to every session view.** A bar built from trades said `session_kind = UNKNOWN`, and the
   bars endpoint leaves UNKNOWN out of REGULAR_ONLY, EXTENDED and CONTINUOUS, so even a stored live bar never showed
   on a reload; the browser filter that mirrors the endpoint rejected it as well.

## Source requirements

`spec/milestones/M04.md` M4.21 (Coinbase sequence rules: gap, duplicate, out-of-order), M4.15 (bars are stored
exactly), M4.13 (derived values are labelled derived); `spec/milestones/M05.md` M5.151, M5.152 (the chart renders
what M4 supplies and aggregates nothing itself), M5.239 item 5 (no mismatch between what is stored and shown).
Coinbase Exchange WebSocket feed pages, read 2026-11-06: "Sequence numbers are increasing integer values for each
product, with each new message being exactly one sequence number greater than the one before it", "Most feed
messages contain a sequence number", "Use the heartbeat channel to track the last trade ID and fetch trades that you
missed from the REST API". The pages do not say whether order-book events we do not subscribe to consume sequence
numbers, nor whether a ticker shares the match's sequence; the observation above shows both spaces differ and have
holes, so the rule below does not depend on either.

## Decision

1. **Matches are tracked by `trade_id`**, which is contiguous per product: a jump is a real gap (the missing trade
   ids are in the gap's detail, as before) and a repeated or lower id is a duplicate that is not applied twice. A
   trade id that is not a number is applied and never called a gap.
2. **A ticker is a snapshot**, not a stream of facts: only an older ticker is dropped (by the ticker's own
   sequence); a hole between tickers is no data gap. A heartbeat is liveness only. All trackers restart on a new
   connection, as before.
3. **A computed ratio is rounded once, at the storage scale.** `models.ratio` divides in a wide context and rounds
   half-to-even to 18 decimals; the live bar's VWAP and the derived-timeframe VWAP use it. The store still refuses
   to round a *raw* price. A bar the store still cannot hold is **set aside, counted (`bars_rejected`, in
   `/market-data/live-status`) and logged with its instrument and start**, instead of being retried for ever in
   front of every other bar. This is the one place a bar is not retried; every other failure still is.
4. **A Coinbase bar built from trades is `CONTINUOUS_24_7`** (`StreamDefinition.session_of`): the exchange never
   closes. Alpaca stays UNKNOWN, as before, until a calendar classifies sessions (a US equity bar must not claim
   REGULAR without one).
5. The live bar event on the browser socket carries `session_kind`, the one field the chart needs to apply the same
   session filter as the REST answer; the chart applies a live bar only when its timeframe, instrument and session
   belong to the chart (`features/chart/chart-engine/chart-live.ts`).

## Alternatives considered

* **Keep the product sequence and loosen the thresholds**: no threshold separates a feed with holes by design from
  a feed that dropped messages.
* **Heartbeat `last_trade_id` as a second gap source**: it would also catch a dropped *tail* (the last trades before
  a quiet period). Not done: the docs give no ordering guarantee between a match and the heartbeat that names it, so
  a heartbeat could be read as a gap that is only a message in flight. A dropped tail is found by the next match's
  id and by the periodic gap scan (ADR-0084).
* **Round every price on the way in**: it would hide a provider sending more precision than the store holds.

## Consequences

* Healthy-feed check, real Coinbase, 80 seconds with a 1m BTC-USD chart open: 956 messages, 876 events, 0 sequence
  gaps, 0 duplicates, 0 gaps raised, 0 flush failures, 0 rejected bars, and 36 distinct legend readings as live
  bars arrived (before: 525 gaps, 436 of 963 messages kept, no live bar on the chart).
* Tests: `tests/unit/marketdata/test_coinbase_tracking.py` (13), `test_vwap_storage_scale.py` (12),
  `tests/integration/test_live_service_postgres.py` (a bar the store cannot hold is set aside and the next is
  written), `test_live_runtime_postgres.py` (a Coinbase minute reaches the browser as a 24/7 bar); break-checked
  (`scripts/mutation/breaks_coinbase_tracking.json`, `breaks_vwap_scale.json`, `breaks_live_reject.json`,
  `breaks_session_of_*.json`).
* `LiveStatus` gains `bars_rejected`; the generated OpenAPI is regenerated in the closing pass.
* Gaps that the old rule left OPEN in a database (they are false) are repaired like any gap by the scanner
  (ADR-0084); nothing is deleted by this change.
