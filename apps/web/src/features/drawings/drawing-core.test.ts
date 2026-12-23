import { describe, expect, it } from 'vitest'
import type { DrawingAnchor } from './drawing.types'
import {
  arrowheadWings,
  clipHorizontal,
  clipHorizontalRay,
  clipLine,
  clipRay,
  clipSegment,
  clipVertical,
  constrainAngle,
  constrainSquare,
  distance,
  distanceToRay,
  distanceToSegment,
  handleRadiusPx,
  hitBounds,
  hitTest,
  intersectRects,
  isVisibleIn,
  normalizeRect,
  tolerancePx,
  topmostHit,
  type Geometry,
  type HitCandidate,
} from './drawing-geometry'
import {
  INITIAL_STATE,
  reduce,
  type InteractionEvent,
  type InteractionState,
} from './drawing-interaction'
import { TOOL_CATALOG, validateAnchors } from './drawing-tools'
import { DRAWING_TOOLS } from './drawing.types'

const PANE = { left: 0, top: 0, right: 800, bottom: 400 }
const anchor = (timeNs: number | null, price: string | null): DrawingAnchor => ({
  timeNs: timeNs === null ? null : BigInt(timeNs),
  logicalBarKey: null,
  price,
  paneRole: 'PRICE',
})

describe('tool catalog and anchor validation (M7.1, M7.2, M7.6)', () => {
  it('has all 13 v1 tools with the M7.6 placement counts', () => {
    expect(DRAWING_TOOLS).toHaveLength(13)
    const points = (tools: string[]) =>
      tools.map((t) => TOOL_CATALOG[t as keyof typeof TOOL_CATALOG].placementPoints)
    expect(points(['HORIZONTAL_LINE', 'VERTICAL_LINE', 'TEXT'])).toEqual([1, 1, 1])
    expect(
      points([
        'TREND_LINE',
        'RAY',
        'RECTANGLE',
        'ARROW',
        'PRICE_RANGE',
        'DATE_RANGE',
        'DATE_PRICE_RANGE',
        'FIB_RETRACEMENT',
      ]),
    ).toEqual(Array(8).fill(2))
    expect(points(['FIB_EXTENSION'])).toEqual([3])
  })

  it('a horizontal line needs only a price and a vertical line only a time', () => {
    expect(validateAnchors('HORIZONTAL_LINE', [anchor(null, '10.5')])).toBeNull()
    expect(validateAnchors('HORIZONTAL_LINE', [anchor(null, null)])).toMatch(/price/)
    expect(validateAnchors('VERTICAL_LINE', [anchor(5, null)])).toBeNull()
    expect(validateAnchors('VERTICAL_LINE', [anchor(null, null)])).toMatch(/time/)
    expect(validateAnchors('TEXT', [anchor(5, null)])).toMatch(/price/)
  })

  it('checks the anchor count, exact decimal prices and zero-length lines', () => {
    expect(validateAnchors('TREND_LINE', [anchor(1, '1')])).toMatch(/needs 2/)
    expect(validateAnchors('FIB_EXTENSION', [anchor(1, '1'), anchor(2, '2')])).toMatch(/needs 3/)
    expect(validateAnchors('TREND_LINE', [anchor(1, 'x'), anchor(2, '2')])).toMatch(/decimal/)
    expect(validateAnchors('RAY', [anchor(1, '1'), anchor(1, '1')])).toMatch(/identical/)
    expect(validateAnchors('TREND_LINE', [anchor(1, '1'), anchor(2, '1')])).toBeNull()
    expect(validateAnchors('RECTANGLE', [anchor(1, '1'), anchor(1, '1')])).toBeNull() // a flat rectangle is legal
  })
})

function run(events: InteractionEvent[], from: InteractionState = INITIAL_STATE) {
  let state = from
  const effects = []
  for (const event of events) {
    const next = reduce(state, event)
    state = next.state
    effects.push(...next.effects)
  }
  return { state, effects }
}

describe('interaction state machine (M7.5-M7.8, M7.15-M7.16)', () => {
  it('places a two-point tool with two clicks and commits one drawing', () => {
    const a = anchor(1, '10')
    const b = anchor(2, '12')
    const { state, effects } = run([
      { type: 'ARM', tool: 'TREND_LINE' },
      { type: 'PLACE', anchor: a },
      { type: 'PLACE', anchor: b },
    ])
    expect(state).toMatchObject({ name: 'IDLE' })
    expect(effects).toEqual([{ type: 'COMMIT_DRAWING', tool: 'TREND_LINE', anchors: [a, b] }])
  })

  it('a one-point tool commits on the first click and a Fib extension needs three', () => {
    expect(
      run([
        { type: 'ARM', tool: 'HORIZONTAL_LINE' },
        { type: 'PLACE', anchor: anchor(null, '5') },
      ]).effects,
    ).toHaveLength(1)
    const partial = run([
      { type: 'ARM', tool: 'FIB_EXTENSION' },
      { type: 'PLACE', anchor: anchor(1, '1') },
      { type: 'PLACE', anchor: anchor(2, '2') },
    ])
    expect(partial.state).toMatchObject({ name: 'PLACING' })
    expect(partial.effects).toEqual([])
    const full = run([{ type: 'PLACE', anchor: anchor(3, '3') }], partial.state)
    expect(full.effects[0]).toMatchObject({ type: 'COMMIT_DRAWING', tool: 'FIB_EXTENSION' })
  })

  it('Escape, a tool switch and an instrument switch discard a draft but never a committed drawing', () => {
    const drafting: InteractionEvent[] = [
      { type: 'ARM', tool: 'RAY' },
      { type: 'PLACE', anchor: anchor(1, '1') },
    ]
    for (const abandon of [
      { type: 'ESCAPE' },
      { type: 'TOOL_SWITCH', tool: 'RECTANGLE' },
      { type: 'INSTRUMENT_SWITCH' },
    ] as InteractionEvent[]) {
      expect(run([...drafting, abandon]).effects).toEqual([{ type: 'DISCARD_DRAFT' }])
    }
    const selected = run([{ type: 'SELECT', id: 'd1' }, { type: 'ESCAPE' }])
    expect(selected.effects).toEqual([]) // Escape deselects, it never deletes
    expect(selected.state).toMatchObject({ name: 'IDLE' })
  })

  it('keep-drawing leaves the same tool armed after a commit', () => {
    const { state } = run([
      { type: 'SET_KEEP_DRAWING', value: true },
      { type: 'ARM', tool: 'HORIZONTAL_LINE' },
      { type: 'PLACE', anchor: anchor(null, '5') },
    ])
    expect(state).toMatchObject({ name: 'ARMED', tool: 'HORIZONTAL_LINE', keepDrawing: true })
  })

  it('one drag is exactly one commit with the original anchors, and pointercancel reverts', () => {
    const start = [anchor(1, '1'), anchor(2, '2')]
    const dragged = run([
      { type: 'SELECT', id: 'd1' },
      { type: 'DRAG_OBJECT_START', id: 'd1', anchors: start, locked: false },
    ])
    expect(dragged.state).toMatchObject({ name: 'DRAGGING_OBJECT' })
    const done = run([{ type: 'DRAG_END' }], dragged.state)
    expect(done.effects).toEqual([{ type: 'COMMIT_DRAG', id: 'd1', from: start }])
    const cancelled = run([{ type: 'POINTER_CANCEL' }], dragged.state)
    expect(cancelled.effects).toEqual([{ type: 'REVERT_DRAG', id: 'd1', to: start }])
    expect(cancelled.state).toMatchObject({ name: 'SELECTED', id: 'd1' })
    const escaped = run([{ type: 'ESCAPE' }], dragged.state)
    expect(escaped.effects).toEqual([{ type: 'REVERT_DRAG', id: 'd1', to: start }])
  })

  it('a locked object can be selected but never dragged', () => {
    const { state, effects } = run([
      { type: 'DRAG_HANDLE_START', id: 'd1', handle: 0, anchors: [anchor(1, '1')], locked: true },
    ])
    expect(state).toMatchObject({ name: 'SELECTED', id: 'd1' })
    expect(effects).toEqual([])
  })

  it('a handle drag remembers which handle, text editing and delete behave', () => {
    const handle = run([
      { type: 'DRAG_HANDLE_START', id: 'd1', handle: 1, anchors: [], locked: false },
    ])
    expect(handle.state).toMatchObject({ name: 'DRAGGING_HANDLE', handle: 1 })
    expect(run([{ type: 'EDIT_TEXT', id: 't1' }, { type: 'EDIT_TEXT_DONE' }]).state).toMatchObject({
      name: 'SELECTED',
      id: 't1',
    })
    expect(run([{ type: 'SELECT', id: 'd1' }, { type: 'DELETE' }]).effects).toEqual([
      { type: 'DELETE_DRAWING', id: 'd1' },
    ])
    expect(run([{ type: 'DELETE' }]).effects).toEqual([]) // nothing selected: nothing deleted
  })

  it('a PLACE with nothing armed is ignored', () => {
    const { state, effects } = run([{ type: 'PLACE', anchor: anchor(1, '1') }])
    expect(state).toEqual(INITIAL_STATE)
    expect(effects).toEqual([])
  })
})

describe('clipping (M7.63-M7.65)', () => {
  it('keeps a segment inside, cuts one that crosses, drops one outside', () => {
    expect(clipSegment({ x: 10, y: 10 }, { x: 100, y: 50 }, PANE)).toEqual([
      { x: 10, y: 10 },
      { x: 100, y: 50 },
    ])
    const cut = clipSegment({ x: -100, y: 200 }, { x: 900, y: 200 }, PANE)
    expect(cut).toEqual([
      { x: 0, y: 200 },
      { x: 800, y: 200 },
    ])
    expect(clipSegment({ x: -50, y: -50 }, { x: -10, y: -10 }, PANE)).toBeNull()
  })

  it('handles a diagonal through a corner and boundary contact', () => {
    const diagonal = clipSegment({ x: -100, y: -100 }, { x: 600, y: 600 }, PANE)
    expect(diagonal).toEqual([
      { x: 0, y: 0 },
      { x: 400, y: 400 },
    ]) // enters at the corner, leaves through the bottom edge
    expect(clipSegment({ x: 0, y: 0 }, { x: 0, y: 400 }, PANE)).toEqual([
      { x: 0, y: 0 },
      { x: 0, y: 400 },
    ])
  })

  it('a ray reaches the right, left, up and down boundaries', () => {
    expect(clipRay({ x: 100, y: 100 }, { x: 200, y: 100 }, PANE)).toEqual([
      { x: 100, y: 100 },
      { x: 800, y: 100 },
    ])
    expect(clipRay({ x: 100, y: 100 }, { x: 0, y: 100 }, PANE)).toEqual([
      { x: 100, y: 100 },
      { x: 0, y: 100 },
    ])
    expect(clipRay({ x: 100, y: 100 }, { x: 100, y: 0 }, PANE)).toEqual([
      { x: 100, y: 100 },
      { x: 100, y: 0 },
    ])
    expect(clipRay({ x: 100, y: 100 }, { x: 100, y: 200 }, PANE)).toEqual([
      { x: 100, y: 100 },
      { x: 100, y: 400 },
    ])
  })

  it('a ray starting off-screen still draws its visible part; one pointing away does not', () => {
    const visible = clipRay({ x: -200, y: 100 }, { x: -100, y: 100 }, PANE)
    expect(visible).toEqual([
      { x: 0, y: 100 },
      { x: 800, y: 100 },
    ])
    expect(clipRay({ x: 900, y: 100 }, { x: 1000, y: 100 }, PANE)).toBeNull()
  })

  it('rejects a zero-length ray or line', () => {
    expect(clipRay({ x: 5, y: 5 }, { x: 5, y: 5 }, PANE)).toBeNull()
    expect(clipLine({ x: 5, y: 5 }, { x: 5, y: 5 }, PANE)).toBeNull()
  })

  it('an infinite line extends both ways', () => {
    expect(clipLine({ x: 100, y: 100 }, { x: 200, y: 100 }, PANE)).toEqual([
      { x: 0, y: 100 },
      { x: 800, y: 100 },
    ])
  })

  it('horizontal and vertical lines span the whole pane, a horizontal ray only to the right', () => {
    expect(clipHorizontal(150, PANE)).toEqual([
      { x: 0, y: 150 },
      { x: 800, y: 150 },
    ])
    expect(clipVertical(300, PANE)).toEqual([
      { x: 300, y: 0 },
      { x: 300, y: 400 },
    ])
    expect(clipHorizontal(-5, PANE)).toBeNull()
    expect(clipVertical(801, PANE)).toBeNull()
    expect(clipHorizontalRay({ x: 100, y: 50 }, PANE)).toEqual([
      { x: 100, y: 50 },
      { x: 800, y: 50 },
    ])
    expect(clipHorizontalRay({ x: -50, y: 50 }, PANE)?.[0]).toEqual({ x: 0, y: 50 })
    expect(clipHorizontalRay({ x: 900, y: 50 }, PANE)).toBeNull()
  })

  it('intersects rectangles', () => {
    expect(intersectRects(PANE, { left: 700, top: 300, right: 900, bottom: 500 })).toEqual({
      left: 700,
      top: 300,
      right: 800,
      bottom: 400,
    })
    expect(intersectRects(PANE, { left: 900, top: 0, right: 950, bottom: 10 })).toBeNull()
  })
})

describe('rectangle and constraints (M7.18, M7.23)', () => {
  it('normalises a rectangle drawn in every drag direction', () => {
    const expected = { left: 10, top: 20, right: 110, bottom: 70 }
    for (const [a, b] of [
      [
        { x: 10, y: 20 },
        { x: 110, y: 70 },
      ],
      [
        { x: 110, y: 70 },
        { x: 10, y: 20 },
      ],
      [
        { x: 110, y: 20 },
        { x: 10, y: 70 },
      ],
      [
        { x: 10, y: 70 },
        { x: 110, y: 20 },
      ],
    ] as const) {
      expect(normalizeRect(a, b)).toEqual(expected)
    }
  })

  it('Shift makes a square in the pointer quadrant', () => {
    expect(constrainSquare({ x: 100, y: 100 }, { x: 150, y: 120 })).toEqual({ x: 150, y: 150 })
    expect(constrainSquare({ x: 100, y: 100 }, { x: 60, y: 130 })).toEqual({ x: 60, y: 140 })
    expect(constrainSquare({ x: 100, y: 100 }, { x: 100, y: 100 })).toEqual({ x: 100, y: 100 })
  })

  it('Shift snaps a line to 0, 45 or 90 degrees keeping its length', () => {
    const horizontal = constrainAngle({ x: 0, y: 0 }, { x: 100, y: 10 })
    expect(horizontal.y).toBeCloseTo(0, 9)
    expect(horizontal.x).toBeCloseTo(Math.hypot(100, 10), 9)
    const diagonal = constrainAngle({ x: 0, y: 0 }, { x: 100, y: 90 })
    expect(diagonal.x).toBeCloseTo(diagonal.y, 9)
    const vertical = constrainAngle({ x: 0, y: 0 }, { x: 6, y: -100 })
    expect(vertical.x).toBeCloseTo(0, 9)
    expect(vertical.y).toBeLessThan(0)
    const backwards = constrainAngle({ x: 0, y: 0 }, { x: -100, y: 4 })
    expect(backwards.x).toBeLessThan(0)
    expect(backwards.y).toBeCloseTo(0, 9)
    expect(constrainAngle({ x: 5, y: 5 }, { x: 5, y: 5 })).toEqual({ x: 5, y: 5 })
  })
})

describe('arrowhead (M7.66)', () => {
  it('has a constant screen size however long the arrow is', () => {
    for (const length of [20, 200, 5000]) {
      const wings = arrowheadWings({ x: length, y: 0 }, { x: 0, y: 0 })!
      for (const wing of wings) expect(distance(wing, { x: length, y: 0 })).toBeCloseTo(10, 9)
    }
  })

  it('points back along the shaft and is undefined for a zero-length arrow', () => {
    const [w1, w2] = arrowheadWings({ x: 100, y: 0 }, { x: 0, y: 0 })!
    expect(w1.x).toBeLessThan(100)
    expect(w2.x).toBeLessThan(100)
    expect(w1.y).toBeCloseTo(-w2.y, 9)
    expect(arrowheadWings({ x: 1, y: 1 }, { x: 1, y: 1 })).toBeNull()
  })
})

describe('hit testing (M7.10-M7.12, M7.78)', () => {
  const segment: Geometry = { kind: 'SEGMENT', a: { x: 100, y: 100 }, b: { x: 300, y: 100 } }

  it('uses CSS-pixel tolerances by pointer type', () => {
    expect([tolerancePx('mouse'), tolerancePx('pen'), tolerancePx('touch')]).toEqual([6, 8, 14])
    expect(handleRadiusPx('touch') * 2).toBeGreaterThanOrEqual(20) // a 20 px interactive target
  })

  it('hits a line at its centre and inside the tolerance, and misses outside it', () => {
    expect(hitTest(segment, { x: 200, y: 100 }, 'mouse', false)).toEqual({ kind: 'BODY' })
    expect(hitTest(segment, { x: 200, y: 106 }, 'mouse', false)).toEqual({ kind: 'BODY' })
    expect(hitTest(segment, { x: 200, y: 107 }, 'mouse', false)).toEqual({ kind: 'NONE' })
    expect(hitTest(segment, { x: 200, y: 112 }, 'touch', false)).toEqual({ kind: 'BODY' }) // touch is more forgiving
    expect(hitTest(segment, { x: 320, y: 100 }, 'mouse', false)).toEqual({ kind: 'NONE' }) // beyond the end
  })

  it('a selected drawing gives its handle precedence over its body', () => {
    expect(hitTest(segment, { x: 102, y: 100 }, 'mouse', true)).toEqual({
      kind: 'HANDLE',
      index: 0,
    })
    expect(hitTest(segment, { x: 298, y: 101 }, 'mouse', true)).toEqual({
      kind: 'HANDLE',
      index: 1,
    })
    expect(hitTest(segment, { x: 102, y: 100 }, 'mouse', false)).toEqual({ kind: 'BODY' }) // no handles unselected
  })

  it('tests rays, whole-pane lines, rectangles and text', () => {
    expect(
      hitTest(
        { kind: 'RAY', a: { x: 0, y: 0 }, b: { x: 10, y: 0 } },
        { x: 500, y: 3 },
        'mouse',
        false,
      ),
    ).toEqual({ kind: 'BODY' })
    expect(
      hitTest(
        { kind: 'RAY', a: { x: 100, y: 0 }, b: { x: 200, y: 0 } },
        { x: 50, y: 0 },
        'mouse',
        false,
      ),
    ).toEqual({ kind: 'NONE' }) // behind the origin
    expect(hitTest({ kind: 'HLINE', y: 50 }, { x: 700, y: 53 }, 'mouse', false)).toEqual({
      kind: 'BODY',
    })
    expect(hitTest({ kind: 'VLINE', x: 50 }, { x: 60, y: 300 }, 'mouse', false)).toEqual({
      kind: 'NONE',
    })
    expect(
      hitTest({ kind: 'HRAY', origin: { x: 100, y: 50 } }, { x: 400, y: 50 }, 'mouse', false),
    ).toEqual({ kind: 'BODY' })
    expect(
      hitTest({ kind: 'HRAY', origin: { x: 100, y: 50 } }, { x: 60, y: 50 }, 'mouse', false),
    ).toEqual({ kind: 'NONE' })
    const outline: Geometry = {
      kind: 'RECT',
      a: { x: 100, y: 100 },
      b: { x: 200, y: 200 },
      filled: false,
    }
    expect(hitTest(outline, { x: 150, y: 101 }, 'mouse', false)).toEqual({ kind: 'BODY' })
    expect(hitTest(outline, { x: 150, y: 150 }, 'mouse', false)).toEqual({ kind: 'NONE' }) // hollow interior
    expect(hitTest({ ...outline, filled: true }, { x: 150, y: 150 }, 'mouse', false)).toEqual({
      kind: 'BODY',
    })
    const text: Geometry = { kind: 'TEXT', box: { left: 10, top: 10, right: 60, bottom: 24 } }
    expect(hitTest(text, { x: 63, y: 12 }, 'mouse', false)).toEqual({ kind: 'LABEL' }) // padding
    expect(hitTest(text, { x: 90, y: 12 }, 'mouse', false)).toEqual({ kind: 'NONE' })
  })

  it('measures distances to segments and rays correctly', () => {
    expect(distanceToSegment({ x: 5, y: 3 }, { x: 0, y: 0 }, { x: 10, y: 0 })).toBe(3)
    expect(distanceToSegment({ x: 15, y: 0 }, { x: 0, y: 0 }, { x: 10, y: 0 })).toBe(5)
    expect(distanceToRay({ x: 15, y: 0 }, { x: 0, y: 0 }, { x: 10, y: 0 })).toBe(0)
    expect(distanceToRay({ x: -5, y: 0 }, { x: 0, y: 0 }, { x: 10, y: 0 })).toBe(5)
    expect(distanceToSegment({ x: 3, y: 4 }, { x: 0, y: 0 }, { x: 0, y: 0 })).toBe(5) // degenerate
  })

  it('selects the topmost drawing first and ignores hidden ones', () => {
    const line = (id: string, zIndex: number, hidden = false): HitCandidate => ({
      id,
      zIndex,
      hidden,
      selected: false,
      geometry: { kind: 'HLINE', y: 100 },
    })
    const candidates = [
      line('low', 1),
      line('high', 5),
      line('hiddenTop', 9, true),
      line('tieA', 5),
    ]
    expect(topmostHit(candidates, { x: 10, y: 100 }, 'mouse')?.id).toBe('tieA') // same z: later is on top
    expect(topmostHit([line('only', 1, true)], { x: 10, y: 100 }, 'mouse')).toBeNull()
    expect(topmostHit(candidates, { x: 10, y: 300 }, 'mouse')).toBeNull()
  })

  it('culls what is entirely off-screen but keeps partly visible objects', () => {
    expect(
      isVisibleIn({ kind: 'SEGMENT', a: { x: -100, y: 200 }, b: { x: 50, y: 200 } }, PANE),
    ).toBe(true)
    expect(
      isVisibleIn({ kind: 'SEGMENT', a: { x: -100, y: 200 }, b: { x: -50, y: 200 } }, PANE),
    ).toBe(false)
    expect(
      isVisibleIn(
        { kind: 'RECT', a: { x: 700, y: 300 }, b: { x: 900, y: 500 }, filled: false },
        PANE,
      ),
    ).toBe(true)
    expect(
      isVisibleIn({ kind: 'RECT', a: { x: 900, y: 0 }, b: { x: 950, y: 10 }, filled: false }, PANE),
    ).toBe(false)
    expect(isVisibleIn({ kind: 'HLINE', y: 999 }, PANE)).toBe(false)
    expect(
      isVisibleIn({ kind: 'TEXT', box: { left: 10, top: 10, right: 50, bottom: 20 } }, PANE),
    ).toBe(true)
    expect(isVisibleIn({ kind: 'RAY', a: { x: -100, y: 10 }, b: { x: -200, y: 10 } }, PANE)).toBe(
      false,
    )
  })

  it('property-checks that coarse hit bounds never reject an exact mouse hit', () => {
    let seed = 0x7a11c0de
    const random = (): number => {
      seed = (Math.imul(seed, 1_664_525) + 1_013_904_223) >>> 0
      return seed / 0x1_0000_0000
    }
    const value = (minimum: number, maximum: number): number =>
      minimum + random() * (maximum - minimum)
    const point = (inside = false) => ({
      x: value(inside ? PANE.left : -200, inside ? PANE.right : 1_000),
      y: value(inside ? PANE.top : -200, inside ? PANE.bottom : 600),
    })
    const geometry = (): Geometry => {
      const a = point()
      const b = point()
      switch (Math.floor(random() * 7)) {
        case 0:
          return { kind: 'SEGMENT', a, b }
        case 1:
          return { kind: 'RAY', a, b }
        case 2:
          return { kind: 'HLINE', y: a.y }
        case 3:
          return { kind: 'VLINE', x: a.x }
        case 4:
          return { kind: 'HRAY', origin: a }
        case 5:
          return { kind: 'RECT', a, b, filled: random() > 0.5 }
        default:
          return { kind: 'TEXT', box: normalizeRect(a, b) }
      }
    }

    let exactHits = 0
    for (let index = 0; index < 4_000; index += 1) {
      const candidate = geometry()
      const pointer = point(true)
      if (hitTest(candidate, pointer, 'mouse', false).kind === 'NONE') continue
      exactHits += 1
      const bounds = hitBounds(candidate, PANE)
      expect(bounds, `generated case ${index}: ${candidate.kind}`).not.toBeNull()
      expect(pointer.x).toBeGreaterThanOrEqual(bounds!.left)
      expect(pointer.x).toBeLessThanOrEqual(bounds!.right)
      expect(pointer.y).toBeGreaterThanOrEqual(bounds!.top)
      expect(pointer.y).toBeLessThanOrEqual(bounds!.bottom)
    }
    expect(exactHits).toBeGreaterThan(100)
  })
})
