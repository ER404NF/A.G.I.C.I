import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { CanonicalChartBar } from './chart.types'
import type { IndicatorPlot } from './chart-indicators'
import { NO_OPTIONS } from '../../drawings/drawing-projection'
import type { DrawingItem } from './lwc-drawings-primitive'

interface FakeSeries {
  kind: string
  pane: number | undefined
  options: Record<string, unknown>
  data: unknown[]
  updates: unknown[]
  priceLines: unknown[]
  removed: boolean
  setData: (data: unknown[]) => void
  update: (point: unknown) => void
  applyOptions: (options: Record<string, unknown>) => void
  createPriceLine: (options: unknown) => void
  attachPrimitive: (primitive: unknown) => void
  priceToCoordinate: (price: number) => number
  coordinateToPrice: (y: number) => number
  primitives: unknown[]
  barsInLogicalRange: (range: unknown) => unknown
}

const state = vi.hoisted(() => {
  const paneStretch: (number | undefined)[] = []
  // A fixed, stable set of pane handles: the controller re-reads `chart.panes()` on every
  // `setIndicators` call, so a fresh array each time would make stretch factors untestable
  // across separate calls.
  const paneHandles = Array.from({ length: 5 }, (_, i) => ({
    setStretchFactor: (factor: number) => {
      paneStretch[i] = factor
    },
  }))
  return {
    series: [] as FakeSeries[],
    rangeListener: null as ((range: unknown) => void) | null,
    rangeSubscribed: null as ((range: unknown) => void) | null,
    rangeUnsubscribed: null as ((range: unknown) => void) | null,
    sizeListener: null as (() => void) | null,
    sizeUnsubscribed: null as (() => void) | null,
    visibleRange: { from: 100, to: 200 } as { from: number; to: number } | null,
    barsInRange: { barsBefore: 5, barsAfter: 2 } as {
      barsBefore: number
      barsAfter: number
    } | null,
    removed: 0,
    visibleRangeSet: null as unknown,
    scrolled: 0,
    fitted: 0,
    scaleOptions: null as unknown,
    chartOptions: null as unknown,
    paneStretch,
    paneHandles,
    repaints: 0, // times an attached primitive asked the chart to repaint
    chartOptionsApplied: [] as unknown[],
    crosshairListeners: [] as ((param: unknown) => void)[],
    chartElement: document.createElement('div'),
    markerSets: [] as unknown[][],
    markerLayers: 0,
    scaleOptionsHistory: [] as unknown[],
    timeScaleApplied: [] as Record<string, unknown>[],
    paneWidth: 800,
    resets: 0,
    logicalRangeSet: null as unknown,
  }
})

vi.mock('lightweight-charts', () => ({
  ColorType: { Solid: 'solid' },
  CrosshairMode: { Normal: 0 },
  PriceScaleMode: { Normal: 0, Logarithmic: 1, Percentage: 2, IndexedTo100: 3 },
  TrackingModeExitMode: { OnTouchEnd: 0, OnNextTap: 1 },
  CandlestickSeries: 'candlestick',
  HistogramSeries: 'histogram',
  LineSeries: 'line',
  createSeriesMarkers: (_series: unknown, markers: unknown[]) => {
    state.markerLayers += 1
    state.markerSets.push(markers)
    return { setMarkers: (next: unknown[]) => state.markerSets.push(next) }
  },
  createChart: (_container: unknown, options: unknown) => {
    state.chartOptions = options
    const chartApi: Record<string, unknown> = {
      addSeries: (kind: string, options: Record<string, unknown> = {}, pane?: number) => {
        const series: FakeSeries = {
          kind,
          pane,
          options,
          data: [],
          updates: [],
          priceLines: [],
          removed: false,
          setData: (data) => {
            series.data = data
          },
          update: (point) => {
            series.updates.push(point)
          },
          applyOptions: (next) => {
            series.options = { ...series.options, ...next }
          },
          createPriceLine: (line) => {
            series.priceLines.push(line)
          },
          primitives: [],
          // a 400 px pane where 2 px is one price unit
          priceToCoordinate: (price) => 400 - price * 2,
          coordinateToPrice: (y) => (400 - y) / 2,
          // like the library: hand the primitive its chart, series and a repaint request
          attachPrimitive: (primitive) => {
            series.primitives.push(primitive)
            ;(primitive as { attached?: (param: unknown) => void }).attached?.({
              chart: chartApi,
              series,
              requestUpdate: () => {
                state.repaints += 1
              },
              horzScaleBehavior: {},
            })
          },
          barsInLogicalRange: () => state.barsInRange,
        }
        state.series.push(series)
        return series
      },
      removeSeries: (series: FakeSeries) => {
        series.removed = true
      },
      panes: () => state.paneHandles,
      priceScale: () => ({
        applyOptions: (o: unknown) => {
          state.scaleOptions = o
          state.scaleOptionsHistory.push(o)
        },
      }),
      timeScale: () => ({
        subscribeVisibleLogicalRangeChange: (listener: (range: unknown) => void) => {
          state.rangeListener = listener
          state.rangeSubscribed = listener
        },
        unsubscribeVisibleLogicalRangeChange: (listener: (range: unknown) => void) => {
          state.rangeUnsubscribed = listener
          if (state.rangeListener === listener) state.rangeListener = null
        },
        getVisibleRange: () => state.visibleRange,
        setVisibleRange: (range: unknown) => (state.visibleRangeSet = range),
        scrollToRealTime: () => (state.scrolled += 1),
        fitContent: () => (state.fitted += 1),
        applyOptions: (o: Record<string, unknown>) => state.timeScaleApplied.push(o),
        width: () => state.paneWidth,
        subscribeSizeChange: (listener: () => void) => {
          state.sizeListener = listener
        },
        unsubscribeSizeChange: (listener: () => void) => {
          state.sizeUnsubscribed = listener
          if (state.sizeListener === listener) state.sizeListener = null
        },
        resetTimeScale: () => (state.resets += 1),
        setVisibleLogicalRange: (range: unknown) => (state.logicalRangeSet = range),
        // 10 px per bar: enough for the drawings layer to place things
        logicalToCoordinate: (logical: number) => logical * 10,
        coordinateToLogical: (x: number) => x / 10,
      }),
      applyOptions: (next: unknown) => {
        state.chartOptionsApplied.push(next)
      },
      subscribeCrosshairMove: (listener: (param: unknown) => void) => {
        state.crosshairListeners.push(listener)
      },
      unsubscribeCrosshairMove: (listener: (param: unknown) => void) => {
        state.crosshairListeners = state.crosshairListeners.filter((l) => l !== listener)
      },
      paneSize: () => ({ width: 800, height: 400 }),
      chartElement: () => state.chartElement,
      remove: () => (state.removed += 1),
    }
    return chartApi
  },
}))

import { FALLBACK_COLORS, LwcChartController, withAlpha } from './lwc-controller'

function bar(second: number, close = '10.5', volume: string | null = '1000'): CanonicalChartBar {
  return {
    startNs: BigInt(second) * 1_000_000_000n,
    endNs: BigInt(second + 60) * 1_000_000_000n,
    open: '10',
    high: '11',
    low: '9.5',
    close,
    volume,
    revision: 1,
    settlementState: 'FINAL',
    buildId: null,
  }
}

function make() {
  const reports: unknown[] = []
  const container = document.createElement('div')
  const controller = new LwcChartController(container, FALLBACK_COLORS, (report) =>
    reports.push(report),
  )
  const [candles, volume] = state.series.slice(-2) as [FakeSeries, FakeSeries]
  return { controller, candles, volume, reports, container }
}

function plot(over: Partial<IndicatorPlot> = {}): IndicatorPlot {
  return {
    key: 'a:value',
    instanceId: 'a',
    kind: 'line',
    paneIndex: 0,
    data: [{ time: 60, value: 1 }],
    colorSlot: 0,
    color: null,
    lineWidth: null,
    title: 'EMA (9)',
    label: 'EMA (9)',
    outputKey: 'value',
    fixedRange: null,
    referenceLevels: [],
    onPriceScale: true,
    ...over,
  }
}

beforeEach(() => {
  state.series = []
  state.removed = 0
  state.scrolled = 0
  state.fitted = 0
  state.visibleRangeSet = null
  state.visibleRange = { from: 100, to: 200 }
  state.barsInRange = { barsBefore: 5, barsAfter: 2 }
  state.repaints = 0
  state.markerSets = []
  state.markerLayers = 0
  state.chartOptionsApplied = []
  state.crosshairListeners = []
  state.rangeListener = null
  state.rangeSubscribed = null
  state.rangeUnsubscribed = null
  state.sizeListener = null
  state.sizeUnsubscribed = null
})

describe('LwcChartController (M5.11, M5.36)', () => {
  it('draws candles and a separate volume histogram on their own scale', () => {
    make()
    expect(state.series.map((s) => s.kind)).toEqual(['candlestick', 'histogram'])
    expect(state.scaleOptions).toEqual({ scaleMargins: { top: 0.75, bottom: 0 } })
    expect(state.chartOptions).toMatchObject({ autoSize: true })
  })

  it('unsubscribes the very range listener it subscribed when it is disposed (M5.239 item 23)', () => {
    const { controller } = make()
    expect(state.rangeSubscribed).not.toBeNull()
    expect(state.rangeUnsubscribed).toBeNull()
    controller.dispose()
    expect(state.rangeUnsubscribed).toBe(state.rangeSubscribed)
    controller.dispose() // a second dispose does not unsubscribe again or throw
  })

  it('invalidates projected drawing overlays on range, size, scale and drawing changes', () => {
    const { controller, container } = make()
    const changed = vi.fn()
    const release = controller.subscribeDrawingView(changed)

    state.rangeListener?.({ from: 10, to: 20 })
    state.sizeListener?.()
    container.dispatchEvent(new Event('touchmove'))
    container.dispatchEvent(new Event('touchend'))
    controller.setScaleMode('LOG')
    controller.setDrawings([])
    controller.setSelectedDrawing('drawing-a')
    expect(changed).toHaveBeenCalledTimes(7)

    release()
    state.rangeListener?.({ from: 20, to: 30 })
    expect(changed).toHaveBeenCalledTimes(7)
    controller.dispose()
    expect(state.sizeUnsubscribed).not.toBeNull()
  })

  it('keeps the volume strip and price margins when another instrument is loaded (M5.239 item 40)', () => {
    const { controller } = make()
    const margins = state.scaleOptions
    controller.setData([bar(60), bar(120)])
    controller.setData([bar(600), bar(660), bar(720)]) // another instrument's window
    expect(state.scaleOptions).toBe(margins)
    expect(state.chartOptionsApplied).toEqual([])
    expect(state.series.filter((s) => s.kind === 'histogram')).toHaveLength(1)
  })

  it('keeps the TradingView attribution logo switched on (M5.3, M5.239 item 4)', () => {
    make()
    expect(state.chartOptions).toMatchObject({ layout: { attributionLogo: true } })
  })

  it('sends canonical UTC SECONDS and converts exact decimals only at this edge', () => {
    const { controller, candles, volume } = make()
    controller.setData([bar(1_700_000_000), bar(1_700_000_060, '10.25', null)])
    expect(candles.data).toEqual([
      { time: 1_700_000_000, open: 10, high: 11, low: 9.5, close: 10.5 },
      { time: 1_700_000_060, open: 10, high: 11, low: 9.5, close: 10.25 },
    ])
    // a missing volume is a WHITESPACE point (time only), never a zero-height bar
    // volume takes its candle's direction: 10 -> 10.5 closes up; a missing volume has no colour
    expect(volume.data).toEqual([
      { time: 1_700_000_000, value: 1000, color: withAlpha(FALLBACK_COLORS.up, 0.55) },
      { time: 1_700_000_060 },
    ])
  })

  it('colours the volume of a falling candle with the down colour', () => {
    const { controller, volume } = make()
    controller.setData([{ ...bar(60), close: '9.8' }])
    expect(volume.data).toEqual([
      { time: 60, value: 1000, color: withAlpha(FALLBACK_COLORS.down, 0.55) },
    ])
  })

  it('reserves room under the price range for the volume strip', () => {
    make()
    expect(state.chartOptions).toMatchObject({
      rightPriceScale: { scaleMargins: { top: 0.08, bottom: 0.28 } },
    })
  })

  it('withAlpha converts hex colours and leaves other forms alone', () => {
    expect(withAlpha('#ff0000', 0.5)).toBe('rgba(255, 0, 0, 0.5)')
    expect(withAlpha('rgb(1, 2, 3)', 0.5)).toBe('rgb(1, 2, 3)')
  })

  it('appends and restates the newest bar through the library update', () => {
    const { controller, candles } = make()
    controller.setData([bar(60)])
    controller.update(bar(120), false)
    controller.update(bar(120, '10.9'), false)
    expect(candles.updates).toHaveLength(2)
    expect(candles.updates[1]).toMatchObject({ time: 120, close: 10.9 })
  })

  it('a revision of an older bar is a controlled setData of the whole window', () => {
    const { controller, candles } = make()
    controller.setData([bar(60), bar(120), bar(180)])
    controller.update(bar(120, '99'), true)
    expect(candles.updates).toEqual([]) // update() would throw on an old bar in the library
    expect(candles.data).toHaveLength(3)
    expect(candles.data[1]).toMatchObject({ time: 120, close: 99 })
    controller.update(bar(30, '5'), true) // unknown older bar: nothing invented
    expect(candles.data).toHaveLength(3)
  })

  it('reports the visible range with canonical nanoseconds and bar counts', () => {
    const { reports } = make()
    state.rangeListener?.({ from: 10, to: 60.4 })
    expect(reports).toEqual([
      {
        barsBefore: 5,
        barsAfter: 2,
        visibleBars: 50,
        range: { fromNs: 100_000_000_000n, toNs: 200_000_000_000n },
      },
    ])
  })

  it('reports nothing when the library has no range yet, and clamps negative counts', () => {
    const { reports } = make()
    state.rangeListener?.(null)
    state.visibleRange = null
    state.rangeListener?.({ from: 0, to: 10 })
    state.visibleRange = { from: 1, to: 2 }
    state.barsInRange = null
    state.rangeListener?.({ from: 0, to: 10 })
    state.barsInRange = { barsBefore: -3, barsAfter: -1 }
    state.rangeListener?.({ from: 0, to: 0 })
    expect(reports).toEqual([
      expect.objectContaining({ barsBefore: 0, barsAfter: 0, visibleBars: 1 }),
    ])
  })

  it('restores a viewport in seconds and scrolls to the newest bar', () => {
    const { controller } = make()
    controller.restoreViewport({ fromNs: 5_000_000_000n, toNs: 9_000_000_000n })
    expect(state.visibleRangeSet).toEqual({ from: 5, to: 9 })
    controller.scrollToRealtime()
    expect(state.scrolled).toBe(1)
  })

  it('setIndicators creates a series per plot, on its own pane', () => {
    const { controller } = make()
    controller.setIndicators([
      plot({ key: 'a:value', paneIndex: 0 }),
      plot({ key: 'b:value', instanceId: 'b', paneIndex: 1, onPriceScale: false }),
    ])
    const created = state.series.slice(2) // after candles + volume
    expect(created.map((s) => [s.kind, s.pane])).toEqual([
      ['line', 0],
      ['line', 1],
    ])
    expect(created[0]!.data).toEqual([{ time: 60, value: 1 }])
  })

  it('an undefined point reaches the library as a bare whitespace point, so the line breaks (M6.260)', () => {
    const { controller } = make()
    controller.setIndicators([
      plot({ data: [{ time: 60, value: 1 }, { time: 120 }, { time: 180, value: 3 }] }),
    ])
    const data = state.series.at(-1)!.data as { time: number; value?: number }[]
    expect(data).toHaveLength(3)
    expect(data[1]).toEqual({ time: 120 })
    expect(data[1]).not.toHaveProperty('value') // not 0, not null: nothing to bridge or drop to
  })

  it('adding, recalculating and removing indicators never moves the viewport (M6.263, M6.264)', () => {
    const { controller } = make()
    const second = plot({ key: 'b:value', instanceId: 'b', paneIndex: 1, onPriceScale: false })
    controller.setIndicators([plot(), second]) // add two, one on a new pane
    controller.setIndicators([plot({ data: [{ time: 60, value: 2 }] })]) // recalculate, drop the pane
    controller.setIndicators([]) // and remove the last
    expect(state.fitted).toBe(0) // never "fit all"
    expect(state.visibleRangeSet).toBeNull() // never a new visible range
    expect(state.scrolled).toBe(0) // never a jump to the newest bar
    expect(state.resets).toBe(0) // never a reset of the time scale either
  })

  it('a recalculation reuses the SAME series (matched by key) and updates its data', () => {
    const { controller } = make()
    controller.setIndicators([plot({ data: [{ time: 60, value: 1 }] })])
    const first = state.series.at(-1)!
    controller.setIndicators([plot({ data: [{ time: 60, value: 2 }] })])
    expect(state.series.at(-1)).toBe(first) // no new series object
    expect(first.data).toEqual([{ time: 60, value: 2 }])
    expect(first.removed).toBe(false)
  })

  it("a parameter edit (e.g. EMA 9 -> EMA 55) refreshes the reused series' title", () => {
    // Found by actually looking at the chart: the on-price-scale label kept reading "EMA (9)"
    // after editing to length 55, because only setData() ran on the reused series, not
    // applyOptions({ title }). This is the regression test for that fix.
    const { controller } = make()
    controller.setIndicators([plot({ title: 'EMA (9)' })])
    expect(state.series.at(-1)!.options.title).toBe('EMA (9)')
    controller.setIndicators([plot({ title: 'EMA (55)' })])
    expect(state.series.at(-1)!.options.title).toBe('EMA (55)')
  })

  it('a style colour/width override is used instead of the palette slot (M6.172)', () => {
    const { controller } = make()
    controller.setIndicators([plot({ colorSlot: 0, color: '#ff0000', lineWidth: 4 })])
    expect(state.series.at(-1)!.options).toMatchObject({ color: '#ff0000', lineWidth: 4 })
  })

  it('falls back to the palette slot and a width of 2 when style has no override', () => {
    const { controller } = make()
    controller.setIndicators([plot({ colorSlot: 1, color: null, lineWidth: null })])
    expect(state.series.at(-1)!.options).toMatchObject({
      color: FALLBACK_COLORS.palette[1],
      lineWidth: 2,
    })
  })

  it('a style edit refreshes the reused series colour and width, the same way a title edit does', () => {
    // Same bug class as the title-refresh fix above, caught proactively this time: only setData()
    // on reuse would leave a recoloured indicator showing its old colour on the chart forever.
    const { controller } = make()
    controller.setIndicators([plot({ color: '#ff0000', lineWidth: 1 })])
    expect(state.series.at(-1)!.options).toMatchObject({ color: '#ff0000', lineWidth: 1 })
    controller.setIndicators([plot({ color: '#00ff00', lineWidth: 4 })])
    expect(state.series.at(-1)!.options).toMatchObject({ color: '#00ff00', lineWidth: 4 })
  })

  it('an indicator removed from the chosen list removes its series (no ghost line)', () => {
    const { controller } = make()
    controller.setIndicators([plot({ key: 'a:value' }), plot({ key: 'b:value', instanceId: 'b' })])
    const [a, b] = state.series.slice(2)
    controller.setIndicators([plot({ key: 'a:value' })])
    expect(a!.removed).toBe(false)
    expect(b!.removed).toBe(true)
  })

  it('a bounded oscillator gets a fixed autoscale range and reference lines as price lines', () => {
    const { controller } = make()
    controller.setIndicators([
      plot({ fixedRange: { min: 0, max: 100 }, referenceLevels: [30, 70] }),
    ])
    const series = state.series.at(-1)!
    expect(typeof series.options.autoscaleInfoProvider).toBe('function')
    expect(
      (series.options.autoscaleInfoProvider as () => { priceRange: unknown })().priceRange,
    ).toEqual({ minValue: 0, maxValue: 100 })
    expect(series.priceLines).toHaveLength(2)
  })

  it('a histogram plot is coloured by sign and keeps whitespace points bare', () => {
    const { controller } = make()
    controller.setIndicators([
      plot({
        kind: 'histogram',
        data: [
          { time: 60, value: 5, colorToken: 'positive' },
          { time: 120, value: -5, colorToken: 'negative' },
          { time: 180 },
        ],
      }),
    ])
    const series = state.series.at(-1)!
    expect(series.data).toEqual([
      { time: 60, value: 5, color: withAlpha(FALLBACK_COLORS.up, 0.7) },
      { time: 120, value: -5, color: withAlpha(FALLBACK_COLORS.down, 0.7) },
      { time: 180 },
    ])
  })

  it('the price pane is kept dominant over indicator panes', () => {
    const { controller } = make()
    controller.setIndicators([
      plot({ paneIndex: 0 }),
      plot({ key: 'b:value', instanceId: 'b', paneIndex: 1 }),
    ])
    expect(state.paneStretch[0]).toBe(3)
    expect(state.paneStretch[1]).toBe(1)
  })

  it('does nothing after dispose, and disposes the chart once', () => {
    const { controller, candles, reports } = make()
    controller.dispose()
    controller.dispose()
    controller.setData([bar(60)])
    controller.update(bar(120), false)
    controller.setIndicators([plot()])
    controller.scrollToRealtime()
    state.rangeListener?.({ from: 0, to: 10 })
    expect(state.removed).toBe(1)
    expect(candles.data).toEqual([])
    expect(reports).toEqual([])
    expect(state.scrolled).toBe(0)
    expect(state.series).toHaveLength(2) // candles + volume only: no indicator series was added
  })

  // -- drawing tools (M7) ---------------------------------------------------------------------------
  const line = (price: string): DrawingItem => ({
    options: NO_OPTIONS,
    drawing: {
      id: `h-${price}`,
      tool: 'HORIZONTAL_LINE',
      anchors: [{ timeNs: null, logicalBarKey: null, price, paneRole: 'PRICE' }],
      style: {},
      locked: false,
      hidden: false,
      visibleTimeframes: null,
      zIndex: 0,
      text: null,
      version: 1,
    },
  })

  it('attaches the drawings layer to the candlestick series, painted on top', () => {
    const { candles } = make()
    expect(candles.primitives).toHaveLength(1)
    const primitive = candles.primitives[0] as { paneViews(): { zOrder?(): string }[] }
    expect(primitive.paneViews()[0]!.zOrder?.()).toBe('top')
  })

  it('gives the drawings layer the bars it holds, so times can be placed on the axis', () => {
    const { controller } = make()
    controller.setData([bar(60), bar(120), bar(180)])
    // the axis exists now: a click between bar 1 and bar 2 snaps to a real bar time
    expect(controller.anchorAt({ x: 14, y: 100 }, 'TREND_LINE')).toMatchObject({
      timeNs: 120n * 1_000_000_000n,
    })
  })

  it('forwards drawings, selection and the draft, each asking the chart to repaint', () => {
    const { controller } = make()
    const before = state.repaints
    controller.setDrawings([line('100')])
    controller.setSelectedDrawing('h-100')
    controller.setDraftDrawing(line('90'))
    controller.setDraftDrawing(null)
    expect(state.repaints - before).toBe(4)
  })

  it('answers what is under a pointer and the pane size, from the chart', () => {
    const { controller } = make()
    controller.setData([bar(60), bar(120)])
    controller.setDrawings([line('100')])
    expect(controller.paneRect()).toEqual({ left: 0, top: 0, right: 800, bottom: 400 })
    expect(controller.hitTestDrawing({ x: 5, y: 5 })).toBeNull() // empty space
    expect(controller.hitTestDrawing({ x: 300, y: 201 })).toMatchObject({
      id: 'h-100',
      kind: 'BODY',
    })
  })

  it('projects a stored anchor back to pixels, for a whole-drawing drag', () => {
    const { controller } = make()
    controller.setData([bar(60), bar(120), bar(180)])
    const placed = controller.anchorAt({ x: 14, y: 100 }, 'TREND_LINE')!
    expect(controller.projectAnchor(placed)).toEqual({ x: 10, y: 100 })
  })

  it('switches pan and zoom off while a drawing is dragged, and back on after', () => {
    const { controller } = make()
    controller.setInteractive(false)
    controller.setInteractive(true)
    expect(state.chartOptionsApplied).toEqual([
      { handleScroll: false, handleScale: false },
      { handleScroll: true, handleScale: true },
    ])
  })

  it('exposes the chart element for the pointer layer', () => {
    const { controller } = make()
    expect(controller.chartElement()).toBeInstanceOf(HTMLElement)
  })

  it('reports the bar under the crosshair only while the pointer is over the chart', () => {
    const { controller } = make()
    const seen: (number | null)[] = []
    controller.subscribeCrosshair((time) => seen.push(time))
    const emit = (param: unknown) => state.crosshairListeners.forEach((l) => l(param))
    // the library moves its own crosshair too (e.g. when data loads): no pointer, so no time
    emit({ time: 1_700_000_000 })
    state.chartElement.dispatchEvent(new Event('pointermove'))
    emit({ time: 1_700_000_060 })
    emit({ time: undefined }) // the crosshair has no bar
    emit({ time: '2026-01-01' }) // a business-day string is not a time this chart draws
    state.chartElement.dispatchEvent(new Event('pointerleave'))
    emit({ time: 1_700_000_120 }) // a programmatic move after the pointer left
    expect(seen).toEqual([null, 1_700_000_060, null, null, null, null])
  })

  it('stops reporting once unsubscribed, and unsubscribing after dispose is harmless', () => {
    const { controller } = make()
    const seen: (number | null)[] = []
    const stop = controller.subscribeCrosshair((time) => seen.push(time))
    stop()
    expect(state.crosshairListeners).toHaveLength(0)
    state.chartElement.dispatchEvent(new Event('pointerleave')) // the pointer listeners are gone too
    expect(seen).toEqual([])
    const late = controller.subscribeCrosshair(() => undefined)
    controller.dispose()
    expect(() => late()).not.toThrow()
  })

  it('the drawing API is inert after dispose', () => {
    const { controller } = make()
    controller.dispose()
    const before = state.repaints
    controller.setDrawings([line('100')])
    controller.setSelectedDrawing('x')
    controller.setDraftDrawing(null)
    controller.setInteractive(false)
    expect(state.repaints).toBe(before)
    expect(controller.hitTestDrawing({ x: 1, y: 1 })).toBeNull()
    expect(controller.anchorAt({ x: 1, y: 1 }, 'TREND_LINE')).toBeNull()
    expect(
      controller.projectAnchor({ timeNs: 1n, logicalBarKey: null, price: '1', paneRole: 'PRICE' }),
    ).toBeNull()
    expect(state.chartOptionsApplied).toEqual([])
  })
})

describe('event markers (M9.25)', () => {
  const at = (second: number): string => new Date(second * 1000).toISOString()

  it('marks each event on the bar open when it became known, stacks a busy bar, and says how many', () => {
    const { controller } = make()
    controller.setData([bar(0), bar(60), bar(120)])
    controller.setEventMarkers([
      { id: 'a', availableAt: at(70) },
      { id: 'b', availableAt: at(75) },
      { id: 'c', availableAt: at(130) },
    ])
    const last = state.markerSets.at(-1) as Record<string, unknown>[]
    expect(last.map((m) => [m.time, m.text, m.position, m.shape])).toEqual([
      [60, '2', 'aboveBar', 'circle'], // two events in the second bar: one marker with a count
      [120, '', 'aboveBar', 'circle'], // a lone event is a plain dot
    ])
    expect(last[0]?.id).toBe('60000000000')
    expect(state.markerLayers).toBe(1) // one plugin for the series, updated afterwards
  })

  it('moves the markers with the data: a new bar, a history prepend, no bars', () => {
    const { controller } = make()
    controller.setEventMarkers([{ id: 'a', availableAt: at(130) }])
    expect((state.markerSets.at(-1) ?? []).length).toBe(0) // no bars yet: nowhere to put it
    controller.setData([bar(0), bar(60)])
    expect((state.markerSets.at(-1) ?? []).length).toBe(0) // newer than the newest bar
    controller.update(bar(120), false) // the bar it became known on opens
    expect((state.markerSets.at(-1) as unknown[]).length).toBe(1)
    controller.setData([bar(120)]) // older history dropped from the held window
    expect((state.markerSets.at(-1) as unknown[]).length).toBe(1)
    controller.setData([bar(0), bar(60)]) // the bar it sat on is no longer held
    expect(state.markerSets.at(-1)).toEqual([])
    controller.setData([bar(0), bar(60), bar(120)]) // and it is back when that bar is
    expect((state.markerSets.at(-1) as unknown[]).length).toBe(1)
    controller.setEventMarkers([])
    expect(state.markerSets.at(-1)).toEqual([])
  })

  it('does nothing once the chart is gone', () => {
    const { controller } = make()
    controller.setData([bar(0)])
    controller.dispose()
    const before = state.markerSets.length
    controller.setEventMarkers([{ id: 'a', availableAt: at(10) }])
    expect(state.markerSets.length).toBe(before)
  })
})

describe('price axis decimals (M5.96)', () => {
  it('shows the digits the prices have, also when a live bar brings more', () => {
    const { controller, candles } = make()
    controller.setData([bar(60, '10.5')])
    expect(candles.options.priceFormat).toBeUndefined() // the library's own two decimals
    controller.update(bar(120, '1.06767'), false)
    expect(candles.options.priceFormat).toMatchObject({ type: 'price', precision: 5 })
    controller.update(bar(180, '1.07'), false)
    expect(candles.options.priceFormat).toMatchObject({ precision: 5 })
    controller.setData([bar(60, '10.5')])
    expect(candles.options.priceFormat).toMatchObject({ precision: 2 })
  })
})
