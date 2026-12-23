import { describe, expect, it } from 'vitest'
import type { Drawing, DrawingAnchor, DrawingStyle, DrawingTool } from './drawing.types'
import {
  geometryOptionsFrom,
  NO_OPTIONS,
  projectDrawing,
  resolveColor,
  type DrawingPalette,
  type GeometryOptions,
  type Projector,
  type Shape,
} from './drawing-projection'

const DAY = 86_400_000_000_000n
const T0 = 1_700_000_000_000_000_000n

const PALETTE: DrawingPalette = {
  line: '#6aa5ff',
  text: '#c9d1d9',
  textBackground: 'rgba(0, 0, 0, 0.5)',
  up: '#26a69a',
  down: '#ef5350',
  fib: '#f5b544',
  tokens: { 'fib-default': '#f5b544', accent: '#123456' },
}

// x: 10 px per day from T0; y: price 0 is at the bottom of a 400 px pane, 2 px per unit
const projector = (over: Partial<Projector> = {}): Projector => ({
  x: (time) => Number((time - T0) / (DAY / 100n)) / 10, // 10px per day
  y: (price) => 400 - Number(price) * 2,
  pane: { left: 0, top: 0, right: 800, bottom: 400 },
  measureText: (text, fontSize) => ({ width: text.length * fontSize * 0.6, height: fontSize }),
  formatPrice: (price) => price,
  pricePrecision: 2,
  barStartsNs: Array.from({ length: 30 }, (_, i) => T0 + BigInt(i) * DAY),
  tickSize: null,
  palette: PALETTE,
  ...over,
})

const anchor = (day: number | null, price: string | null): DrawingAnchor => ({
  timeNs: day === null ? null : T0 + BigInt(day) * DAY,
  logicalBarKey: null,
  price,
  paneRole: 'PRICE',
})

function drawing(
  tool: DrawingTool,
  anchors: DrawingAnchor[],
  over: Partial<Drawing> = {},
  style: DrawingStyle = {},
): Drawing {
  return {
    id: `${tool}-1`,
    tool,
    anchors,
    style,
    locked: false,
    hidden: false,
    visibleTimeframes: null,
    zIndex: 0,
    text: null,
    version: 1,
    ...over,
  }
}

const options = (over: Partial<GeometryOptions> = {}): GeometryOptions => ({
  ...NO_OPTIONS,
  ...over,
})
const lines = (shapes: Shape[]) => shapes.filter((s) => s.kind === 'line')
const texts = (shapes: Shape[]) => shapes.filter((s) => s.kind === 'text')

describe('projectDrawing: lines (M7.10-M7.22)', () => {
  it('a trend line is a segment between its two anchors, handles on the anchors', () => {
    const out = projectDrawing(
      drawing('TREND_LINE', [anchor(2, '50'), anchor(12, '100')]),
      NO_OPTIONS,
      projector(),
    )!
    const [only] = lines(out.shapes)
    expect(only).toMatchObject({ a: { x: 20, y: 300 }, b: { x: 120, y: 200 } })
    expect(out.hit).toEqual([{ kind: 'SEGMENT', a: { x: 20, y: 300 }, b: { x: 120, y: 200 } }])
    expect(out.handles).toEqual([
      { x: 20, y: 300 },
      { x: 120, y: 200 },
    ])
  })

  it('extend right turns it into a ray clipped to the pane; both ways into a full line', () => {
    // shallow (5 price units over 10 days) so the extension leaves through the pane sides, not the top
    const base = drawing('TREND_LINE', [anchor(10, '50'), anchor(20, '55')])
    const right = projectDrawing(base, options({ extendRight: true }), projector())!
    const ray = lines(right.shapes)[0] as Extract<Shape, { kind: 'line' }>
    expect(ray.b.x).toBeCloseTo(800, 6)
    expect(right.hit).toHaveLength(1)
    const both = projectDrawing(
      base,
      options({ extendLeft: true, extendRight: true }),
      projector(),
    )!
    expect(both.hit).toHaveLength(2) // an infinite line is hit along both rays
    const line = lines(both.shapes)[0] as Extract<Shape, { kind: 'line' }>
    expect(line.a.x).toBeCloseTo(0, 6)
  })

  it('a ray always runs to the right, whatever the options say', () => {
    const out = projectDrawing(
      drawing('RAY', [anchor(5, '50'), anchor(10, '60')]),
      NO_OPTIONS,
      projector(),
    )!
    expect((lines(out.shapes)[0] as Extract<Shape, { kind: 'line' }>).b.x).toBeCloseTo(800, 6)
  })

  it('a horizontal line spans the pane at its price and needs no time', () => {
    const out = projectDrawing(
      drawing('HORIZONTAL_LINE', [anchor(null, '75')]),
      NO_OPTIONS,
      projector(),
    )!
    expect(lines(out.shapes)[0]).toMatchObject({ a: { x: 0, y: 250 }, b: { x: 800, y: 250 } })
    expect(out.hit).toEqual([{ kind: 'HLINE', y: 250 }])
    expect(out.handles).toEqual([]) // a whole-pane line is moved by its body
  })

  it('a horizontal line above or below the pane draws nothing but is kept', () => {
    const out = projectDrawing(
      drawing('HORIZONTAL_LINE', [anchor(null, '500')]),
      NO_OPTIONS,
      projector(),
    )!
    expect(out.shapes).toEqual([])
    expect(out.hit).toHaveLength(1)
  })

  it('a vertical line spans the pane height at its time and needs no price', () => {
    const out = projectDrawing(
      drawing('VERTICAL_LINE', [anchor(7, null)]),
      NO_OPTIONS,
      projector(),
    )!
    expect(lines(out.shapes)[0]).toMatchObject({ a: { x: 70, y: 0 }, b: { x: 70, y: 400 } })
  })

  it('a horizontal ray runs from its origin to the right edge', () => {
    const out = projectDrawing(
      drawing('HORIZONTAL_RAY', [anchor(10, '50')]),
      NO_OPTIONS,
      projector(),
    )!
    expect(lines(out.shapes)[0]).toMatchObject({ a: { x: 100, y: 300 }, b: { x: 800, y: 300 } })
    expect(out.hit).toEqual([{ kind: 'HRAY', origin: { x: 100, y: 300 } }])
  })

  it('a caption sits above the middle of the line', () => {
    const out = projectDrawing(
      drawing('TREND_LINE', [anchor(0, '50'), anchor(10, '50')], { text: 'Support' }),
      NO_OPTIONS,
      projector(),
    )!
    expect(texts(out.shapes)[0]).toMatchObject({ text: 'Support', at: { x: 50, y: 290 } })
  })
})

describe('projectDrawing: shapes (M7.23-M7.25)', () => {
  it('a rectangle is a translucent filled box and is hit anywhere inside', () => {
    const out = projectDrawing(
      drawing('RECTANGLE', [anchor(10, '100'), anchor(20, '50')]),
      NO_OPTIONS,
      projector(),
    )!
    const rect = out.shapes[0] as Extract<Shape, { kind: 'rect' }>
    expect(rect.rect).toEqual({ left: 100, top: 200, right: 200, bottom: 300 })
    expect(rect.fill).toBe('rgba(106, 165, 255, 0.12)')
    expect(out.hit[0]).toMatchObject({ kind: 'RECT', filled: true })
  })

  it('an arrow has a fixed-size head at its second anchor', () => {
    const out = projectDrawing(
      drawing('ARROW', [anchor(0, '50'), anchor(10, '80')]),
      NO_OPTIONS,
      projector(),
    )!
    const head = out.shapes.find((s) => s.kind === 'arrowhead') as Extract<
      Shape,
      { kind: 'arrowhead' }
    >
    expect(head.tip).toEqual({ x: 100, y: 240 })
    expect(head.wings).toHaveLength(2)
  })

  it('a text drawing measures its box and stays selectable when empty', () => {
    const filled = projectDrawing(
      drawing('TEXT', [anchor(5, '50')], { text: 'Hello' }),
      NO_OPTIONS,
      projector(),
    )!
    const hit = filled.hit[0] as Extract<(typeof filled.hit)[number], { kind: 'TEXT' }>
    expect(hit.box.right - hit.box.left).toBeCloseTo(5 * 14 * 0.6, 6)
    expect(texts(filled.shapes)).toHaveLength(1)
    const empty = projectDrawing(drawing('TEXT', [anchor(5, '50')]), NO_OPTIONS, projector())!
    expect(empty.shapes).toEqual([])
    expect(empty.hit).toHaveLength(1)
  })

  it('reprojects a text market anchor when the chart pans, without changing the anchor (M7.120 item 11)', () => {
    const stored = anchor(5, '50')
    const before = projectDrawing(
      drawing('TEXT', [stored], { text: 'Pinned' }),
      NO_OPTIONS,
      projector(),
    )!
    const after = projectDrawing(
      drawing('TEXT', [stored], { text: 'Pinned' }),
      NO_OPTIONS,
      projector({ x: (time) => Number((time - T0) / (DAY / 100n)) / 10 - 120 }),
    )!

    expect((texts(after.shapes)[0] as Extract<Shape, { kind: 'text' }>).at.x).toBe(
      (texts(before.shapes)[0] as Extract<Shape, { kind: 'text' }>).at.x - 120,
    )
    expect(stored).toEqual(anchor(5, '50'))
  })
})

describe('projectDrawing: ranges (M7.26-M7.28)', () => {
  it('a price range labels the signed change and percent, coloured by direction', () => {
    const up = projectDrawing(
      drawing('PRICE_RANGE', [anchor(0, '100'), anchor(10, '150')]),
      NO_OPTIONS,
      projector(),
    )!
    expect(texts(up.shapes)[0]).toMatchObject({ text: '+50 (+50%)' })
    expect((up.shapes[0] as Extract<Shape, { kind: 'rect' }>).fill).toBe('rgba(38, 166, 154, 0.12)')
    const down = projectDrawing(
      drawing('PRICE_RANGE', [anchor(0, '100'), anchor(10, '80')]),
      NO_OPTIONS,
      projector({ tickSize: '0.5' }),
    )!
    expect(texts(down.shapes)[0]).toMatchObject({ text: '-20 (-20%, -40 ticks)' })
    expect((down.shapes[0] as Extract<Shape, { kind: 'rect' }>).fill).toBe(
      'rgba(239, 83, 80, 0.12)',
    )
  })

  it('a date range spans the pane height and reports elapsed time and BAR count', () => {
    const out = projectDrawing(
      drawing('DATE_RANGE', [anchor(2, '100'), anchor(9, '100')]),
      NO_OPTIONS,
      projector(),
    )!
    expect(texts(out.shapes)[0]).toMatchObject({ text: '7d · 7 bars' })
    const band = out.shapes[0] as Extract<Shape, { kind: 'rect' }>
    expect(band.rect).toMatchObject({ left: 20, right: 90, top: 0, bottom: 400 })
  })

  it('a date and price range shows both figures on separate lines', () => {
    const out = projectDrawing(
      drawing('DATE_PRICE_RANGE', [anchor(0, '100'), anchor(3, '110')]),
      NO_OPTIONS,
      projector(),
    )!
    expect(texts(out.shapes).map((t) => (t as { text: string }).text)).toEqual([
      '+10 (+10%)',
      '3d · 3 bars',
    ])
  })
})

describe('projectDrawing: Fibonacci (M7.29-M7.42)', () => {
  it('a retracement draws the default levels at exact prices', () => {
    const out = projectDrawing(
      drawing('FIB_RETRACEMENT', [anchor(0, '100'), anchor(10, '50')]),
      NO_OPTIONS,
      projector(),
    )!
    // 0.618 of the move 100 -> 50 is 69.1; y = 400 - 69.1 * 2
    const level = lines(out.shapes).find(
      (s) => Math.abs((s as { a: { y: number } }).a.y - (400 - 69.1 * 2)) < 1e-9,
    )
    expect(level).toBeDefined()
    // 7 levels + the dashed guide between the anchors
    expect(lines(out.shapes)).toHaveLength(8)
    expect(texts(out.shapes)[0]!).toMatchObject({ text: '0 100.00' })
  })

  it('extending right runs each level to the pane edge', () => {
    const out = projectDrawing(
      drawing('FIB_RETRACEMENT', [anchor(0, '100'), anchor(10, '50')]),
      options({ extendRight: true }),
      projector(),
    )!
    const level = lines(out.shapes).find(
      (s) => (s as { stroke: { dash: number[] } }).stroke.dash.length === 0,
    )
    expect((level as Extract<Shape, { kind: 'line' }>).b.x).toBe(800)
  })

  it('extending left runs each level to the pane left edge (M7.121 item 44)', () => {
    const out = projectDrawing(
      drawing('FIB_RETRACEMENT', [anchor(5, '100'), anchor(10, '50')]),
      options({ extendLeft: true }),
      projector(),
    )!
    const levelLines = lines(out.shapes).filter(
      (s) => (s as { stroke: { dash: number[] } }).stroke.dash.length === 0,
    ) as Extract<Shape, { kind: 'line' }>[]
    expect(levelLines.length).toBeGreaterThan(0)
    for (const level of levelLines) expect(level.a.x).toBe(0)
    // not extended: the level starts at the first anchor's x (5 days = 50 px)
    const plain = projectDrawing(
      drawing('FIB_RETRACEMENT', [anchor(5, '100'), anchor(10, '50')]),
      NO_OPTIONS,
      projector(),
    )!
    const first = lines(plain.shapes).find(
      (s) => (s as { stroke: { dash: number[] } }).stroke.dash.length === 0,
    ) as Extract<Shape, { kind: 'line' }>
    expect(first.a.x).toBe(50)
  })

  it('the levels are prices: zooming the price scale moves lines, never the prices (M7.121 item 50)', () => {
    const at = (pixelsPerUnit: number) =>
      projectDrawing(
        drawing('FIB_RETRACEMENT', [anchor(0, '100'), anchor(10, '50')]),
        NO_OPTIONS,
        projector({ y: (price) => 400 - Number(price) * pixelsPerUnit }),
      )!
    const labels = (out: ReturnType<typeof at>) =>
      texts(out.shapes).map((t) => (t as { text: string }).text)
    // the same level labels (ratio and exact price), whatever the zoom
    expect(labels(at(2))).toEqual(labels(at(1)))
    // and each line sits at 400 - price * scale for both zooms
    const prices = [100, 88.2, 80.9, 75, 69.1, 60.7, 50]
    for (const scale of [1, 2]) {
      const ys = lines(at(scale).shapes)
        .filter((s) => (s as { stroke: { dash: number[] } }).stroke.dash.length === 0)
        .map((s) => (s as { a: { y: number } }).a.y)
      for (const price of prices) {
        expect(ys.some((y) => Math.abs(y - (400 - price * scale)) < 1e-9)).toBe(true)
      }
    }
  })

  it('custom levels replace the defaults and hidden ones are not drawn', () => {
    const out = projectDrawing(
      drawing('FIB_RETRACEMENT', [anchor(0, '100'), anchor(10, '50')]),
      options({
        levels: [
          {
            ratio: '0.5',
            visible: true,
            colorToken: 'accent',
            lineWidth: 2,
            lineStyle: 'dashed',
            label: 'half',
          },
          {
            ratio: '0.25',
            visible: false,
            colorToken: 'accent',
            lineWidth: 1,
            lineStyle: 'solid',
            label: null,
          },
        ],
      }),
      projector(),
    )!
    const level = lines(out.shapes).find(
      (s) => (s as { stroke: { width: number } }).stroke.width === 2,
    )!
    expect((level as Extract<Shape, { kind: 'line' }>).stroke).toEqual({
      color: '#123456',
      width: 2,
      dash: [6, 4],
    })
    expect(texts(out.shapes)).toHaveLength(1)
    expect(texts(out.shapes)[0]).toMatchObject({ text: 'half' })
  })

  it('an extension needs three anchors and levels start from the third', () => {
    const three = projectDrawing(
      drawing('FIB_EXTENSION', [anchor(0, '100'), anchor(5, '150'), anchor(10, '120')]),
      NO_OPTIONS,
      projector(),
    )!
    expect(three.handles).toHaveLength(3)
    // ratio 1 -> 120 + (150 - 100) = 170
    const y170 = 400 - 170 * 2
    expect(
      lines(three.shapes).some((s) => Math.abs((s as { a: { y: number } }).a.y - y170) < 1e-9),
    ).toBe(true)
    const two = projectDrawing(
      drawing('FIB_EXTENSION', [anchor(0, '100'), anchor(5, '150')]),
      NO_OPTIONS,
      projector(),
    )
    expect(two).toBeNull()
  })

  it('the three-point extension has no reverse: the flag changes nothing (ADR-0098)', () => {
    const anchors = [anchor(0, '100'), anchor(5, '150'), anchor(10, '120')]
    const draw = (options: Parameters<typeof projectDrawing>[1]) =>
      projectDrawing(drawing('FIB_EXTENSION', anchors), options, projector())!.shapes
    expect(draw({ ...NO_OPTIONS, reverse: true })).toEqual(draw(NO_OPTIONS))
  })

  it('a log request on a non-positive price falls back to linear instead of crashing', () => {
    const out = projectDrawing(
      drawing('FIB_RETRACEMENT', [anchor(0, '-5'), anchor(10, '50')]),
      options({ mode: 'LOG' }),
      projector(),
    )
    expect(out).not.toBeNull()
  })
})

describe('projectDrawing: robustness', () => {
  it('is skipped (null) while the price scale is not ready', () => {
    const out = projectDrawing(
      drawing('TREND_LINE', [anchor(0, '50'), anchor(10, '60')]),
      NO_OPTIONS,
      projector({ y: () => null }),
    )
    expect(out).toBeNull()
  })

  it('is skipped when an anchor lacks what the tool needs', () => {
    expect(
      projectDrawing(
        drawing('TREND_LINE', [anchor(0, '50'), anchor(null, '60')]),
        NO_OPTIONS,
        projector(),
      ),
    ).toBeNull()
    expect(
      projectDrawing(drawing('HORIZONTAL_LINE', [anchor(null, null)]), NO_OPTIONS, projector()),
    ).toBeNull()
  })

  it('a colour token or hex is honoured; anything else falls back (a canvas would keep the old colour)', () => {
    expect(resolveColor('#ff0000', PALETTE, '#000')).toBe('#ff0000')
    expect(resolveColor('accent', PALETTE, '#000')).toBe('#123456')
    expect(resolveColor('javascript:alert(1)', PALETTE, '#000')).toBe('#000')
    expect(resolveColor('not-a-token', PALETTE, '#000')).toBe('#000')
    expect(resolveColor(12, PALETTE, '#000')).toBe('#000')
  })

  it('style width and dash are clamped and mapped', () => {
    const out = projectDrawing(
      drawing(
        'TREND_LINE',
        [anchor(0, '50'), anchor(10, '60')],
        {},
        { line_width: 99, line_style: 'dotted', color: '#00ff00' },
      ),
      NO_OPTIONS,
      projector(),
    )!
    expect((lines(out.shapes)[0] as Extract<Shape, { kind: 'line' }>).stroke).toEqual({
      color: '#00ff00',
      width: 10,
      dash: [2, 3],
    })
  })

  it('geometry options are read defensively', () => {
    expect(
      geometryOptionsFrom({
        extend_right: 'yes',
        reverse: 1,
        levels: 'x',
        calculation_mode: 'bad',
      }),
    ).toEqual(NO_OPTIONS)
    const parsed = geometryOptionsFrom({
      extend_left: true,
      reverse: true,
      calculation_mode: 'LOG',
      levels: [{ ratio: '0.5', line_style: 'dashed' }, { nope: 1 }],
    })
    expect(parsed).toMatchObject({ extendLeft: true, reverse: true, mode: 'LOG' })
    expect(parsed.levels).toEqual([
      {
        ratio: '0.5',
        visible: true,
        colorToken: 'fib-default',
        lineWidth: 1,
        lineStyle: 'dashed',
        label: null,
      },
    ])
  })
})
