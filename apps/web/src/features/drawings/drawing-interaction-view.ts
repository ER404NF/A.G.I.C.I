// M7.5-M7.8, M7.100-M7.102: what the interaction state MEANS to the person using it. The draft is the
// shape shown under the pointer while a drawing is being placed; the status sentence is what a
// screen reader announces (a polite live region, one short sentence per step, never a flood).
import type { Drawing, DrawingAnchor, DrawingTool } from './drawing.types'
import type { InteractionState } from './drawing-interaction'
import { TOOL_CATALOG } from './drawing-tools'

// The preview: the points already placed plus one following the pointer. A tool that needs more
// anchors than exist yet repeats the pointer position so the shape is always well formed (a Fib
// extension shows as a line until its third point). Null until there is a pointer to follow.
export function buildDraft(
  tool: DrawingTool,
  placed: readonly DrawingAnchor[],
  hover: DrawingAnchor | null,
): Drawing | null {
  if (hover === null) return null
  const needed = TOOL_CATALOG[tool].anchorCount
  const anchors = [...placed, hover]
  while (anchors.length < needed) anchors.push(hover)
  return {
    id: 'draft',
    tool,
    anchors: anchors.slice(0, needed),
    style: {},
    locked: false,
    hidden: false,
    visibleTimeframes: null,
    zIndex: Number.MAX_SAFE_INTEGER,
    text: tool === 'TEXT' ? 'Text' : null,
    version: 0,
  }
}

export function interactionStatus(state: InteractionState, selectedSummary: string | null): string {
  switch (state.name) {
    case 'ARMED': {
      const { label, placementPoints } = TOOL_CATALOG[state.tool]
      return placementPoints === 1
        ? `${label}: click the chart to place it. Escape cancels.`
        : `${label}: click the chart to place the first of ${placementPoints} points. Escape cancels.`
    }
    case 'PLACING': {
      const { label, placementPoints } = TOOL_CATALOG[state.tool]
      return `${label}: click to place point ${state.placed.length + 1} of ${placementPoints}. Escape cancels.`
    }
    case 'SELECTED':
    case 'DRAGGING_OBJECT':
    case 'DRAGGING_HANDLE':
      return selectedSummary ?? 'Drawing selected.'
    case 'EDITING_TEXT':
      return 'Editing the drawing text.'
    case 'IDLE':
      return ''
  }
}
