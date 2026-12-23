import { describe, expect, it, vi } from 'vitest'
import type { Drawing, DrawingAnchor, DrawingTool } from '../../drawings/drawing.types'
import type { PaintContext } from '../../drawings/drawing-canvas'
import { NO_OPTIONS, type DrawingPalette } from '../../drawings/drawing-projection'
import { DrawingsPrimitive, type DrawingItem } from './lwc-drawings-primitive'

const DAY = 86_400_000_000_000n
const T0 = 1_700_000_000_000_000_000n
const PALETTE: DrawingPalette = {
  line: '#6aa5ff',
  text: '#c9d1d9',
  textBackground: '#101010',
  up: '#26a69a',
  down: '#ef5350',
  fib: '#f5b544',
  tokens: {},
}

const anchor = (bar: number | null, price: string | null): DrawingAnchor => ({
  timeNs: bar === null ? null : T0 + BigInt(bar) * DAY,
  logicalBarKey: null,
  price,
  paneRole: 'PRICE',
})

function item(
  id: string,
  tool: DrawingTool,
  anchors: DrawingAnchor[],
  over: Partial<Drawing> = {},
): DrawingItem {
  return {
    drawing: {
      id,
      tool,
      anchors,
      style: {},
      locked: false,
      hidden: false,
      visibleTimeframes: null,
      zIndex: 0,
      text: null,
      version: 1,
      ...over,
    },
    options: NO_OPTIONS,
  }
}

// The chart the primitive is attached to: 10 px per bar, price 100 at y=200 and 2 px per unit.
function setup() {
  const requestUpdate = vi.fn()
  const primitive = new DrawingsPrimitive({
    palette: PALETTE,
    measureText: (text, size) => ({ width: text.length * size * 0.6, height: size }),
  })
  primitive.attached({
    chart: {
      timeScale: () => ({
        logicalToCoordinate: (logical: number) => logical * 10,
        coordinateToLogical: (x: number) => x / 10,
      }),
      paneSize: () => ({ width: 800, height: 400 }),
    },
    series: {
      priceToCoordinate: (price: number) => 400 - price * 2,
      coordinateToPrice: (y: number) => (400 - y) / 2,
    },
    requestUpdate,
    horzScaleBehavior: {},
  } as never)
  // 40 daily bars
  primitive.setBars(
    Array.from({ length: 40 }, (_, i) => T0 + BigInt(i) * DAY),
    DAY,
  )
  requestUpdate.mockClear()
  return { primitive, requestUpdate }
}

function paintCalls(primitive: DrawingsPrimitive): string[] {
  const calls: string[] = []
  const ctx = new Proxy(
    {},
    {
      get(_, name: string) {
        if (name === 'measureText') return (text: string) => ({ width: text.length * 7 })
        return (...args: unknown[]) => calls.push(`${name}(${args.join(',')})`)
      },
      set(_, name: string, value: unknown) {
        calls.push(`${name}=${String(value)}`)
        return true
      },
    },
  ) as unknown as PaintContext
  const view = primitive.paneViews()[0]!
  view.renderer()!.draw({
    useMediaCoordinateSpace: (cb: (scope: unknown) => void) =>
      cb({ context: ctx, mediaSize: { width: 800, height: 400 } }),
  } as never)
  return calls
}

describe('DrawingsPrimitive (M7.91-M7.99)', () => {
  it('registers one stable pane view on top, and asks the chart to repaint on every change', () => {
    const { primitive, requestUpdate } = setup()
    expect(primitive.paneViews()).toBe(primitive.paneViews())
    expect(primitive.paneViews()[0]!.zOrder?.()).toBe('top')
    primitive.setItems([item('a', 'HORIZONTAL_LINE', [anchor(null, '100')])])
    primitive.setDraft(null)
    primitive.setSelected('a')
    expect(requestUpdate).toHaveBeenCalledTimes(3)
  })

  it('paints each drawing clipped to the pane, and skips hidden ones', () => {
    const { primitive } = setup()
    primitive.setItems([
      item('shown', 'HORIZONTAL_LINE', [anchor(null, '100')]),
      item('gone', 'HORIZONTAL_LINE', [anchor(null, '50')], { hidden: true }),
    ])
    const calls = paintCalls(primitive)
    expect(calls).toContain('rect(0,0,800,400)')
    expect(calls).toContain('moveTo(0,200)') // y of price 100
    expect(calls).not.toContain('moveTo(0,300)') // y of price 50 (hidden)
  })

  it('paints in z-order, lowest first', () => {
    const { primitive } = setup()
    primitive.setItems([
      item('top', 'HORIZONTAL_LINE', [anchor(null, '90')], { zIndex: 5 }),
      item('bottom', 'HORIZONTAL_LINE', [anchor(null, '60')], { zIndex: 1 }),
    ])
    const calls = paintCalls(primitive).filter((c) => c.startsWith('moveTo('))
    expect(calls).toEqual(['moveTo(0,280)', 'moveTo(0,220)']) // 60 (z1) before 90 (z5)
  })

  it('paints the draft last and draws handles for it', () => {
    const { primitive } = setup()
    primitive.setItems([item('a', 'HORIZONTAL_LINE', [anchor(null, '100')])])
    primitive.setDraft(item('draft', 'TREND_LINE', [anchor(2, '100'), anchor(6, '110')]))
    const calls = paintCalls(primitive)
    expect(calls.filter((c) => c.startsWith('arc(')).length).toBe(2)
    expect(calls.lastIndexOf('stroke()')).toBeGreaterThan(calls.indexOf('moveTo(0,200)'))
  })

  it('draws nothing (and does not throw) while detached', () => {
    const { primitive } = setup()
    primitive.setItems([item('a', 'HORIZONTAL_LINE', [anchor(null, '100')])])
    primitive.detached()
    expect(() => paintCalls(primitive)).not.toThrow()
    expect(paintCalls(primitive).some((c) => c.startsWith('moveTo('))).toBe(false)
  })

  it('finds the topmost drawing under the pointer, and nothing in empty space', () => {
    const { primitive } = setup()
    primitive.setItems([
      item('low', 'HORIZONTAL_LINE', [anchor(null, '100')], { zIndex: 1 }),
      item('high', 'HORIZONTAL_LINE', [anchor(null, '100')], { zIndex: 9 }),
    ])
    expect(primitive.drawingAt({ x: 300, y: 203 })).toEqual({
      id: 'high',
      kind: 'BODY',
      handle: null,
    })
    expect(primitive.drawingAt({ x: 300, y: 260 })).toBeNull()
  })

  it('does not hit a hidden drawing', () => {
    const { primitive } = setup()
    primitive.setItems([item('a', 'HORIZONTAL_LINE', [anchor(null, '100')], { hidden: true })])
    expect(primitive.drawingAt({ x: 300, y: 200 })).toBeNull()
  })

  it('reuses the painted hit index and invalidates it when drawing geometry changes', () => {
    const { primitive } = setup()
    primitive.setItems([item('a', 'HORIZONTAL_LINE', [anchor(null, '100')])])
    paintCalls(primitive) // materializes the screen-space index for y=200
    expect(primitive.drawingAt({ x: 300, y: 200 })?.id).toBe('a')

    primitive.setItems([item('a', 'HORIZONTAL_LINE', [anchor(null, '50')])])
    expect(primitive.drawingAt({ x: 300, y: 200 })).toBeNull()
    expect(primitive.drawingAt({ x: 300, y: 300 })?.id).toBe('a')
  })

  it('grabs a handle of the SELECTED drawing before its body, nearest first', () => {
    const { primitive } = setup()
    primitive.setItems([item('t', 'TREND_LINE', [anchor(5, '100'), anchor(15, '110')])])
    // handle 0 is at (50, 200); handle 1 at (150, 180)
    expect(primitive.drawingAt({ x: 52, y: 201 })).toEqual({ id: 't', kind: 'BODY', handle: null }) // not selected
    primitive.setSelected('t')
    expect(primitive.drawingAt({ x: 52, y: 201 })).toEqual({ id: 't', kind: 'HANDLE', handle: 0 })
    expect(primitive.drawingAt({ x: 149, y: 182 })).toEqual({ id: 't', kind: 'HANDLE', handle: 1 })
    // mid-line is the body
    expect(primitive.drawingAt({ x: 100, y: 190 })).toEqual({ id: 't', kind: 'BODY', handle: null })
  })

  it('a touch pointer has a larger grab radius than a mouse', () => {
    const { primitive } = setup()
    primitive.setItems([item('t', 'TREND_LINE', [anchor(5, '100'), anchor(15, '110')])])
    primitive.setSelected('t')
    const near = { x: 50, y: 212 } // 12 px below handle 0
    expect(primitive.drawingAt(near, 'mouse')?.kind).not.toBe('HANDLE')
    expect(primitive.drawingAt(near, 'touch')).toEqual({ id: 't', kind: 'HANDLE', handle: 0 })
  })

  it('turns a pointer position into a bar-snapped market anchor for the tool', () => {
    const { primitive } = setup()
    expect(primitive.anchorAt({ x: 34, y: 100 }, 'TREND_LINE')).toEqual({
      timeNs: T0 + 3n * DAY,
      logicalBarKey: null,
      price: '150',
      paneRole: 'PRICE',
    })
    expect(primitive.anchorAt({ x: 34, y: 100 }, 'HORIZONTAL_LINE')).toMatchObject({
      timeNs: null,
      price: '150',
    })
  })

  it('answers nothing before it is attached to a chart', () => {
    const lonely = new DrawingsPrimitive({
      palette: PALETTE,
      measureText: () => ({ width: 1, height: 1 }),
    })
    expect(lonely.anchorAt({ x: 1, y: 1 }, 'TREND_LINE')).toBeNull()
    expect(lonely.drawingAt({ x: 1, y: 1 })).toBeNull()
  })

  it('exposes the pane rectangle from the chart', () => {
    expect(setup().primitive.paneRect()).toEqual({ left: 0, top: 0, right: 800, bottom: 400 })
  })

  it('projects a stored anchor back to pixels, the inverse of anchorAt (M7.9)', () => {
    const { primitive } = setup()
    const placed = primitive.anchorAt({ x: 34, y: 100 }, 'TREND_LINE')!
    expect(primitive.projectAnchor(placed)).toEqual({ x: 30, y: 100 })
  })

  it('projectAnchor leaves the unused axis at 0, never null, for a one-axis tool', () => {
    const { primitive } = setup()
    expect(
      primitive.projectAnchor({
        timeNs: null,
        logicalBarKey: null,
        price: '100',
        paneRole: 'PRICE',
      }),
    ).toEqual({
      x: 0,
      y: 200,
    })
    expect(
      primitive.projectAnchor({
        timeNs: T0 + 3n * DAY,
        logicalBarKey: null,
        price: null,
        paneRole: 'PRICE',
      }),
    ).toEqual({ x: 30, y: 0 })
  })

  it('does not snap while the magnet is OFF, the default, and carries no snap provenance at all', () => {
    const { primitive } = setup()
    primitive.setOhlcBars([
      { startNs: T0 + 3n * DAY, open: '140', high: '160', low: '130', close: '145' },
    ])
    const anchor = primitive.anchorAt({ x: 34, y: 100 }, 'TREND_LINE')
    expect(anchor).toMatchObject({ price: '150' })
    expect(anchor).not.toHaveProperty('snapSource') // never sent as an explicit 'FREE' either
  })

  it('does not move a persisted free-price anchor when source OHLC is revised (M7.123 item 81)', () => {
    const { primitive } = setup()
    const stored = primitive.anchorAt({ x: 34, y: 100 }, 'HORIZONTAL_LINE')!
    primitive.setItems([item('free', 'HORIZONTAL_LINE', [stored])])
    expect(paintCalls(primitive)).toContain('moveTo(0,100)')

    primitive.setOhlcBars([
      { startNs: T0 + 3n * DAY, open: '20', high: '30', low: '10', close: '25' },
    ])
    expect(paintCalls(primitive)).toContain('moveTo(0,100)')
    expect(stored).toEqual({
      timeNs: null,
      logicalBarKey: null,
      price: '150',
      paneRole: 'PRICE',
    })
  })

  it('STRONG snaps the price to the nearest OHLC value of the bar under the pointer, however far away, and records which one (M7.49)', () => {
    const { primitive } = setup()
    primitive.setMagnetMode('STRONG')
    // bar 3's high is 160 (y = 400-160*2 = 80), the closest of the four to the pointer's y=85
    primitive.setOhlcBars([
      { startNs: T0 + 3n * DAY, open: '140', high: '160', low: '130', close: '145' },
    ])
    expect(primitive.anchorAt({ x: 30, y: 85 }, 'TREND_LINE')).toMatchObject({
      timeNs: T0 + 3n * DAY,
      price: '160',
      snapSource: 'OHLC_HIGH',
      snapSourceInstanceId: null,
    })
  })

  it('WEAK only snaps inside the radius; otherwise the free price stands, with no provenance', () => {
    const { primitive } = setup()
    primitive.setMagnetMode('WEAK')
    // close (145) sits at y = 400 - 145*2 = 110, 10px from the pointer's y=100: inside the 12px radius
    primitive.setOhlcBars([
      { startNs: T0 + 3n * DAY, open: '90', high: '95', low: '85', close: '145' },
    ])
    expect(primitive.anchorAt({ x: 30, y: 100 }, 'TREND_LINE')).toMatchObject({
      price: '145',
      snapSource: 'OHLC_CLOSE',
    })
    // move the only nearby candidate far enough away that it falls outside the weak radius
    primitive.setOhlcBars([
      { startNs: T0 + 3n * DAY, open: '90', high: '95', low: '85', close: '90' },
    ])
    const free = primitive.anchorAt({ x: 30, y: 100 }, 'TREND_LINE')
    expect(free).toMatchObject({ price: '150' }) // free
    expect(free).not.toHaveProperty('snapSource')
  })

  it('never snaps a tool with no price axis, and leaves the anchor alone when the bar has no OHLC', () => {
    const { primitive } = setup()
    primitive.setMagnetMode('STRONG')
    primitive.setOhlcBars([
      { startNs: T0 + 3n * DAY, open: '1', high: '2', low: '0', close: '1.5' },
    ])
    expect(primitive.anchorAt({ x: 34, y: 100 }, 'VERTICAL_LINE')).toMatchObject({ price: null })
    // a bar outside the held window (or one never given OHLC) has nothing to snap to
    expect(primitive.anchorAt({ x: 5000, y: 100 }, 'TREND_LINE')).toMatchObject({ price: '150' })
  })

  it('a held Ctrl/Cmd inverts the magnet for one call only, never storing the change (M7.47)', () => {
    const { primitive } = setup()
    // bar 3's high (160, y=80) is the closest OHLC value to the pointer's y=85
    primitive.setOhlcBars([
      { startNs: T0 + 3n * DAY, open: '140', high: '160', low: '130', close: '145' },
    ])

    // OFF + held -> STRONG for this one call
    expect(primitive.anchorAt({ x: 30, y: 85 }, 'TREND_LINE', 'mouse', true)).toMatchObject({
      price: '160',
      snapSource: 'OHLC_HIGH',
    })
    // the persistent mode itself was never touched: the very next call, unmodified, is free again
    const after = primitive.anchorAt({ x: 30, y: 85 }, 'TREND_LINE')
    expect(after).toMatchObject({ price: '157.5' }) // free: (400-85)/2, see setup()'s scale
    expect(after).not.toHaveProperty('snapSource')

    // STRONG + held -> OFF for this one call
    primitive.setMagnetMode('STRONG')
    expect(primitive.anchorAt({ x: 30, y: 85 }, 'TREND_LINE', 'mouse', true)).toMatchObject({
      price: '157.5',
    })
    expect(primitive.anchorAt({ x: 30, y: 85 }, 'TREND_LINE', 'mouse', true)).not.toHaveProperty(
      'snapSource',
    )
    // and STRONG itself is still in effect right after, unmodified
    expect(primitive.anchorAt({ x: 30, y: 85 }, 'TREND_LINE')).toMatchObject({
      price: '160',
      snapSource: 'OHLC_HIGH',
    })
  })

  it('projectAnchor is null for an anchor with neither axis, or before attachment', () => {
    const { primitive } = setup()
    expect(
      primitive.projectAnchor({
        timeNs: null,
        logicalBarKey: null,
        price: null,
        paneRole: 'PRICE',
      }),
    ).toBeNull()
    const lonely = new DrawingsPrimitive({
      palette: PALETTE,
      measureText: () => ({ width: 1, height: 1 }),
    })
    expect(
      lonely.projectAnchor({ timeNs: T0, logicalBarKey: null, price: '1', paneRole: 'PRICE' }),
    ).toBeNull()
  })
})
