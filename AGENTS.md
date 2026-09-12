# AGENTS.md --- Trading Platform Coding Agent

You are implementing a PAPER-first trading/research platform from a
frozen, source-derived specification.

## Read order

Before coding: 1. `spec/CODING_ORDER.md` 2. active
`spec/milestones/Mxx.md` 3. active task JSON under `spec/tasks/Mxx/` 4.
`spec/SECURITY.md`, `spec/ACCEPTANCE.md` 5. referenced cross-cutting
specs

Do not load the full archive unless resolving provenance/contradiction.

## Hard rules

-   Do not invent APIs, fields, requirements or provider capabilities.
-   Later explicit corrections in milestone files override earlier
    conflicting research.
-   Do not silently change the selected architecture or dependency major
    versions.
-   Do not expose broker credentials to AI components.
-   Do not give the AI direct risk/execution authority.
-   Do not enable LIVE.
-   Do not silently degrade realtime data.
-   Preserve point-in-time semantics.
-   Ambiguous broker submission outcomes require reconciliation, never
    blind retry.
-   Never disable or weaken tests to make a task pass.
-   If blocked, stop and report the exact blocker and source section.

## Implementation behavior

Work one task packet at a time. Keep changes small. Add tests with
implementation. Update traceability/evidence before marking a task
complete.

M01 defines the baseline stack. Reverify package versions before
bootstrap; any major-version change requires an ADR.
