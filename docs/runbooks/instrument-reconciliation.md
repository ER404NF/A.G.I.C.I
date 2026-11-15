# Runbook --- reviewing reconciliation candidates

Reconciliation is plan-then-apply. It never merges two instruments on its own: name similarity alone
is not evidence (ADR-0012).

## What creates a candidate

A NEW symbol appears on a venue while an existing instrument on the SAME venue with the SAME
normalized name has a symbol that is no longer in the snapshot. A new instrument is created for the
new symbol, and a `POSSIBLE_SYMBOL_CHANGE` candidate (score 0.60, `auto_merge: false`) records the
evidence for a person.

Also reported as warnings, not candidates: `DELISTED_REAPPEARED` (a symbol matches a DELISTED
instrument: ticker reuse is possible, so it is never revived), `UNMAPPED_VENUE` (an exchange code with
no MIC, skipped), `DUPLICATE_LISTING_IN_SNAPSHOT`.

## Review

```bash
trading-platform instrument-master candidates list                # pending
trading-platform instrument-master candidates list --status ALL
trading-platform instrument-master candidates approve <candidate-id>
trading-platform instrument-master candidates reject <candidate-id>
```

Look at the evidence (`old_symbol`, `new_symbol`, `venue`, `normalized_name`). Confirm with an
authoritative source (a company announcement, the exchange), not just the name.

## What approve does

- The OLD instrument survives with its UUID (watchlists, alerts and backtests keep working).
- Its listing alias is closed as `FORMER_SYMBOL` (still resolvable historically, shown in details);
  the new symbol becomes its primary listing alias; display name follows the new record.
- The instrument created for the new symbol is retired: watchlist items move to the survivor
  (duplicates dropped), it becomes INACTIVE, and `instrument_redirects` points it at the survivor so
  the retired UUID still resolves.
- A `SYMBOL_CHANGED` event is recorded with `effective_at = NULL` (the true effective date is not known).
  The alias boundary uses the approval DATE as an observed boundary only.
- The search projection is rebuilt and the `build_id` changes (a manual decision is a build input).

Approve applies only to `POSSIBLE_SYMBOL_CHANGE`; other candidate types must be resolved by hand.
A reviewed candidate cannot be reviewed again. Approve is not currently written to `audit_events`
(the decision lives on the candidate, the status event and the build id).

## What reject does

Marks the candidate REJECTED and changes nothing else; both instruments stay.

## Marking an instrument delisted (or suspended / inactive)

Absence from a directory only ever makes an instrument INACTIVE (reversible). DELISTED is a person's
decision, with a reason:

```bash
trading-platform instrument-master set-status --symbol ABCD --mic XNAS --status DELISTED --reason "exchange notice 2026-09-20"
```

Use `--instrument-id` instead of `--symbol` when the symbol is ambiguous. The change is recorded as a status
event and an `instrument.lifecycle_set` audit event, and the search index is rebuilt. The instrument keeps its
UUID, aliases and watchlist entries.

## Rebuilding from stored raw files

If the database is lost or empty but `DATA_ROOT/raw/instrument_master` is intact:

```bash
trading-platform instrument-master rebuild-from-snapshots --dry-run
trading-platform instrument-master rebuild-from-snapshots
```

Each file is checked against its manifest hash first (altered or missing files are reported and skipped). The
command refuses to run when the database already has instruments or snapshots, so it can never overwrite curated
history. Manual decisions (`set-status`, approved merges) are not replayed: repeat them after a rebuild.
