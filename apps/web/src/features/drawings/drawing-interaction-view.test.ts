import { describe, expect, it } from 'vitest'
import type { DrawingAnchor } from './drawing.types'
import { INITIAL_STATE } from './drawing-interaction'
import { buildDraft, interactionStatus } from './drawing-interaction-view'

const anchor = (bar: number, price: string): DrawingAnchor => ({
  timeNs: BigInt(bar),
  logicalBarKey: null,
  price,
  paneRole: 'PRICE',
})

describe('buildDraft (M7.6)', () => {
  it('is nothing until there is a pointer to follow', () => {
    expect(buildDraft('TREND_LINE', [], null)).toBeNull()
  })

  it('a one-point tool previews at the pointer', () => {
    const draft = buildDraft('HORIZONTAL_LINE', [], anchor(5, '10'))!
    expect(draft.anchors).toEqual([anchor(5, '10')])
  })

  it('a two-point tool previews from its first point to the pointer', () => {
    const draft = buildDraft('TREND_LINE', [anchor(1, '10')], anchor(5, '12'))!
    expect(draft.anchors).toEqual([anchor(1, '10'), anchor(5, '12')])
  })

  it('a three-point tool repeats the pointer until its points exist, then follows it', () => {
    const early = buildDraft('FIB_EXTENSION', [anchor(1, '10')], anchor(5, '12'))!
    expect(early.anchors).toEqual([anchor(1, '10'), anchor(5, '12'), anchor(5, '12')])
    const later = buildDraft('FIB_EXTENSION', [anchor(1, '10'), anchor(5, '12')], anchor(8, '11'))!
    expect(later.anchors).toEqual([anchor(1, '10'), anchor(5, '12'), anchor(8, '11')])
  })

  it('never carries more anchors than the tool takes', () => {
    const draft = buildDraft(
      'TREND_LINE',
      [anchor(1, '1'), anchor(2, '2'), anchor(3, '3')],
      anchor(4, '4'),
    )!
    expect(draft.anchors).toHaveLength(2)
  })

  it('is a throwaway: never persistable state, drawn above everything, text tool shows a placeholder', () => {
    const draft = buildDraft('TEXT', [], anchor(1, '1'))!
    expect(draft).toMatchObject({
      id: 'draft',
      version: 0,
      text: 'Text',
      locked: false,
      hidden: false,
    })
    expect(draft.zIndex).toBe(Number.MAX_SAFE_INTEGER)
  })
})

describe('interactionStatus (M7.100)', () => {
  it('says nothing when idle', () => {
    expect(interactionStatus(INITIAL_STATE, null)).toBe('')
  })

  it('tells the user what the next click does, and how to back out', () => {
    expect(interactionStatus({ name: 'ARMED', tool: 'TREND_LINE', keepDrawing: false }, null)).toBe(
      'Trend line: click the chart to place the first of 2 points. Escape cancels.',
    )
    expect(
      interactionStatus({ name: 'ARMED', tool: 'HORIZONTAL_LINE', keepDrawing: false }, null),
    ).toBe('Horizontal line: click the chart to place it. Escape cancels.')
    expect(
      interactionStatus(
        { name: 'PLACING', tool: 'FIB_EXTENSION', placed: [anchor(1, '1')], keepDrawing: false },
        null,
      ),
    ).toBe('Trend-based Fib extension: click to place point 2 of 3. Escape cancels.')
  })

  it('describes the selected drawing, with a fallback', () => {
    const selected = { name: 'SELECTED', id: 'a', keepDrawing: false } as const
    expect(interactionStatus(selected, 'Selected Trend line. Point 1: 100.')).toBe(
      'Selected Trend line. Point 1: 100.',
    )
    expect(interactionStatus(selected, null)).toBe('Drawing selected.')
  })

  it('names text editing', () => {
    expect(interactionStatus({ name: 'EDITING_TEXT', id: 'a', keepDrawing: false }, null)).toBe(
      'Editing the drawing text.',
    )
  })
})
