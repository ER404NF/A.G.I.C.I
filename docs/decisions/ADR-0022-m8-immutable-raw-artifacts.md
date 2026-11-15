# ADR-0022 --- M8 immutable raw artifacts

Status: Accepted

Date: 2026-10-18

## Context

A parser or mapping bug is only cheap to fix if the original bytes are still there. Regulators can
revise or withdraw what they serve, and a bulk file is a snapshot that will not come back.

## Source requirements

`spec/milestones/M08.md` M8.12 (raw storage), M8.77 (reprocessing), M8.92-M8.94 (security, limits,
retention), M8.106 tests 104-106.

## Decision

1. **Bytes first, then parse.** Every payload is written to a content-addressed store before any
   parsing: path `sha256/aa/bb/<digest>.bin`, written atomically (temporary file, then rename), so a
   reader never sees a partial file and identical bytes are stored once.
2. **A record per fetch, not per content.** `raw_artifacts` has one row for each retrieval: source,
   source URL, `retrieved_at`, HTTP status, content type, SHA-256, byte length, storage path, parser
   status/version/error. The id is derived from the digest, URL and retrieval time, so re-importing
   the same file adds a fetch record and no bytes.
3. **A failed parse keeps its bytes.** The artifact is marked `FAILED` with the reason and is
   committed on purpose; a parser fix re-reads the stored file (or the same bulk archive) without
   asking the regulator again. `fundamentals status` lists failed artifacts and exits non-zero.
4. **Reads verify.** Reading an artifact re-hashes it and refuses a file that no longer matches its
   digest. A storage path that would leave the store root is refused.
5. **Limits are configurable and refusals are visible** (M8.93). Per-artifact cap: 100 MB inflated
   (the spec's figure) for archive members, 512 MiB for the store as a backstop. For ZIPs: a
   name allowlist (only `CIK##########.json` and `CIK##########-submissions-###.json`), duplicate
   names refused, encrypted and corrupt members refused, an expansion-ratio guard (200, a project
   choice) above 1 MiB, and a total cap per run (8 GiB, a project choice). Nothing is extracted to
   disk; no member name is ever used to build a path. Each refusal is logged and listed.
6. **Retention** (M8.94): raw artifacts, parsed facts, normalization runs and source metadata are
   kept. Nothing is deleted to save modest disk space.

## Alternatives considered

* Store only parsed rows. Rejected: nothing could be reprocessed or audited.
* Store per-URL "latest" and overwrite. Rejected: it loses what we knew when, which point-in-time
  work (ADR-0025) depends on.
* Extract archives to a temporary directory. Rejected: it turns member names and sizes into a
  filesystem attack surface for no benefit.

## Consequences

Disk grows with every distinct payload; `fundamentals status` reports raw bytes by source so the
growth is measured, not guessed (M8.95).

## Security/risk impact

The archive reader is the only place untrusted bytes are decompressed. Its guards and tests
(`test_archive.py`) cover a zip bomb, an oversized member, and path-like names.

## Migration/rollback

No data is migrated. Limits are arguments, so they can be raised for a deliberate full bootstrap.

## Revisit trigger

A first full-bootstrap run (the 8 GiB total will need raising and the ratio guard re-checking against
real files), PDF or HTML artifacts (the 250 MB PDF cap in M8.93 is not wired), or a retention policy
request.

## Verification sources

`spec/milestones/M08.md` M8.12, M8.77, M8.92-M8.94, M8.106;
`apps/api/tests/unit/fundamentals/test_archive.py`,
`apps/api/tests/integration/test_fundamentals_bulk_postgres.py`,
`apps/api/tests/unit/fundamentals/test_sec_foundation.py` (the raw store).
