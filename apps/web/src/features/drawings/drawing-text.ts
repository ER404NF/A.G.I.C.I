// M7.67, M7.101, M7.102: text bounds, the accessible summary and text safety. Measured pixel width is
// NEVER persisted; only the text, font style and alignment are. Metrics come from the canvas at
// render time and are passed in.
import type { Drawing, Point, Rect } from './drawing.types'
import { TOOL_CATALOG } from './drawing-tools'

// M7.102: the one text limit. The server stores up to the same number (`MAX_TEXT_CHARS` in
// drawings/validation.py) and a contract test compares the two, so the editor input, the sanitizer and
// the import check never accept text the server refuses.
export const MAX_TEXT_CHARS = 4000

export type TextAlign = 'left' | 'center' | 'right'

export interface TextMetrics {
  width: number
  height: number
}

export const TEXT_HIT_PADDING = 4

// The rectangle a text drawing occupies for hit testing: the measured box plus padding, placed so
// the anchor is the left, centre or right edge of the text (M7.67).
export function textRect(
  anchor: Point,
  metrics: TextMetrics,
  align: TextAlign,
  padding = TEXT_HIT_PADDING,
): Rect {
  const left =
    align === 'left'
      ? anchor.x
      : align === 'center'
        ? anchor.x - metrics.width / 2
        : anchor.x - metrics.width
  return {
    left: left - padding,
    right: left + metrics.width + padding,
    top: anchor.y - metrics.height / 2 - padding,
    bottom: anchor.y + metrics.height / 2 + padding,
  }
}

export function hitTextRect(point: Point, rect: Rect): boolean {
  return (
    point.x >= rect.left && point.x <= rect.right && point.y >= rect.top && point.y <= rect.bottom
  )
}

// Canvas fillText draws control characters as nothing or as boxes: strip them, keep newline and tab,
// and cap the length. Returns the safe text and whether anything was removed or cut.
export function sanitizeText(raw: string): { text: string; changed: boolean } {
  const stripped = Array.from(raw)
    .filter((char) => {
      const code = char.charCodeAt(0)
      return code >= 32 ? code !== 127 : code === 9 || code === 10 || code === 13
    })
    .join('')
  const capped = stripped.length > MAX_TEXT_CHARS ? stripped.slice(0, MAX_TEXT_CHARS) : stripped
  return { text: capped, changed: capped !== raw }
}

export interface SummaryOptions {
  formatTime: (timeNs: bigint) => string
  formatPrice: (price: string) => string
  visibleLevels?: number // Fibonacci tools
  // false for an entry in a LIST of drawings: it describes the drawing without claiming it is selected
  selected?: boolean
}

// M7.101: the off-canvas description of the selected drawing. It is plain text so React escapes it.
export function describeDrawing(drawing: Drawing, options: SummaryOptions): string {
  const definition = TOOL_CATALOG[drawing.tool]
  const lines = [
    options.selected === false ? `${definition.label}.` : `Selected ${definition.label}.`,
  ]
  drawing.anchors.forEach((anchor, index) => {
    const parts: string[] = []
    if (anchor.timeNs !== null) parts.push(options.formatTime(anchor.timeNs))
    if (anchor.price !== null) parts.push(options.formatPrice(anchor.price))
    if (parts.length > 0) lines.push(`Point ${index + 1}: ${parts.join(', ')}.`)
  })
  if (options.visibleLevels !== undefined) {
    lines.push(`${options.visibleLevels} visible level${options.visibleLevels === 1 ? '' : 's'}.`)
  }
  if (drawing.text !== null && drawing.text !== '') lines.push(`Text: ${drawing.text}.`)
  if (drawing.locked) lines.push('Locked.')
  if (drawing.hidden) lines.push('Hidden.')
  return lines.join(' ')
}
