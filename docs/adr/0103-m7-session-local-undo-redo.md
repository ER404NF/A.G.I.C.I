# ADR-0103 --- M07 session-local undo and redo

Status: Accepted

Date: 2026-12-06

## Context

Undo must cover user gestures without turning local history into a second durable source of truth or overwriting remote edits.

## Decision

Keep a bounded, session-local history of at most 100 commands. One user gesture is one command containing complete before/after drawing snapshots; multi-object reorder is one command. Undo and redo perform normal version-checked server mutations. History is not persisted across reloads or synchronized between tabs.

A new gesture clears the redo branch. A remote change, conflict or failed save invalidates commands touching that drawing. When create/delete undo recreates a drawing under a new server id, both stacks remap every command for the logical object.

## Consequences and trade-offs

- Undo follows the same authorization, validation and optimistic-version rules as direct edits.
- A reload intentionally clears history, and another tab's edit may shorten the local history.
- Complete snapshots consume more memory than deltas but make apply/revert symmetrical and bounded.

## Verification

- `apps/web/src/features/drawings/drawing-history.ts`
- `apps/web/src/features/drawings/drawing-history.test.ts`
- `apps/web/src/features/drawings/components/drawing-layer.test.tsx`

## Revisit trigger

Durable history, shared collaborative undo, multi-select commands beyond the current snapshot model, or a changed 100-command product limit.
