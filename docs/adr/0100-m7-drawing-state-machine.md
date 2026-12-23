# ADR-0100 --- M07 drawing state machine

Status: Accepted

Date: 2026-12-06

## Context

Thirteen tools share placement, cancellation, selection, dragging and text-editing behavior. Independent per-tool click state would make cancellation and persistence inconsistent.

## Decision

All tools use one pure reducer covering idle, armed, placing, selected, object drag, handle drag and text edit states. Tool metadata supplies the required anchor count. The reducer emits effects; the React integration performs persistence and UI work.

Escape, pointer cancellation, a tool switch and an instrument switch discard or revert uncommitted work. Escape never deletes a committed drawing. One completed drag emits one persistence mutation and one undo command. Locked drawings may be selected but cannot start a drag. Keep-drawing mode only controls the post-commit state.

## Consequences and trade-offs

- Transition behavior is deterministic and can be tested without a chart or DOM.
- Side effects remain explicit and failures can roll the UI back.
- A new interaction mode must be added to the shared reducer rather than maintained privately by a tool.

## Verification

- `apps/web/src/features/drawings/drawing-interaction.ts`
- `apps/web/src/features/drawings/use-drawing-interaction.ts`
- `apps/web/src/features/drawings/drawing-core.test.ts`
- `apps/web/src/features/drawings/drawing-workflow.test.ts`

## Revisit trigger

A multi-object gesture, multi-select editing, or another interaction that cannot be expressed as one reducer transition plus explicit effects.
