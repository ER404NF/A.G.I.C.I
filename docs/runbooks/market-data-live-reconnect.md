# Runbook: live market data and reconnects (M4.149; CLOSEOUT 04-01, 04-03, 04-04)

## What exists

* `marketdata/live_manager.py`: the connection state machine. On a drop it moves to `RECONNECTING`, waits
  with exponential backoff and jitter (`chunking.backoff_delay`), resubscribes the whole desired set, and
  records the finished outage as one `WS_DISCONNECT` gap (a reconnect that drops again without a message is
  one long gap). After 8 failed attempts (the default) it gives up and says so; a connection that carried
  data restarts the backoff.
* `marketdata/live_runtime.py` (ADR-0082): the always-on runtime the API starts and stops in its lifespan
  (`MARKET_DATA_LIVE_ENABLED`, default on). It takes the PostgreSQL lease `market_data_live_manager` (one owner;
  a standby process waits and takes over), opens a provider connection only while a browser subscribes (and
  closes it `MARKET_DATA_LIVE_IDLE_CLOSE_SECONDS` after the last one leaves), restarts a session that ends, and
  HALTS a provider whose login was rejected or whose entitlement is missing instead of retrying blindly.
* Two providers: Coinbase Exchange (public feed, always defined) and Alpaca Basic IEX (defined only when both
  Alpaca keys are configured; otherwise `live-status` says why under `unconfigured`). Alpaca's socket is
  `wss://stream.data.alpaca.markets/v2/iex`, limited to 30 symbols (the application keeps 28).
* `GET /api/v1/market-data/live-status`: per provider the connection state, what is subscribed, what did not
  fit (`snapshot_only`), message / quarantine / reconnect counts, the last error, flush failures, and the gap
  scanner's counters. This is the first place to look.
* `marketdata/lease.py`: one process owns the provider sockets (a PostgreSQL advisory lock on its own
  connection; a dead owner releases it).
* Gap repair (ADR-0084): the owner scans for the gaps a drop leaves and queues a repair job for each; see
  `market-data-gap-repair.md`.
* A bounded smoke test: `market-data stream-test --provider coinbase_exchange --instrument <uuid> --seconds 20`
  connects, listens and reports what arrived. It writes nothing and runs no pipeline.

Recorded proofs against the real providers are in `docs/evidence/M04-gate.md` (`scripts/live_proof.py`).

## When the stream seems dead

1. `GET /api/v1/market-data/live-status` (signed in): `owner` false means another process holds the lease or
   the database is unreachable (`lease_error` names the error type); a provider in `AUTH_FAILED` / `DISABLED`
   is halted until the configuration is fixed and the API restarted.
2. `market-data doctor` (database, data root, Parquet/DuckDB, adapters registered, unrepaired live gaps).
3. `market-data stream-test ...` for the provider: ticks arriving means the provider and the adapter work.
4. `GET /api/v1/market-data/sources`: the provider's quality class and limits as the product shows them.
5. After an outage: `market-data gaps --status OPEN` and `market-data-gap-repair.md`.

Never fill a gap by hand or by interpolation; the chart shows missing bars as missing, and that is correct.
