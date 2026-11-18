import { describe, expect, it } from 'vitest'
import { fontOf, paintFrame, type PaintContext } from './drawing-canvas'
import type { DrawingPalette, ProjectedDrawing } from './drawing-projection'

const PALETTE: DrawingPalette = {
  line: '#6aa5ff',
  text: '#c9d1d9',
  textBackground: '#101010',
  up: '#26a69a',
  down: '#ef5350',
  fib: '#f5b544',
  tokens: {},
}

// A recording fake: every method call and every property write becomes one entry, in order.
function recorder() {
  const calls: string[] = []
  const props: Record<string, unknown> = {}
  const target = new Proxy(
    {},
    {
      get(_, name: string) {
        if (name === 'measureText') return (text: string) => ({ width: text.length * 7 })
        return (...args: unknown[]) => {
          calls.push(`${name}(${args.map((a) => JSON.stringify(a)).join(',')})`)
        }
      },
      set(_, name: string, value: unknown) {
        props[name] = value
        calls.push(`${name}=${JSON.stringify(value)}`)
        return true
      },
    },
  )
  return { ctx: target as unknown as PaintContext, calls, props }
}

const projected = (over: Partial<ProjectedDrawing>): ProjectedDrawing => ({
  id: 'd1',
  shapes: [],
  hit: [],
  handles: [],
  ...over,
})

const frame = (over: Partial<Parameters<typeof paintFrame>[1]>) => ({
  pane: { left: 0, top: 0, right: 800, bottom: 400 },
  drawings: [],
  selectedId: null,
  draft: null,
  palette: PALETTE,
  ...over,
})

describe('paintFrame (M7.91-M7.99)', () => {
  it('clips everything to the pane and restores the context', () => {
    const { ctx, calls } = recorder()
    paintFrame(ctx, frame({}))
    expect(calls[0]).toBe('save()')
    expect(calls).toContain('rect(0,0,800,400)')
    expect(calls).toContain('clip()')
    expect(calls.at(-1)).toBe('restore()')
  })

  it('paints a line with its colour, width and dash', () => {
    const { ctx, calls } = recorder()
    paintFrame(
      ctx,
      frame({
        drawings: [
          projected({
            shapes: [
              {
                kind: 'line',
                a: { x: 1, y: 2 },
                b: { x: 3, y: 4 },
                stroke: { color: '#ff0000', width: 3, dash: [6, 4] },
              },
            ],
          }),
        ],
      }),
    )
    expect(calls).toEqual(
      expect.arrayContaining([
        'strokeStyle="#ff0000"',
        'lineWidth=3',
        'setLineDash([6,4])',
        'moveTo(1,2)',
        'lineTo(3,4)',
        'stroke()',
      ]),
    )
  })

  it('paints a rectangle fill then its outline', () => {
    const { ctx, calls } = recorder()
    paintFrame(
      ctx,
      frame({
        drawings: [
          projected({
            shapes: [
              {
                kind: 'rect',
                rect: { left: 10, top: 20, right: 110, bottom: 70 },
                fill: 'rgba(1, 2, 3, 0.1)',
                stroke: { color: '#00ff00', width: 1, dash: [] },
              },
            ],
          }),
        ],
      }),
    )
    const fill = calls.indexOf('fillRect(10,20,100,50)')
    const outline = calls.indexOf('strokeRect(10,20,100,50)')
    expect(fill).toBeGreaterThan(-1)
    expect(outline).toBeGreaterThan(fill)
  })

  it('paints text with a background box sized from the measured width, one line per row', () => {
    const { ctx, calls, props } = recorder()
    paintFrame(
      ctx,
      frame({
        drawings: [
          projected({
            shapes: [
              {
                kind: 'text',
                at: { x: 100, y: 50 },
                text: 'ab\ncd',
                align: 'left',
                color: '#ffffff',
                fontSize: 12,
                bold: true,
                italic: false,
                background: 'rgba(0, 0, 0, 0.5)',
              },
            ],
          }),
        ],
      }),
    )
    expect(props.font).toBe(fontOf({ fontSize: 12, bold: true, italic: false }))
    expect(props.textAlign).toBe('left')
    expect(calls.filter((c) => c.startsWith('fillText('))).toHaveLength(2)
    // width of 'ab' is 14 (fake 7 px per char) plus 4 px padding each side
    expect(calls.some((c) => c.startsWith('fillRect(96,'))).toBe(true)
    expect(calls).toContain('fillText("ab",100,42.5)')
    expect(calls).toContain('fillText("cd",100,57.5)')
  })

  it('paints an arrowhead as a chevron through its tip', () => {
    const { ctx, calls } = recorder()
    paintFrame(
      ctx,
      frame({
        drawings: [
          projected({
            shapes: [
              {
                kind: 'arrowhead',
                tip: { x: 50, y: 50 },
                wings: [
                  { x: 40, y: 45 },
                  { x: 40, y: 55 },
                ],
                color: '#123456',
                width: 2,
              },
            ],
          }),
        ],
      }),
    )
    const start = calls.indexOf('moveTo(40,45)')
    expect(calls.slice(start, start + 3)).toEqual([
      'moveTo(40,45)',
      'lineTo(50,50)',
      'lineTo(40,55)',
    ])
  })

  it('shows handles only for the selected drawing, and for the draft being placed', () => {
    const one = projected({ id: 'a', handles: [{ x: 5, y: 6 }] })
    const two = projected({ id: 'b', handles: [{ x: 7, y: 8 }] })
    const none = recorder()
    paintFrame(none.ctx, frame({ drawings: [one, two] }))
    expect(none.calls.filter((c) => c.startsWith('arc('))).toHaveLength(0)

    const picked = recorder()
    paintFrame(picked.ctx, frame({ drawings: [one, two], selectedId: 'b' }))
    expect(picked.calls.filter((c) => c.startsWith('arc('))).toEqual([
      'arc(7,8,4.5,0,6.283185307179586)',
    ])

    const drafting = recorder()
    paintFrame(
      drafting.ctx,
      frame({ drawings: [one], draft: projected({ id: 'draft', handles: [{ x: 9, y: 9 }] }) }),
    )
    expect(drafting.calls.filter((c) => c.startsWith('arc('))).toHaveLength(1)
  })

  it('paints drawings in the order given (lowest z first), draft last', () => {
    const { ctx, calls } = recorder()
    const rectAt = (x: number): ProjectedDrawing['shapes'][number] => ({
      kind: 'rect',
      rect: { left: x, top: 0, right: x + 1, bottom: 1 },
      fill: 'red',
      stroke: null,
    })
    paintFrame(
      ctx,
      frame({
        drawings: [
          projected({ id: 'low', shapes: [rectAt(1)] }),
          projected({ id: 'high', shapes: [rectAt(2)] }),
        ],
        draft: projected({ id: 'draft', shapes: [rectAt(3)] }),
      }),
    )
    const order = calls.filter((c) => c.startsWith('fillRect(')).map((c) => c.slice(9, 10))
    expect(order).toEqual(['1', '2', '3'])
  })
})
