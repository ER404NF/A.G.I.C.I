// The reference line controller (05-B9): what it asks of the library. Same kind of mock as the
// market controller tests.
import { beforeEach, describe, expect, it, vi } from 'vitest'

const lib = vi.hoisted(() => ({
  data: [] as unknown[],
  seriesOptions: {} as Record<string, unknown>,
  seriesApplied: [] as Record<string, unknown>[],
  chartOptions: {} as Record<string, unknown>,
  chartApplied: [] as Record<string, unknown>[],
  priceScaleApplied: [] as Record<string, unknown>[],
  fitted: 0,
  shots: 0,
  shotArgs: [] as [boolean, boolean][],
  removed: 0,
  logicalRange: null as { from: number; to: number } | null,
  logicalSet: [] as { from: number; to: number }[],
  crosshair: [] as ((param: unknown) => void)[],
  crosshairPositions: [] as unknown[][],
  crosshairCleared: 0,
  element: null as unknown as HTMLElement,
}))

vi.mock('lightweight-charts', () => ({
  ColorType: { Solid: 'solid' },
  CrosshairMode: { Normal: 0 },
  PriceScaleMode: { Normal: 0, Logarithmic: 1, Percentage: 2, IndexedTo100: 3 },
  TrackingModeExitMode: { OnTouchEnd: 0, OnNextTap: 1 },
  CandlestickSeries: 'candlestick',
  HistogramSeries: 'histogram',
  LineSeries: 'line',
  createSeriesMarkers: () => ({ setMarkers: () => undefined }),
  createChart: (_container: unknown, options: Record<string, unknown>) => {
    lib.chartOptions = options
    return {
      addSeries: (_kind: string, options: Record<string, unknown>) => {
        lib.seriesOptions = options
        return {
          setData: (data: unknown[]) => (lib.data = data),
          applyOptions: (next: Record<string, unknown>) => lib.seriesApplied.push(next),
        }
      },
      priceScale: () => ({
        applyOptions: (next: Record<string, unknown>) => lib.priceScaleApplied.push(next),
      }),
      timeScale: () => ({
        fitContent: () => (lib.fitted += 1),
        getVisibleLogicalRange: () => lib.logicalRange,
        setVisibleLogicalRange: (range: { from: number; to: number }) => lib.logicalSet.push(range),
      }),
      applyOptions: (next: Record<string, unknown>) => lib.chartApplied.push(next),
      subscribeCrosshairMove: (listener: (param: unknown) => void) => lib.crosshair.push(listener),
      unsubscribeCrosshairMove: (listener: (param: unknown) => void) => {
        lib.crosshair = lib.crosshair.filter((l) => l !== listener)
      },
      setCrosshairPosition: (...args: unknown[]) => lib.crosshairPositions.push(args),
      clearCrosshairPosition: () => (lib.crosshairCleared += 1),
      chartElement: () => lib.element,
      takeScreenshot: (addTopLayer: boolean, includeCrosshair: boolean) => {
        lib.shots += 1
        lib.shotArgs.push([addTopLayer, includeCrosshair])
        return document.createElement('canvas')
      },
      remove: () => (lib.removed += 1),
    }
  },
}))

import { FALLBACK_COLORS, LwcLineController } from './lwc-controller'

const POINTS = [
  { time: '2026-09-07', value: 1.1 },
  { time: '2026-09-09', value: 1.2 },
  { time: '2026-09-10', value: 1.3 },
]

function make(): LwcLineController {
  return new LwcLineController(document.createElement('div'), FALLBACK_COLORS)
}

beforeEach(() => {
  lib.data = []
  lib.seriesOptions = {}
  lib.seriesApplied = []
  lib.chartOptions = {}
  lib.chartApplied = []
  lib.priceScaleApplied = []
  lib.fitted = 0
  lib.shots = 0
  lib.shotArgs = []
  lib.removed = 0
  lib.logicalRange = null
  lib.logicalSet = []
  lib.crosshair = []
  lib.crosshairPositions = []
  lib.crosshairCleared = 0
  lib.element = document.createElement('div')
})

describe('LwcLineController (05-B9)', () => {
  it('is a line series with the library attribution on, in the accent colour', () => {
    make()
    expect(lib.seriesOptions).toMatchObject({ color: FALLBACK_COLORS.palette[0], lineWidth: 2 })
    expect((lib.chartOptions.layout as { attributionLogo: boolean }).attributionLogo).toBe(true)
    expect(lib.chartOptions.timeScale).toMatchObject({ timeVisible: false }) // dates, not times
  })

  it('draws one value per DATE, handed over as the date text', () => {
    const controller = make()
    controller.setPoints(POINTS)
    expect(lib.data).toEqual([
      { time: '2026-09-07', value: 1.1 },
      { time: '2026-09-09', value: 1.2 },
      { time: '2026-09-10', value: 1.3 },
    ])
    expect(lib.fitted).toBe(1)
    expect(controller.pointCount()).toBe(3)
  })

  it('finds a point by index, by date and the latest', () => {
    const controller = make()
    expect(controller.latestPoint()).toBeNull()
    controller.setPoints(POINTS)
    expect(controller.pointAtIndex(1)?.value).toBe(1.2)
    expect(controller.pointAtIndex(3)).toBeNull()
    expect(controller.pointAtDate('2026-09-10')?.value).toBe(1.3)
    expect(controller.pointAtDate('2026-09-08')).toBeNull() // a day with no value is not filled in
    expect(controller.latestPoint()?.time).toBe('2026-09-10')
  })

  it('keeps its own copy of the points', () => {
    const controller = make()
    const mine = [...POINTS]
    controller.setPoints(mine)
    mine.length = 0
    expect(controller.pointCount()).toBe(3)
  })

  it('switches between the price and the log scale', () => {
    const controller = make()
    controller.setScaleMode('LOG')
    expect(lib.priceScaleApplied.at(-1)).toEqual({ mode: 1 })
    controller.setScaleMode('PRICE')
    expect(lib.priceScaleApplied.at(-1)).toEqual({ mode: 0 })
  })

  it('resets the view: autoscale on, everything in view', () => {
    const controller = make()
    controller.resetView()
    expect(lib.priceScaleApplied.at(-1)).toEqual({ autoScale: true })
    expect(lib.fitted).toBe(1)
  })

  it('restyles through applyOptions, not a new chart', () => {
    const controller = make()
    controller.applyColors({ ...FALLBACK_COLORS, background: '#ffffff', text: '#111111' })
    expect((lib.chartApplied.at(-1) as { layout: { textColor: string } }).layout.textColor).toBe(
      '#111111',
    )
    expect(lib.seriesApplied.at(-1)).toEqual({ color: FALLBACK_COLORS.palette[0] })
  })

  describe('crosshair', () => {
    it('reports the date under the pointer, only while a pointer is on the chart', () => {
      const controller = make()
      const seen: (string | null)[] = []
      controller.subscribeCrosshair((date) => seen.push(date))
      lib.crosshair.forEach((l) => l({ time: '2026-09-09' }))
      expect(seen).toEqual([null]) // the library moved its own crosshair: nobody is pointing
      lib.element.dispatchEvent(new Event('pointermove'))
      lib.crosshair.forEach((l) => l({ time: '2026-09-09' }))
      expect(seen.at(-1)).toBe('2026-09-09')
      lib.element.dispatchEvent(new Event('pointerleave'))
      expect(seen.at(-1)).toBeNull()
    })

    it('reads a business day object as the same date text', () => {
      const controller = make()
      const seen: (string | null)[] = []
      controller.subscribeCrosshair((date) => seen.push(date))
      lib.element.dispatchEvent(new Event('pointermove'))
      lib.crosshair.forEach((l) => l({ time: { year: 2026, month: 3, day: 9 } }))
      expect(seen.at(-1)).toBe('2026-03-09')
      lib.crosshair.forEach((l) => l({ time: undefined }))
      expect(seen.at(-1)).toBeNull()
    })

    it('lets go of every listener it added', () => {
      const controller = make()
      const seen: (string | null)[] = []
      const release = controller.subscribeCrosshair((date) => seen.push(date))
      release()
      expect(lib.crosshair).toEqual([])
      lib.element.dispatchEvent(new Event('pointerleave'))
      expect(seen).toEqual([])
    })
  })

  describe('keyboard', () => {
    it('parks the crosshair on a point at its value, and takes it away', () => {
      const controller = make()
      controller.setPoints(POINTS)
      controller.highlightPoint(1)
      expect(lib.crosshairPositions.at(-1)).toEqual([1.2, '2026-09-09', expect.anything()])
      controller.highlightPoint(null)
      expect(lib.crosshairCleared).toBe(1)
      controller.highlightPoint(9)
      expect(lib.crosshairCleared).toBe(2)
    })

    it('zooms around the centre and never below five points', () => {
      const controller = make()
      lib.logicalRange = { from: 0, to: 100 }
      controller.zoom('in')
      expect(lib.logicalSet.at(-1)).toEqual({ from: 10, to: 90 })
      lib.logicalRange = { from: 40, to: 46 }
      controller.zoom('in')
      const range = lib.logicalSet.at(-1)!
      expect(range.to - range.from).toBe(5)
    })

    it('brings a point into view by the smallest move', () => {
      const controller = make()
      lib.logicalRange = { from: 100, to: 150 }
      controller.ensureVisible(120)
      expect(lib.logicalSet).toEqual([])
      controller.ensureVisible(80)
      expect(lib.logicalSet.at(-1)).toEqual({ from: 80, to: 130 })
      controller.ensureVisible(200)
      expect(lib.logicalSet.at(-1)).toEqual({ from: 150, to: 200 })
    })

    it('does nothing to the view before the library has a range', () => {
      const controller = make()
      controller.zoom('out')
      controller.ensureVisible(5)
      expect(lib.logicalSet).toEqual([])
    })
  })

  it('takes its picture from the library', () => {
    expect(make().takeScreenshot()).toBeInstanceOf(HTMLCanvasElement)
    expect(lib.shots).toBe(1)
    expect(lib.shotArgs).toEqual([[true, false]])
  })

  it('does nothing after dispose, and disposes once', () => {
    const controller = make()
    controller.dispose()
    controller.dispose()
    expect(lib.removed).toBe(1)
    lib.logicalRange = { from: 0, to: 100 }
    controller.setPoints(POINTS)
    controller.setScaleMode('LOG')
    controller.resetView()
    controller.applyColors(FALLBACK_COLORS)
    controller.zoom('in')
    controller.ensureVisible(500)
    controller.highlightPoint(1)
    expect(controller.takeScreenshot()).toBeNull()
    expect(lib.shots).toBe(0)
    expect(lib.data).toEqual([])
    expect(lib.priceScaleApplied).toEqual([])
    expect(lib.logicalSet).toEqual([])
    expect(lib.crosshairPositions).toEqual([])
    expect(controller.pointCount()).toBe(0)
  })
})
