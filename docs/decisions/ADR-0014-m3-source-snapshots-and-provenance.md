# ADR-0014 --- Append-only source snapshots and provenance

Status: Accepted

Date: 2026-09-21

## Context

Directory files can be truncated, replaced by an HTML challenge page, or change schema. If the canonical universe is rebuilt from whatever was last downloaded, an error page becomes a mass delisting, and a backtest cannot say which universe it used.

## Source requirements

`spec/milestones/M03.md` M3.7.1-M3.7.5, M3.10, M3.5.8-M3.5.9.

## Decision

Raw bytes are stored before anything interprets them, append-only, under `data/raw/instrument_master/<source>/YYYY/MM/DD/` with a SHA-256 manifest; a stored file is never overwritten (different bytes under the same name get a hash suffix). Import is: store raw, run fail-safe anomaly gates (record count drop > 20%, unparsable rows > 5%, schema/HTML/empty/corrupt symbols), and only then write staging rows in one short transaction. A rejected snapshot keeps its evidence and a reason and reconciles nothing. Reconciliation is plan-then-apply and moves the snapshot STAGED -> RECONCILED. A deterministic `instrument_master_build_id` hashes the ordered snapshot hashes, parser versions, reconciliation/normalization versions and manual decisions.

## Consequences

Re-importing identical bytes is a no-op; the universe is reproducible from snapshots; a bad file cannot silently delist anything. Thresholds are project defaults (config), not external standards. Storage grows with every distinct snapshot.
