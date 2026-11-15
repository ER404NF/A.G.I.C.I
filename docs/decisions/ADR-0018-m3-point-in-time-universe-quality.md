# ADR-0018 --- Point-in-time identity and survivorship-bias honesty

Status: Accepted

Date: 2026-09-21

## Context

A free, authoritative, complete history of delisted U.S. securities and of the BIST universe was not verified for this $0 architecture. A backtest over today's survivors overstates results.

## Source requirements

`spec/milestones/M03.md` M3.9, M3.10, M3.5.10.

## Decision

Identity is stored point-in-time where the source allows it (alias validity ranges, status events, snapshots). An `effective_at` is never fabricated from a current-state snapshot; the observation time is stored separately. A source that stops listing an instrument is recorded as SOURCE_MISSING_PENDING on the first missing full snapshot and made INACTIVE (reversibly) only after two consecutive missing snapshots; it is never moved to DELISTED automatically, and a DELISTED instrument that reappears is flagged for review instead of revived (ticker reuse). Every future backtest must store the `instrument_master_build_id`, and backtests earlier than reliable local history must warn or require an explicit survivorship-biased override.

## Consequences

Some historical questions can honestly only be answered "unknown". Absence from a directory is weak evidence, so DELISTED still requires a person; the INACTIVE state is deliberately reversible.
