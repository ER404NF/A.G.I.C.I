// The view controls of the chart controller (05-B1, 05-B2, 05-B14, 05-B15, 05-B18): scale mode,
// volume, theme, time-zone labels, the latest-bars frame, the legend lookup. Same mock of the
// library as lwc-controller.test.ts, so what is asserted is what the controller asks of the library.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { CanonicalChartBar } from './chart.types'
import type { IndicatorPlot } from './chart-indicators'

const lib = vi.hoisted(() => ({
  series: [] as { kind: string; options: Record<string, unknown>; data: unknown[] }[],
  chartApplied: [] as Record<string, unknown>[],
  priceScaleApplied: [] as Record<string, unknown>[],
  timeScaleApplied: [] as Record<string, unknown>[],
  width: 800,
  sizeListeners: [] as (() => void)[],
  element: null as unknown as HTMLElement,
  resets: 0,
  scrolled: 0,
  primitivePalettes: 0,
  chartOptions: {} as Record<string, unknown>,
  shots: 0,
  shotArgs: [] as [boolean, boolean][],
  logicalRange: null as { from: number; to: number } | null,
  logicalSet: [] as { from: number; to: number }[],
  crosshairSet: [] as unknown[][],
  crosshairCleared: 0,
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
  createChart: (_container: unknown, options: Record<string, unknown>) => ({
    recorded: (lib.chartOptions = options),
    takeScreenshot: (addTopLayer: boolean, includeCrosshair: boolean) => {
      lib.shots += 1
      lib.shotArgs.push([addTopLayer, includeCrosshair])
      return document.createElement('canvas')
    },
    addSeries: (kind: string, options: Record<string, unknown> = {}) => {
      const entry = { kind, options, data: [] as unknown[] }
      lib.series.push(entry)
      return {
        setData: (data: unknown[]) => (entry.data = data),
        update: () => undefined,
        applyOptions: (next: Record<string, unknown>) => {
          entry.options = { ...entry.options, ...next }
        },
        attachPrimitive: (primitive: unknown) =>
          (primitive as { attached?: (p: unknown) => void }).attached?.({
            chart: {},
            series: {},
            requestUpdate: () => (lib.primitivePalettes += 1),
            horzScaleBehavior: {},
          }),
        barsInLogicalRange: () => null,
        priceToCoordinate: () => 0,
        coordinateToPrice: () => 0,
      }
    },
    removeSeries: () => undefined,
    panes: () => [],
    priceScale: () => ({
      applyOptions: (next: Record<string, unknown>) => lib.priceScaleApplied.push(next),
    }),
    timeScale: () => ({
      subscribeVisibleLogicalRangeChange: () => undefined,
      unsubscribeVisibleLogicalRangeChange: () => undefined,
      getVisibleRange: () => null,
      setVisibleRange: () => undefined,
      scrollToRealTime: () => (lib.scrolled += 1),
      applyOptions: (next: Record<string, unknown>) => lib.timeScaleApplied.push(next),
      width: () => lib.width,
      subscribeSizeChange: (listener: () => void) => lib.sizeListeners.push(listener),
      unsubscribeSizeChange: (listener: () => void) => {
        lib.sizeListeners = lib.sizeListeners.filter((l) => l !== listener)
      },
      resetTimeScale: () => (lib.resets += 1),
      getVisibleLogicalRange: () => lib.logicalRange,
      setVisibleLogicalRange: (range: { from: number; to: number }) => lib.logicalSet.push(range),
      logicalToCoordinate: () => 0,
      coordinateToLogical: () => 0,
    }),
    applyOptions: (next: Record<string, unknown>) => lib.chartApplied.push(next),
    setCrosshairPosition: (...args: unknown[]) => lib.crosshairSet.push(args),
    clearCrosshairPosition: () => (lib.crosshairCleared += 1),
    subscribeCrosshairMove: () => undefined,
    unsubscribeCrosshairMove: () => undefined,
    paneSize: () => ({ width: 800, height: 400 }),
    chartElement: () => document.createElement('div'),
    remove: () => undefined,
  }),
}))

import { FALLBACK_COLORS, LwcChartController } from './lwc-controller'

function bar(second: number, close = '10.5'): CanonicalChartBar {
  return {
    startNs: BigInt(second) * 1_000_000_000n,
    endNs: BigInt(second + 60) * 1_000_000_000n,
    open: '10',
    high: '11',
    low: '9.5',
    close,
    volume: '1000',
    revision: 1,
    settlementState: 'FINAL',
    buildId: null,
  }
}

function make(): LwcChartController {
  lib.element = document.createElement('div')
  return new LwcChartController(lib.element, FALLBACK_COLORS, () => undefined)
}

beforeEach(() => {
  lib.series = []
  lib.chartApplied = []
  lib.priceScaleApplied = []
  lib.timeScaleApplied = []
  lib.width = 800
  lib.sizeListeners = []
  lib.resets = 0
  lib.scrolled = 0
  lib.primitivePalettes = 0
  lib.shots = 0
  lib.shotArgs = []
  lib.logicalRange = null
  lib.logicalSet = []
  lib.crosshairSet = []
  lib.crosshairCleared = 0
})

describe('scale mode (M5.96-M5.102)', () => {
  it.each([
    ['PRICE', 0],
    ['LOG', 1],
    ['PERCENT', 2],
    ['INDEXED', 3],
  ] as const)('%s maps to the library mode %i on the right price scale', (mode, expected) => {
    make().setScaleMode(mode)
    expect(lib.priceScaleApplied.at(-1)).toEqual({ mode: expected })
  })

  it('resets the view like a double click: autoscale on, time scale back to default spacing', () => {
    make().resetView()
    expect(lib.priceScaleApplied.at(-1)).toEqual({ autoScale: true })
    expect(lib.resets).toBe(1)
  })

  it('does nothing after dispose', () => {
    const controller = make()
    controller.dispose()
    const before = lib.priceScaleApplied.length
    controller.setScaleMode('LOG')
    controller.resetView()
    controller.setVolumeVisible(false)
    expect(lib.priceScaleApplied.length).toBe(before)
    expect(lib.resets).toBe(0)
  })
})

describe('volume (05-B2)', () => {
  it('hides the strip and gives its space back to the price range', () => {
    const controller = make()
    controller.setVolumeVisible(false)
    expect(controller.isVolumeVisible()).toBe(false)
    expect(lib.series[1]?.options.visible).toBe(false)
    expect(lib.priceScaleApplied.at(-1)).toEqual({ scaleMargins: { top: 0.08, bottom: 0.05 } })
  })

  it('shows it again with the original margins', () => {
    const controller = make()
    controller.setVolumeVisible(false)
    controller.setVolumeVisible(true)
    expect(controller.isVolumeVisible()).toBe(true)
    expect(lib.series[1]?.options.visible).toBe(true)
    expect(lib.priceScaleApplied.at(-1)).toEqual({ scaleMargins: { top: 0.08, bottom: 0.28 } })
  })
})

describe('the volume strip has bounds (M5.197-M5.198)', () => {
  it('is a fixed share of the pane, between 15% and 40%, so it can never take the workspace', () => {
    make()
    const margins = (lib.chartOptions.rightPriceScale as { scaleMargins: { bottom: number } })
      .scaleMargins
    const strip = margins.bottom - 0.03 // the price scale keeps a 3% gap above the strip
    expect(strip).toBeGreaterThanOrEqual(0.15)
    expect(strip).toBeLessThanOrEqual(0.4)
  })
})

describe('theme (05-B18)', () => {
  const light = {
    ...FALLBACK_COLORS,
    background: '#ffffff',
    text: '#111111',
    grid: '#dddddd',
    up: '#008800',
    down: '#cc0000',
    volume: '#999999',
  }

  it('restyles the same chart through applyOptions: no new chart, no new series', () => {
    const controller = make()
    const seriesBefore = lib.series.length
    controller.applyColors(light)
    expect(lib.series.length).toBe(seriesBefore)
    const applied = lib.chartApplied.at(-1) as { layout: { textColor: string } }
    expect(applied.layout.textColor).toBe('#111111')
    expect(lib.series[0]?.options).toMatchObject({ upColor: '#008800', downColor: '#cc0000' })
    expect(lib.series[0]?.options).toMatchObject({
      wickUpColor: '#008800',
      wickDownColor: '#cc0000',
    })
    expect(lib.series[1]?.options.color).toBe('#999999')
  })

  it('repaints the drawings and redraws the volume bars in the new colours', () => {
    const controller = make()
    controller.setData([bar(0), bar(60)])
    const repaints = lib.primitivePalettes
    controller.applyColors(light)
    expect(lib.primitivePalettes).toBeGreaterThan(repaints)
    const volume = lib.series[1]?.data as { color?: string }[]
    expect(volume[0]?.color).toContain('0, 136, 0') // the new up colour, not the old one
  })

  it('recolours indicator lines that take their colour from the palette, and only those', () => {
    const controller = make()
    const plot = (key: string, color: string | null): IndicatorPlot => ({
      key,
      instanceId: key,
      kind: 'line',
      paneIndex: 0,
      data: [{ time: 60, value: 1 }],
      colorSlot: 1,
      color,
      lineWidth: null,
      title: key,
      label: key,
      outputKey: 'value',
      fixedRange: null,
      referenceLevels: [],
      onPriceScale: true,
    })
    controller.setIndicators([plot('palette', null), plot('own', '#123456')])
    const lines = lib.series.filter((s) => s.kind === 'line')
    expect(lines.map((l) => l.options.color)).toEqual([FALLBACK_COLORS.palette[1], '#123456'])
    controller.applyColors({ ...light, palette: ['#a', '#b', '#c', '#d', '#e'] })
    expect(lines.map((l) => l.options.color)).toEqual(['#b', '#123456'])
  })

  it('leaves the scale mode alone (it is not part of the colours)', () => {
    const controller = make()
    controller.setScaleMode('LOG')
    const before = lib.priceScaleApplied.length
    controller.applyColors(light)
    expect(lib.priceScaleApplied.length).toBe(before)
  })
})

describe('display zone (05-B14)', () => {
  it('formats labels in the zone and never touches the values', () => {
    const controller = make()
    controller.setDisplayZone('America/New_York')
    const options = lib.chartApplied.at(-1) as {
      localization: { timeFormatter: (t: unknown) => string }
      timeScale: { tickMarkFormatter: (t: unknown) => string }
    }
    const march9 = Date.UTC(2026, 2, 9, 14, 30) / 1000 // 10:30 New York (EDT)
    expect(options.timeScale.tickMarkFormatter(march9)).toBe('10:30')
    expect(options.localization.timeFormatter(march9)).toContain('10:30')
    controller.setDisplayZone('UTC')
    const utc = lib.chartApplied.at(-1) as typeof options
    expect(utc.timeScale.tickMarkFormatter(march9)).toBe('14:30')
  })

  it('passes a non-numeric time through as text', () => {
    make().setDisplayZone('UTC')
    const options = lib.chartApplied.at(-1) as {
      localization: { timeFormatter: (t: unknown) => string }
    }
    expect(options.localization.timeFormatter('2026-03-09')).toBe('2026-03-09')
  })
})

describe('initial frame (05-B15)', () => {
  it('shows the latest bars filling the width minus the right margin', () => {
    const controller = make()
    controller.setData([bar(0), bar(60)])
    controller.showLatestBars(120, false)
    expect(lib.timeScaleApplied.at(-1)).toEqual({
      rightOffsetPixels: 64,
      barSpacing: (800 - 64) / 120,
    })
    expect(lib.scrolled).toBe(1)
  })

  describe('the frame follows the size until the chart is touched', () => {
    const spacing = (): unknown =>
      (lib.timeScaleApplied.at(-1) as { barSpacing: number }).barSpacing
    const resize = (width: number): void => {
      lib.width = width
      lib.sizeListeners.forEach((listener) => listener())
    }

    it('is applied again at each new size, so the same data is always framed the same way', () => {
      const controller = make()
      controller.setData([bar(0)])
      controller.showLatestBars(120, false)
      expect(spacing()).toBe((800 - 64) / 120)
      resize(785) // a scrollbar appeared
      expect(spacing()).toBe((785 - 64) / 120)
      resize(900)
      expect(spacing()).toBe((900 - 64) / 120)
      expect(lib.scrolled).toBe(3) // and it stays at the newest bar
    })

    it.each(['pointerdown', 'wheel', 'touchstart', 'keydown'])(
      'stops once the person uses %s on the chart',
      (type) => {
        const controller = make()
        controller.setData([bar(0)])
        controller.showLatestBars(120, false)
        lib.element.dispatchEvent(new Event(type))
        const before = lib.timeScaleApplied.length
        resize(700)
        expect(lib.timeScaleApplied.length).toBe(before)
      },
    )

    it('stops when the view is reset', () => {
      const controller = make()
      controller.setData([bar(0)])
      controller.showLatestBars(120, false)
      controller.resetView()
      const before = lib.timeScaleApplied.length
      resize(700)
      expect(lib.timeScaleApplied.length).toBe(before)
    })

    it('does nothing before a frame was asked for, and nothing after the chart is gone', () => {
      const controller = make()
      controller.setData([bar(0)])
      resize(700)
      expect(lib.timeScaleApplied).toEqual([])
      controller.showLatestBars(120, false)
      controller.dispose()
      expect(lib.sizeListeners).toEqual([])
      const before = lib.timeScaleApplied.length
      lib.element.dispatchEvent(new Event('pointerdown'))
      expect(lib.timeScaleApplied.length).toBe(before)
    })
  })

  it('uses the smaller margin on a phone', () => {
    const controller = make()
    controller.setData([bar(0)])
    controller.showLatestBars(80, true)
    expect(lib.timeScaleApplied.at(-1)).toEqual({
      rightOffsetPixels: 32,
      barSpacing: (800 - 32) / 80,
    })
  })

  it('does nothing with no bars, and keeps a sane spacing in a pane narrower than the margin', () => {
    const controller = make()
    controller.showLatestBars(120, false)
    expect(lib.timeScaleApplied).toEqual([])
    controller.setData([bar(0)])
    lib.width = 40
    controller.showLatestBars(120, false)
    expect(lib.timeScaleApplied.at(-1)).toEqual({ rightOffsetPixels: 64, barSpacing: 6 })
  })

  it('never goes below one pixel per bar', () => {
    const controller = make()
    controller.setData([bar(0)])
    lib.width = 100
    controller.showLatestBars(100000, false)
    expect((lib.timeScaleApplied.at(-1) as { barSpacing: number }).barSpacing).toBe(1)
  })

  it('starts with the desktop margin from the first draw', () => {
    make()
    expect(lib.series.length).toBe(2)
  })
})

describe('data announcements (the OHLCV legend follows live bars)', () => {
  it('tell listeners after a load, an append, a revision of the newest bar and an older bar', () => {
    const controller = make()
    let told = 0
    controller.subscribeData(() => (told += 1))
    controller.setData([bar(0), bar(60)])
    expect(told).toBe(1)
    controller.update(bar(120), false) // a new bar
    controller.update(bar(120, '10.9'), false) // the newest bar revised
    expect(told).toBe(3)
    controller.update(bar(0, '10.1'), true) // an older bar revised
    expect(told).toBe(4)
  })

  it('let go of a listener, and tell nobody once the chart is gone', () => {
    const controller = make()
    let told = 0
    const release = controller.subscribeData(() => (told += 1))
    release()
    controller.setData([bar(0)])
    expect(told).toBe(0)
    controller.subscribeData(() => (told += 1))
    controller.dispose()
    controller.update(bar(60), false)
    expect(told).toBe(0)
  })
})

describe('what the chart holds', () => {
  it('finds the bar under a chart time and lists the exact closes', () => {
    const controller = make()
    controller.setData([bar(0, '10.10'), bar(60, '10.20')])
    expect(controller.barAt(60)?.close).toBe('10.20')
    expect(controller.barAt(61)).toBeNull()
    expect(controller.heldCloses()).toEqual(['10.10', '10.20'])
    expect(controller.latestBar()?.close).toBe('10.20')
    expect(make().latestBar()).toBeNull()
  })
})

describe('keyboard support (05-B8)', () => {
  function loaded(count = 10) {
    const controller = make()
    controller.setData(
      Array.from({ length: count }, (_, i) => bar(1_700_000_000 + i * 60, `${10 + i}.5`)),
    )
    return controller
  }

  it('lists the bars it holds by position', () => {
    const controller = loaded(3)
    expect(controller.barCount()).toBe(3)
    expect(controller.barAtIndex(0)?.close).toBe('10.5')
    expect(controller.barAtIndex(2)?.close).toBe('12.5')
    expect(controller.barAtIndex(3)).toBeNull()
    expect(controller.barAtIndex(-1)).toBeNull()
  })

  it('zooms in around the centre of the view and back out by the inverse step', () => {
    const controller = loaded()
    lib.logicalRange = { from: 0, to: 100 }
    controller.zoom('in')
    expect(lib.logicalSet.at(-1)).toEqual({ from: 10, to: 90 })
    lib.logicalRange = lib.logicalSet.at(-1)! // the library now shows the zoomed view
    controller.zoom('out')
    expect(lib.logicalSet.at(-1)).toEqual({ from: 0, to: 100 })
  })

  it('never zooms in past five bars, however often it is pressed', () => {
    const controller = loaded()
    lib.logicalRange = { from: 40, to: 46 }
    controller.zoom('in')
    const range = lib.logicalSet.at(-1)!
    expect(range.to - range.from).toBe(5)
    expect((range.from + range.to) / 2).toBe(43)
  })

  it('does nothing to the view when the library has no range yet', () => {
    const controller = loaded()
    controller.zoom('in')
    controller.ensureVisible(3)
    expect(lib.logicalSet).toEqual([])
  })

  it('moves the view only as far as needed to show a bar, and not at all when it is shown', () => {
    const controller = loaded(300)
    lib.logicalRange = { from: 100, to: 150 }
    controller.ensureVisible(120)
    expect(lib.logicalSet).toEqual([])
    controller.ensureVisible(80)
    expect(lib.logicalSet.at(-1)).toEqual({ from: 80, to: 130 })
    controller.ensureVisible(200)
    expect(lib.logicalSet.at(-1)).toEqual({ from: 150, to: 200 })
  })

  it('parks the crosshair on a bar at its close, and takes it away', () => {
    const controller = loaded(3)
    controller.highlightBar(1)
    const [price, time, series] = lib.crosshairSet.at(-1)!
    expect(price).toBe(11.5)
    expect(time).toBe(1_700_000_060)
    expect(series).toBeTruthy()
    controller.highlightBar(null)
    expect(lib.crosshairCleared).toBe(1)
    controller.highlightBar(99) // no such bar: the crosshair is cleared, not left on another bar
    expect(lib.crosshairCleared).toBe(2)
  })

  it('turns touch inertia off for people who ask for less motion, and back on', () => {
    const controller = loaded(1)
    controller.setReducedMotion(true)
    expect(lib.chartApplied.at(-1)).toEqual({ kineticScroll: { touch: false, mouse: false } })
    controller.setReducedMotion(false)
    expect(lib.chartApplied.at(-1)).toEqual({ kineticScroll: { touch: true, mouse: false } })
  })

  it('does nothing after dispose', () => {
    const controller = loaded(3)
    controller.dispose()
    lib.logicalRange = { from: 0, to: 100 }
    controller.zoom('in')
    controller.ensureVisible(500)
    controller.highlightBar(1)
    controller.highlightBar(null)
    controller.setReducedMotion(true)
    expect(lib.logicalSet).toEqual([])
    expect(lib.crosshairSet).toEqual([])
    expect(lib.crosshairCleared).toBe(0)
  })
})

describe('touch (05-B10, M5.92-M5.93)', () => {
  it('pans sideways with a finger, pinches to zoom, and leaves vertical drags to the page', () => {
    make()
    expect(lib.chartOptions.handleScroll).toEqual({
      mouseWheel: true,
      pressedMouseMove: true,
      horzTouchDrag: true,
      vertTouchDrag: false,
    })
    expect(lib.chartOptions.handleScale).toEqual({
      mouseWheel: true,
      pinch: true,
      axisPressedMouseMove: true,
    })
  })

  it('a long press tracks values until the next tap', () => {
    make()
    expect(lib.chartOptions.trackingMode).toEqual({ exitMode: 1 })
  })
})

describe('screenshot (05-03, M5.206)', () => {
  it('takes the picture from the library and from nowhere else', () => {
    const controller = make()
    const canvas = controller.takeScreenshot()
    expect(canvas).toBeInstanceOf(HTMLCanvasElement)
    expect(lib.shots).toBe(1)
    expect(lib.shotArgs).toEqual([[true, false]])
  })

  it('has no picture once the chart is gone', () => {
    const controller = make()
    controller.dispose()
    expect(controller.takeScreenshot()).toBeNull()
    expect(lib.shots).toBe(0)
  })
})
