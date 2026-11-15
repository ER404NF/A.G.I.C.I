# ADR-0081 --- M4: the Alpaca Basic (IEX) adapter, built from the documentation and not yet run

Status: Accepted (foundation closeout, 2026-11-05; M4.1 "Sources", M4.9-M4.12, M4.86, M4.124)

Date: 2026-11-05

## Context

M4.1 names Alpaca Basic IEX as the U.S. equity source. Until now the normalizer, live manager, sink and policy
existed, tested against synthetic fixtures, but nothing could fetch a bar or open a socket, and every number in
`providers/limits.py` was the specification's assumption. The owner's Alpaca keys do not exist in this
environment (OWNER-ACTIONS 2), so the adapter cannot be run against the service from here.

## Source requirements

`spec/milestones/M04.md` M4.1 (Sources), M4.9-M4.12 (Alpaca realtime and history, updated bars), M4.86 (adapter
contract), M4.124 (live transport). Alpaca's own documentation, read on 2026-11-05: "About Market Data API"
(plan table), "Historical bars", "Latest bars", "WebSocket Stream".

## Decision

1. **Documented shapes only.** `AlpacaMarketDataProvider` calls `GET https://data.alpaca.markets/v2/stocks/bars`
   (one symbol per call through the multi-symbol endpoint) and `GET /v2/stocks/bars/latest` for health.
   `AlpacaWsTransport` speaks the documented WebSocket protocol: welcome, `auth` message within 10 seconds,
   `subscribe`/`unsubscribe`, array frames. Nothing else about the service is assumed; what the documentation
   does not say (which hours a daily bar covers) is written next to the data as a warning.
2. **Always `feed=iex`.** The documented default is `sip`, which the Basic plan cannot read.
3. **The documented inclusive `end`.** The project's ranges are half-open, so the request ends one second short
   and the result is filtered again to `[start, end)`: a boundary bar is neither fetched twice nor kept twice.
4. **Exact numbers.** Responses are parsed with `parse_float=Decimal`, so a price is never rounded by a float.
5. **Sessions come from the stored calendar, never from the clock.** Intraday bars carry the session the stored
   `US_EQUITY` calendar assigns to their start; with no stored rows they are `UNKNOWN` and the result says so
   (M4.11), which regular-hours queries then leave out. Daily bars are stored `REGULAR` with a warning on every
   result. The backfill job loads the calendar (`load_session_classifier`) with a day of margin on each side,
   because a session is stored under its local date and an after-market session ends the next UTC day.
6. **Keys stay on the server.** `ALPACA_API_KEY_ID` / `ALPACA_API_SECRET_KEY` are read from the environment or
   the git-ignored `.env` (`read_provider_credentials`, `SecretStr`), sent only in the documented headers
   (REST) or the one login message (WebSocket), and never put in a URL, a log line, a response, an error or a
   metric label. The registry reports a missing key as a sentence naming the variables, not the values.
7. **Our words for stream errors.** The documented error codes (400-410, 500) map to categories (401/402 AUTH,
   409 ENTITLEMENT, 404/406/407/500 TRANSIENT, the rest INVALID_REQUEST) through a fixed table, and the error
   text is the table's, never the server's free text. A test found why: `safe_message`'s pattern masking did not
   catch a short key id echoed back by a server, and a transport that holds the keys must not depend on it.
8. **One connection.** The Basic plan allows one connection and 30 symbols. A 406 is transient (a previous
   connection of ours may not have been released yet), so the manager backs off and reconnects.
9. **Limits carry their provenance.** `SourceLimits.provenance` says where each entry's numbers come from:
   Alpaca's from its documentation (2026-11-05, not yet confirmed by calling it), Coinbase's from its
   documentation and a live run, Yahoo's still the specification's assumption. The generated guide and its
   contract test follow the registry instead of saying "none in this build" by hand.

## Alternatives considered

* Header authentication for the WebSocket: documented too, but the login message keeps the keys out of the
  handshake request, which proxies and servers may log.
* Reading the keys from `secrets/` files like the PostgreSQL password: the project already reads every other
  provider key from `.env` (`.env.example`), and the presence check, resolver and doctor already look there.
* `feed=sip` when the account allows it: needs the paid plan and an entitlement check; not offered by the Basic
  plan this project targets.

## Consequences

* The first call against the real service will confirm or correct every field and limit. The three opt-in tests
  in `tests/live/test_live_market_sources.py` (REST health and daily bars, an IEX login, the always-on
  `/v2/test` stream) are written for that day and skip, saying why, until keys exist.
* Latest snapshots, trade and quote history, corporate actions (04-06) and the asset mapping (03-02) are not
  part of this adapter.
* Until a calendar is stored, intraday Alpaca bars are stored `UNKNOWN`: truthful, but a regular-hours chart
  of them is empty. `market-data calendar-refresh` (CLOSEOUT 04-12) fills `market_sessions` from Alpaca's
  documented `GET /v2/calendar` on the Trading API host (`paper-api.alpaca.markets`, the host the page
  documents). It is a deliberate command, not something a backfill does behind the owner's back, and it is
  authoritative for the range it was given: it removes stored days the answer no longer lists, except when
  the answer looks wrong. It sends plain dates although the page types them `date-time`; the first live run
  confirms that.
