# ADR-0086 --- M4: raw provider answers are kept compressed, and pruned only when verified and over a cap

Status: Accepted (foundation closeout pass 2, 2026-11-06; M4.54, M4.62, M4.126)

Date: 2026-11-06

## Context

The Definition-of-Done box "raw provider artifacts have bounded retention" had nothing behind it: the
adapters parsed an answer and threw it away, so no bar could be traced back to the words the provider used. M4.54
names the place (`data/raw/market_data/`), M4.62 the initial policy ("REST bar responses retain compressed", a
trade WebSocket journal for 30 days, a quote journal for 7, error windows until resolved plus an audit period,
and a configurable disk cap), M4.126 repeats it and adds "no automatic destructive cleanup without
manifest/canonical verification".

## Source requirements

`spec/milestones/M04.md` M4.54, M4.62, M4.126, M4.127 (tick capture stays demand-driven; later microstructure
research can opt in), M4.146 (no secret or raw body in an error).

## Decision

1. **Every REST answer a backfill parses is kept**, gzip-compressed (`mtime` 0, so equal bodies are equal
   bytes), content-addressed (`rest_bars/provider=P/feed=F/date=D/<sha256>.json.gz` under
   `data/raw/market_data/`), written to a temp file and renamed (atomic). The same answer twice is one file.
   `BarFetchResult` carries the answers as `RawResponse(request, status, body)`; the adapters (Alpaca, Coinbase)
   fill it; `request` holds the method, host, path and query parameters and never a header, so no key can enter.
2. **A manifest row per artifact** (`market_data_raw_artifacts`, migration `a1c3e5f70027`): kind, provider, feed,
   instrument, timeframe, the window that was asked, path, SHA-256, raw and stored size, the request, the HTTP
   status, creation time, `pruned_at`. The path is unique, so a repeated answer adds no row.
3. **The hook is `run_backfill(raw_sink=...)`**, called after each chunk. A sink that fails (full disk, lost
   database) becomes a note on the result and the bars are stored anyway: the raw copy is forensic, the bars are
   the product. The backfill job, the gap repair job and `backfill --execute` / `repair-gaps --execute` pass a sink.
4. **Bounded by a cap**: `market_data_raw_max_local_gb` (default 10, this project's own number: the spec gives
   none for raw artifacts, only "configurable"). Age alone deletes nothing, because M4.126 keeps REST artifacts
   "as practical".
5. **Pruning (`market-data raw-artifacts --prune [--execute]`)** only runs while the tree is over the cap, takes the
   OLDEST first, and only an artifact that is verified: the coverage table says canonical RAW bars were stored for
   its whole window, AND its file still decompresses to the recorded hash. An artifact that fails either test is
   kept, listed, and may leave the tree over the cap. The file is deleted first and the row marked after, so a
   crash leaves a marked-later row for a missing file, never an unknown file. The row stays as the record.
6. **`market-data doctor`** shows `raw_artifacts` (warning at 85% of the cap).

## What is not built, and why

* The trade and quote WebSocket journals (30 and 7 days) belong to optional tick capture. M4.127 says tick
  capture stays demand-driven and later microstructure research can opt in; 04-07 is EXCLUDED on the same words.
  `RawKind` has one member, and the manifest check constraint says so.
* Error windows: provider errors are redacted by design (M4.146), so no error body exists to keep; the gap rows
  already record unresolved windows (ADR-0084).

## Consequences

* A backfill writes a few small files per request; at the documented limits (300 candles a request for
  Coinbase) that is a few kilobytes compressed.
* If the raw cap is reached and nothing is verified, nothing is deleted and the doctor keeps warning. That is the
  intended failure: the spec prefers keeping to unverified deletion.
