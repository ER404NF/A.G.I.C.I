# TRACEABILITY

**Status:** milestone-level extraction traceability complete; atomic
requirement IDs remain an implementation-preparation refinement.

Every milestone file records its exact source-line range in
`EXTRACTION_MANIFEST.json`.

Required eventual chain:

``` text
source requirement
→ stable requirement/invariant/contract ID
→ implementation task
→ automated/manual test
→ acceptance evidence
```

Namespaces:

``` text
REQ-* requirement
INV-* invariant
CTR-* contract/schema/event
TST-* test
ACC-* acceptance criterion
SRC-* external source
ADR-* architecture decision
BLK-* blocker
```

Later explicit correction blocks are attached to affected milestone
files rather than silently editing the historical source text.
