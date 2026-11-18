// M7.1, M7.2, M7.6: what each tool needs. The catalog is data, so placement, validation and
// persistence all read the same rules and no tool keeps an ad hoc click counter (M7.5).
import type { DrawingAnchor, DrawingTool } from './drawing.types'

export type AxisNeed = 'TIME_AND_PRICE' | 'PRICE_ONLY' | 'TIME_ONLY'

export interface ToolDefinition {
  tool: DrawingTool
  label: string
  // How many anchors the USER places (a horizontal ray is placed with one click but is still a
  // one-anchor object whose direction is always to the right, M7.20).
  anchorCount: 1 | 2 | 3
  axes: AxisNeed
  // The M7.6 placement semantics: clicks needed to commit.
  placementPoints: 1 | 2 | 3
  supportsText: boolean
}

export const TOOL_CATALOG: Readonly<Record<DrawingTool, ToolDefinition>> = {
  TREND_LINE: {
    tool: 'TREND_LINE',
    label: 'Trend line',
    anchorCount: 2,
    axes: 'TIME_AND_PRICE',
    placementPoints: 2,
    supportsText: true,
  },
  RAY: {
    tool: 'RAY',
    label: 'Ray',
    anchorCount: 2,
    axes: 'TIME_AND_PRICE',
    placementPoints: 2,
    supportsText: false,
  },
  HORIZONTAL_RAY: {
    tool: 'HORIZONTAL_RAY',
    label: 'Horizontal ray',
    anchorCount: 1,
    axes: 'TIME_AND_PRICE',
    placementPoints: 1,
    supportsText: true,
  },
  HORIZONTAL_LINE: {
    tool: 'HORIZONTAL_LINE',
    label: 'Horizontal line',
    anchorCount: 1,
    axes: 'PRICE_ONLY',
    placementPoints: 1,
    supportsText: true,
  },
  VERTICAL_LINE: {
    tool: 'VERTICAL_LINE',
    label: 'Vertical line',
    anchorCount: 1,
    axes: 'TIME_ONLY',
    placementPoints: 1,
    supportsText: false,
  },
  RECTANGLE: {
    tool: 'RECTANGLE',
    label: 'Rectangle',
    anchorCount: 2,
    axes: 'TIME_AND_PRICE',
    placementPoints: 2,
    supportsText: true,
  },
  ARROW: {
    tool: 'ARROW',
    label: 'Arrow',
    anchorCount: 2,
    axes: 'TIME_AND_PRICE',
    placementPoints: 2,
    supportsText: true,
  },
  TEXT: {
    tool: 'TEXT',
    label: 'Text',
    anchorCount: 1,
    axes: 'TIME_AND_PRICE',
    placementPoints: 1,
    supportsText: true,
  },
  PRICE_RANGE: {
    tool: 'PRICE_RANGE',
    label: 'Price range',
    anchorCount: 2,
    axes: 'TIME_AND_PRICE',
    placementPoints: 2,
    supportsText: false,
  },
  DATE_RANGE: {
    tool: 'DATE_RANGE',
    label: 'Date range',
    anchorCount: 2,
    axes: 'TIME_AND_PRICE',
    placementPoints: 2,
    supportsText: false,
  },
  DATE_PRICE_RANGE: {
    tool: 'DATE_PRICE_RANGE',
    label: 'Date and price range',
    anchorCount: 2,
    axes: 'TIME_AND_PRICE',
    placementPoints: 2,
    supportsText: false,
  },
  FIB_RETRACEMENT: {
    tool: 'FIB_RETRACEMENT',
    label: 'Fib retracement',
    anchorCount: 2,
    axes: 'TIME_AND_PRICE',
    placementPoints: 2,
    supportsText: false,
  },
  FIB_EXTENSION: {
    tool: 'FIB_EXTENSION',
    label: 'Trend-based Fib extension',
    anchorCount: 3,
    axes: 'TIME_AND_PRICE',
    placementPoints: 3,
    supportsText: false,
  },
}

const DECIMAL = /^-?\d+(\.\d+)?$/

export function anchorProblem(tool: DrawingTool, anchor: DrawingAnchor): string | null {
  const needs = TOOL_CATALOG[tool].axes
  if (needs !== 'PRICE_ONLY' && anchor.timeNs === null) return 'the anchor needs a time'
  if (needs !== 'TIME_ONLY' && anchor.price === null) return 'the anchor needs a price'
  if (anchor.price !== null && !DECIMAL.test(anchor.price)) return 'the price is not a decimal'
  if (anchor.timeNs !== null && anchor.timeNs < 0n) return 'the time is before the epoch'
  return null
}

// Returns the first problem with an anchor list for a tool, or null. A zero-length ray or line
// (both anchors identical) is invalid: its direction is undefined (M7.19).
export function validateAnchors(
  tool: DrawingTool,
  anchors: readonly DrawingAnchor[],
): string | null {
  const definition = TOOL_CATALOG[tool]
  if (anchors.length !== definition.anchorCount) {
    return `${definition.label} needs ${definition.anchorCount} anchor(s), got ${anchors.length}`
  }
  for (const anchor of anchors) {
    const problem = anchorProblem(tool, anchor)
    if (problem !== null) return problem
  }
  if (
    (tool === 'RAY' || tool === 'TREND_LINE' || tool === 'ARROW') &&
    anchors[0]!.timeNs === anchors[1]!.timeNs &&
    anchors[0]!.price === anchors[1]!.price
  ) {
    return 'the two anchors are identical'
  }
  return null
}
