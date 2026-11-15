# ADR-0047 --- M9 point-in-time export

Status: Accepted

Date: 2026-10-19

## Context

M9.42 step 39 is "add point-in-time export"; M9.14 makes look-ahead a hard failure ("FAIL DATASET
BUILD"): no input to a decision made at time T may have been available after T. The point-in-time reads
(ADR-0029, ADR-0033, ADR-0035) and the replay stream (ADR-0039) already answer "what did this system
know at T" one request at a time. A research job needs the whole answer as files it can read offline,
identify by a hash and rerun, without being able to see the future.

## Source requirements

`spec/milestones/M09.md` M9.14, M9.18, M9.28, M9.42 step 39-40.

## Decision

1. **A directory of JSON lines and a manifest** (`news/pit_export.py`; contract `agici.news-pit/1`):
   * `items.jsonl`: every item first seen by `as_of`, with its source, authority class, the publisher's
     claimed time and how far it can be trusted, and the version that stood at `as_of` (title, summary,
     status, revision number, number of versions);
   * `revisions.jsonl`: every version observed by `as_of` (status, basis, note, content hash), so a
     correction or retraction keeps the moment it became available and the original claim stays;
   * `events.jsonl`: the replay stream up to `as_of` (an event becoming known, its item changing, a link
     added or retracted), each entry at the moment it happened;
   * `event_items.jsonl`: which items an event holds and which is primary;
   * `scheduled.jsonl`: every calendar revision recorded by `as_of`;
   * `manifest.json`: the contract, `as_of`, the taxonomy and resolver versions, the files with their
     SHA-256 and record counts, one hash for the dataset, what is excluded, and the look-ahead check.
2. **Every record carries `available_at`**, the moment this system could first have used it, and nothing
   with an `available_at` after `as_of` is written. The bound is inclusive (a record first seen at exactly
   `as_of` is in). The writer then asserts it again over everything it wrote (`assert_no_lookahead`); a
   violation raises, and the half-written directory is removed.
3. **Item-level text is the version as of `as_of`**, taken from the revisions, not from the item's present
   row; an item corrected later shows its original text and `ACTIVE` in an earlier export. A link retracted
   or a calendar revised after `as_of` is not read back into it.
4. **Held to the point-in-time reads.** A test compares the export with `GET /news?as_of=` and
   `GET /events?as_of=` at five moments (titles, statuses, the sets of items and events) and checks that
   a later export only adds to the records of an earlier one (revisions, events, event items and calendar
   revisions are a prefix of the later file).
5. **Deterministic.** Records are sorted by availability and then by id; JSON is compact, key-sorted and
   ASCII; times are UTC. The same database and `as_of` give the same bytes, so `dataset_sha256` (the file
   names with their hashes) identifies the data; it does not include the moment asked, so two moments with
   nothing between them give one hash and different `as_of`. Reading in pages (a test with a page of two
   and seven items first seen in the same instant) gives the same bytes as reading in large ones.
6. **Not exported:** raw payload bytes (ADR-0032: only the headline, snippet, link and fingerprint are
   kept), anything first seen after `as_of`, and the present state of anything that changed after it.
   Availability is `LIVE` for everything; a dataset must say `RECONSTRUCTED` if any record is (M9.14), and
   there is not yet an import path that produces one.
7. **An export is never overwritten.** The target must be missing or an empty directory. A failed export
   leaves nothing. `news export-verify DIR` rechecks a directory: the manifest and its contract, every
   file's hash and record count, no file the manifest does not list, `available_at` readable and in order,
   nothing later than `as_of` (so a forged dataset that was resealed with a future record still fails),
   and the dataset hash.
8. **Commands:** `news export [--as-of ISO] --out DIR` (the default moment is now; a time with no zone is
   refused) and `news export-verify DIR`. Both support the global `--json`.

## Alternatives considered

* Parquet or DuckDB files. Deferred: JSON lines are readable by anything and diffable; the volume of news
  does not need a columnar format yet, and the contract version lets one be added.
* An API route that streams the dataset. Not built: the dataset is large, the owner runs the command, and
  a route would need its own authorization and size limits.
* A window (`--from`). Not built: a window of "first known" mixes with later updates to earlier items and
  would need its own rules; an export from the beginning is unambiguous.
* Exporting the current rows and filtering. Rejected: the item row holds today's text and status.
* Including raw payloads. Rejected: copyright policy.

## Consequences

A research job can pin a dataset by `dataset_sha256`, rebuild it and verify it, and cannot be handed a
record from after its decision time without the writer, then the verifier, failing it. The export reads
the whole history up to `as_of`: it grows with the database, and it is a command, not a request.

## Security/risk impact

Read-only against the database; writes only into the directory it was given, which must be empty. No
network, no credential, no provider. The files carry what the News page already shows (headlines,
snippets, links, ids), and the manifest says nothing about the machine.

## Migration/rollback

No schema change. Remove the module and the two commands.

## Revisit trigger

A reconstructed (imported) history, which must be labelled `RECONSTRUCTED` per record and in the
manifest; macro release values and event merges (they must enter the export with their own
availability); a columnar format; a size at which an export should be incremental; a consumer that needs
text-derived links separated from exact ones.

## Verification sources

`spec/milestones/M09.md` M9.14, M9.18, M9.28, M9.42 step 39;
`tests/integration/test_news_export_postgres.py` (what is in it at each moment, versions as of, every
record's availability, the inclusive bound, only additions, agreement with the APIs, no payload bytes,
determinism, an empty database, a directory in the way, a record from the future, small pages, the
manifest, the primary flag, the verifier's findings, the commands) and
`tests/unit/news/test_pit_export_format.py`.
