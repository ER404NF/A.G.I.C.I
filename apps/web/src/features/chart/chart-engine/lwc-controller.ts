// M5.11-M5.13, M5.36: the ONLY file that talks to Lightweight Charts. It implements the
// library-independent `ChartControllerPort` and reports the visible range back as a `RangeReport`;
// every rule about WHEN to fetch, follow or anchor stays in `ChartSession`, so this stays thin.
//
// Coordinates are canonical UTC seconds (M5.164): time zones are applied to labels only, never to
// the values handed to the library.
import {
  CandlestickSeries,
  ColorType,
  createChart,
  createSeriesMarkers,
  CrosshairMode,
  HistogramSeries,
  LineSeries,
  type IChartApi,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type SeriesMarker,
  type LineWidth,
  type LogicalRange,
  type MouseEventParams,
  PriceScaleMode,
  TrackingModeExitMode,
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts'
import { barToLwcCandle, barToLwcVolume } from '../adapters/bar-to-lwc'
import type { CanonicalChartBar, ChartPriceScaleMode } from './chart.types'
import { placeEventMarkers, type MarkerEvent } from './chart-event-markers'
import type { IndicatorPlot } from './chart-indicators'
import { createPriceFormatter } from './chart-price-format'
import type { ChartControllerPort, RangeReport, VisibleRange } from './chart-session'
import { DrawingsPrimitive, type DrawingHit, type DrawingItem } from './lwc-drawings-primitive'
import { createTextMeasurer } from '../../drawings/drawing-canvas'
import type { DrawingPalette } from '../../drawings/drawing-projection'
import type { MagnetMode } from '../../drawings/drawing-snap'
import type {
  DrawingAnchor,
  DrawingTool,
  Point,
  PointerKind,
  Rect,
} from '../../drawings/drawing.types'
import { withAlpha } from '../../../lib/color'
import { decimalToChartNumber } from '../../../lib/decimal'
import { timed } from './chart-perf'
import { epochNsToChartSeconds, formatAxisTick, formatChartTime } from './chart-time'
import type { LwcLinePoint } from './chart-mode'

export interface ChartColors {
  background: string
  text: string
  grid: string
  up: string
  down: string
  volume: string
  palette: readonly string[] // one colour per indicator instance
}

// Resolved from the design tokens by the caller (M2 semantic tokens); the controller never picks a
// colour itself, so dark/light adaptation stays in one place.
export const FALLBACK_COLORS: ChartColors = {
  background: '#0f1115',
  text: '#c9d1d9',
  grid: '#1f2430',
  up: '#26a69a',
  down: '#ef5350',
  volume: '#5c6b7a',
  palette: ['#6aa5ff', '#f5b544', '#c58af9', '#4dd0e1', '#b8c1d4'],
}

// The drawing tools' colours come from the same resolved chart colours, so they follow the theme.
export function drawingPaletteFor(colors: ChartColors): DrawingPalette {
  const accent = colors.palette[0] ?? colors.text
  const warm = colors.palette[1] ?? accent
  return {
    line: accent,
    text: colors.text,
    textBackground: withAlpha(colors.background, 0.75),
    up: colors.up,
    down: colors.down,
    fib: warm,
    tokens: {
      accent,
      warning: warm,
      positive: colors.up,
      negative: colors.down,
      text: colors.text,
      'fib-default': warm,
    },
  }
}

const NS_PER_SECOND = 1_000_000_000n
const VOLUME_HEIGHT_FRACTION = 0.25
// Keyboard zoom: each press narrows the view to 80% or widens it to 125% (one step undoes the other).
const ZOOM_STEP_IN = 0.8
const ZOOM_STEP_OUT = 1.25
const MIN_VISIBLE_BARS = 5
const RIGHT_OFFSET_DESKTOP_PX = 64
const TOUCH_EVENTS = ['pointerdown', 'wheel', 'touchstart', 'keydown'] as const
const DRAWING_VIEW_TOUCH_EVENTS = ['touchmove', 'touchend'] as const
const RIGHT_OFFSET_MOBILE_PX = 32
const SCALE_MODES: Record<ChartPriceScaleMode, PriceScaleMode> = {
  PRICE: PriceScaleMode.Normal,
  LOG: PriceScaleMode.Logarithmic,
  PERCENT: PriceScaleMode.Percentage,
  INDEXED: PriceScaleMode.IndexedTo100,
}

// A daily bar can start 23 hours after the one before it (a clock change).
const DAILY_GAP_SECONDS = 23 * 3600

// The library's own default: the price axis shows cents until the data has more digits.
const AXIS_MIN_PRECISION = 2
const PRECISION_SAMPLE_BARS = 100

export class LwcChartController implements ChartControllerPort {
  private readonly chart: IChartApi
  private readonly container: HTMLElement
  private frame: { count: number; compact: boolean } | null = null
  private readonly dataListeners = new Set<() => void>()
  private readonly drawingViewListeners = new Set<() => void>()
  private readonly sizeHandler = (): void => {
    if (this.frame !== null && !this.disposed) this.applyFrame(this.frame.count, this.frame.compact)
    this.announceDrawingView()
  }
  // the first touch of the chart (pointer, wheel, finger, key) makes the view the person's own
  private readonly releaseFrame = (): void => {
    this.frame = null
  }
  // Lightweight Charts repaints continuously during a native pinch, but its logical-range callback
  // is not guaranteed for every intermediate frame. DOM overlays projected from the chart still
  // need the same invalidation cadence; touchend guarantees one final projection after the gesture.
  private readonly touchDrawingViewHandler = (): void => {
    this.announceDrawingView()
  }
  private readonly candles: ISeriesApi<'Candlestick'>
  private readonly volume: ISeriesApi<'Histogram'>
  private readonly onRange: (report: RangeReport) => void
  private colors: ChartColors
  private volumeVisible = true
  private bars: CanonicalChartBar[] = []
  private pricePrecision = AXIS_MIN_PRECISION
  private indicatorSeries = new Map<string, ISeriesApi<'Line' | 'Histogram'>>()
  private indicatorPlots: readonly IndicatorPlot[] = []
  private readonly drawings: DrawingsPrimitive
  private markerEvents: readonly MarkerEvent[] = []
  private markerLayer: ISeriesMarkersPluginApi<Time> | null = null
  private disposed = false
  // kept so dispose can unsubscribe the very same function (M5.239 item 23)
  private readonly rangeHandler = (range: LogicalRange | null): void => {
    this.report(range)
    this.announceDrawingView()
  }

  constructor(container: HTMLElement, colors: ChartColors, onRange: (report: RangeReport) => void) {
    this.onRange = onRange
    this.colors = colors
    this.container = container
    this.chart = createChart(container, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: colors.background },
        textColor: colors.text,
        // M5.3: the library's licence asks for TradingView's attribution; the logo meets it. The
        // default is already true, but a default can change, so the choice is written down.
        attributionLogo: true,
      },
      grid: { vertLines: { color: colors.grid }, horzLines: { color: colors.grid } },
      crosshair: { mode: CrosshairMode.Normal },
      // M5.92-M5.93 (05-B10): a finger pans the chart sideways and pinches to zoom, a long press
      // tracks values (the library's own tracking mode), and a vertical drag is left to the page so
      // the chart never traps a phone's scrolling
      handleScroll: {
        mouseWheel: true,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: false,
      },
      handleScale: { mouseWheel: true, pinch: true, axisPressedMouseMove: true },
      trackingMode: { exitMode: TrackingModeExitMode.OnNextTap },
      // keep the price range clear of the volume strip that sits under it
      rightPriceScale: {
        borderColor: colors.grid,
        scaleMargins: { top: 0.08, bottom: VOLUME_HEIGHT_FRACTION + 0.03 },
      },
      timeScale: {
        borderColor: colors.grid,
        timeVisible: true,
        secondsVisible: false,
        rightOffsetPixels: RIGHT_OFFSET_DESKTOP_PX,
      },
    })
    this.candles = this.chart.addSeries(CandlestickSeries, {
      upColor: colors.up,
      downColor: colors.down,
      borderVisible: false,
      wickUpColor: colors.up,
      wickDownColor: colors.down,
    })
    // Volume lives on its own overlay scale at the bottom of the pane, never on the price axis.
    this.volume = this.chart.addSeries(HistogramSeries, {
      color: colors.volume,
      priceFormat: { type: 'volume' },
      priceScaleId: 'volume',
      lastValueVisible: false,
      priceLineVisible: false,
    })
    this.chart
      .priceScale('volume')
      .applyOptions({ scaleMargins: { top: 1 - VOLUME_HEIGHT_FRACTION, bottom: 0 } })
    // M7: drawing tools are a primitive on the candlestick series, painted above everything else
    this.drawings = new DrawingsPrimitive({
      palette: drawingPaletteFor(colors),
      measureText: createTextMeasurer(),
    })
    this.candles.attachPrimitive(this.drawings)
    this.chart.timeScale().subscribeVisibleLogicalRangeChange(this.rangeHandler)
    this.chart.timeScale().subscribeSizeChange(this.sizeHandler)
    for (const type of TOUCH_EVENTS)
      container.addEventListener(type, this.releaseFrame, { passive: true })
    for (const type of DRAWING_VIEW_TOUCH_EVENTS)
      container.addEventListener(type, this.touchDrawingViewHandler, { passive: true })
  }

  setData(bars: readonly CanonicalChartBar[]): void {
    if (this.disposed) return
    this.bars = [...bars]
    this.fitPricePrecision(bars.slice(-PRECISION_SAMPLE_BARS), AXIS_MIN_PRECISION)
    this.render()
  }

  // M5.96: never a fixed two decimals. The axis shows the digits the prices have (a currency pair
  // has five), read from the newest bars; a live bar can only add digits.
  private fitPricePrecision(bars: readonly CanonicalChartBar[], least: number): void {
    const sampled = createPriceFormatter(
      { instrumentType: '' },
      bars.flatMap((bar) => [bar.open, bar.high, bar.low, bar.close]),
    )
    const precision = Math.max(least, sampled.precision)
    if (precision === this.pricePrecision) return
    this.pricePrecision = precision
    this.candles.applyOptions({
      priceFormat: { type: 'price', precision, minMove: 10 ** -precision },
    })
  }

  private render(): void {
    const bars = this.bars
    const candles = timed('convert', () =>
      bars.map((bar) => ({ ...barToLwcCandle(bar), time: toTime(bar) })),
    )
    const volumes = timed('convert-volume', () => bars.map((bar) => this.volumePoint(bar)))
    timed('setData', () => {
      this.candles.setData(candles)
      this.volume.setData(volumes)
    })
    this.syncDrawingAxis()
    this.renderEventMarkers()
    this.announceData()
    this.announceDrawingView()
  }

  // The chart's bars changed (a load, a prepend, a live bar): the OHLCV legend reads the newest again.
  subscribeData(listener: () => void): () => void {
    this.dataListeners.add(listener)
    return () => this.dataListeners.delete(listener)
  }

  private announceData(): void {
    for (const listener of [...this.dataListeners]) listener()
  }

  // M5.96-M5.102 (05-B1): the price scale mode. The library's own modes map one to one; whether a
  // mode may be offered for the data held is decided by `scaleModeAvailability`, not here.
  setScaleMode(mode: ChartPriceScaleMode): void {
    if (this.disposed) return
    this.chart.priceScale('right').applyOptions({ mode: SCALE_MODES[mode] })
    this.announceDrawingView()
  }

  // The library's double-click reset: price autoscale on, time scale back to its default spacing.
  resetView(): void {
    if (this.disposed) return
    this.frame = null
    this.chart.priceScale('right').applyOptions({ autoScale: true })
    this.chart.timeScale().resetTimeScale()
    this.announceDrawingView()
  }

  // M5 DoD UX volume (05-B2): the volume strip can be hidden; the price range then uses the space.
  setVolumeVisible(visible: boolean): void {
    if (this.disposed) return
    this.volumeVisible = visible
    this.volume.applyOptions({ visible })
    this.chart.priceScale('right').applyOptions({
      scaleMargins: { top: 0.08, bottom: visible ? VOLUME_HEIGHT_FRACTION + 0.03 : 0.05 },
    })
    this.announceDrawingView()
  }

  isVolumeVisible(): boolean {
    return this.volumeVisible
  }

  // M5 DoD Engine theme (05-B18): a theme change restyles the SAME chart; nothing is remounted, so the
  // scale mode, the viewport and the drawings stay as they are.
  applyColors(colors: ChartColors): void {
    if (this.disposed) return
    this.colors = colors
    this.chart.applyOptions({
      layout: {
        background: { type: ColorType.Solid, color: colors.background },
        textColor: colors.text,
      },
      grid: { vertLines: { color: colors.grid }, horzLines: { color: colors.grid } },
      rightPriceScale: { borderColor: colors.grid },
      timeScale: { borderColor: colors.grid },
    })
    this.candles.applyOptions({
      upColor: colors.up,
      downColor: colors.down,
      wickUpColor: colors.up,
      wickDownColor: colors.down,
    })
    this.volume.applyOptions({ color: colors.volume })
    this.drawings.setPalette(drawingPaletteFor(colors))
    // an indicator line without its own colour takes one from the palette, so it follows the theme
    for (const plot of this.indicatorPlots) {
      if (plot.kind === 'line') {
        this.indicatorSeries.get(plot.key)?.applyOptions({ color: this.lineColor(plot) })
      }
    }
    this.render() // volume bars carry their own colour
  }

  // M5.164 (05-B14): the display time zone changes LABELS only; the values handed to the library stay
  // canonical UTC seconds.
  setDisplayZone(zone: string): void {
    if (this.disposed) return
    this.chart.applyOptions({
      localization: {
        timeFormatter: (time: Time) =>
          typeof time === 'number' ? formatChartTime(time, zone, 'dateTime') : String(time),
      },
      timeScale: {
        tickMarkFormatter: (time: Time) =>
          typeof time === 'number' ? formatAxisTick(time, zone, this.hasDailyBars()) : String(time),
      },
    })
  }

  // Bars a day or more apart: the axis then names days, never a time of day.
  private hasDailyBars(): boolean {
    const last = this.bars.at(-1)
    const previous = this.bars.at(-2)
    if (last === undefined || previous === undefined) return false
    const gap = epochNsToChartSeconds(last.startNs) - epochNsToChartSeconds(previous.startNs)
    const first = this.bars[0]!
    const second = this.bars[1]!
    const firstGap = epochNsToChartSeconds(second.startNs) - epochNsToChartSeconds(first.startNs)
    return Math.min(gap, firstGap) >= DAILY_GAP_SECONDS
  }

  // M5.39-M5.40 (05-B15): after the first load the latest `count` bars fill the pane, with the
  // right-side margin in pixels (64 desktop, 32 mobile), instead of fitting every year the data holds.
  // The older buffer stays loaded; only the view is recent.
  //
  // The library learns of a new size a moment after the page changes (a scrollbar that appears with
  // the first bars, a panel that opens), so the frame is applied again at each new size until the
  // person touches the chart: the same data then always ends up framed the same way.
  showLatestBars(count: number, compact: boolean): void {
    if (this.disposed || this.bars.length === 0) return
    this.frame = { count, compact }
    this.applyFrame(count, compact)
  }

  private applyFrame(count: number, compact: boolean): void {
    const offset = compact ? RIGHT_OFFSET_MOBILE_PX : RIGHT_OFFSET_DESKTOP_PX
    const width = this.chart.timeScale().width()
    const barSpacing = width > offset ? Math.max(1, (width - offset) / Math.max(1, count)) : 6
    this.chart.timeScale().applyOptions({ rightOffsetPixels: offset, barSpacing })
    this.chart.timeScale().scrollToRealTime()
  }

  // The prices the chart holds, as the exact strings, for deciding which scale modes make sense.
  heldCloses(): string[] {
    return this.bars.map((bar) => bar.close)
  }

  // The newest bar held, for the legend when the pointer is off the chart; null when none.
  latestBar(): CanonicalChartBar | null {
    return this.bars[this.bars.length - 1] ?? null
  }

  // -- keyboard and motion support (05-B8) --------------------------------------------------------
  barCount(): number {
    return this.bars.length
  }

  barAtIndex(index: number): CanonicalChartBar | null {
    return this.bars[index] ?? null
  }

  // Zoom around the centre of what is shown, by changing the visible logical range (M5.91). The
  // range never narrows below MIN_VISIBLE_BARS, so a key held down cannot zoom into nothing.
  zoom(direction: 'in' | 'out'): void {
    if (this.disposed) return
    const scale = this.chart.timeScale()
    const range = scale.getVisibleLogicalRange()
    if (range === null) return
    const width = range.to - range.from
    const factor = direction === 'in' ? ZOOM_STEP_IN : ZOOM_STEP_OUT
    const next = Math.max(MIN_VISIBLE_BARS, width * factor)
    const centre = (range.from + range.to) / 2
    scale.setVisibleLogicalRange({ from: centre - next / 2, to: centre + next / 2 })
  }

  // Shifts the view just far enough that the bar at `index` is inside it (a bar's logical index is
  // its position among the held bars). Nothing moves when it is already visible.
  ensureVisible(index: number): void {
    if (this.disposed) return
    const scale = this.chart.timeScale()
    const range = scale.getVisibleLogicalRange()
    if (range === null) return
    if (index < range.from) {
      scale.setVisibleLogicalRange({ from: index, to: index + (range.to - range.from) })
    } else if (index > range.to) {
      scale.setVisibleLogicalRange({ from: index - (range.to - range.from), to: index })
    }
  }

  // The keyboard's own pointer: the library crosshair parked on one bar, so a sighted keyboard user
  // sees which bar is being read. `null` takes it away.
  highlightBar(index: number | null): void {
    if (this.disposed) return
    const bar = index === null ? null : (this.bars[index] ?? null)
    if (bar === null) {
      this.chart.clearCrosshairPosition()
      return
    }
    this.chart.setCrosshairPosition(decimalToChartNumber(bar.close), toTime(bar), this.candles)
  }

  // M5.206/M7.131 step 36: include the top layer so project-owned drawing primitives are part of the
  // exported image. The crosshair remains transient UI and is deliberately excluded.
  takeScreenshot(): HTMLCanvasElement | null {
    return this.disposed ? null : this.chart.takeScreenshot(true, false)
  }

  // prefers-reduced-motion: no inertia after a touch drag (the library animates nothing else).
  setReducedMotion(reduced: boolean): void {
    if (this.disposed) return
    this.chart.applyOptions({ kineticScroll: { touch: !reduced, mouse: false } })
  }

  // The bar under a chart time, for the legend; null when the chart holds no such bar.
  barAt(time: number): CanonicalChartBar | null {
    return this.bars.find((bar) => epochNsToChartSeconds(bar.startNs) === time) ?? null
  }

  // M9.25: events that became known on a bar. Placement is recomputed from the bars held now, so a
  // marker follows the data as older history is merged in or a new bar opens.
  setEventMarkers(events: readonly MarkerEvent[]): void {
    if (this.disposed) return
    this.markerEvents = events
    this.renderEventMarkers()
  }

  private renderEventMarkers(): void {
    const placed = placeEventMarkers(this.bars, this.markerEvents)
    const markers: SeriesMarker<Time>[] = placed.map((marker) => ({
      time: marker.timeSeconds as UTCTimestamp,
      position: 'aboveBar',
      shape: 'circle',
      color: this.colors.palette[0] ?? this.colors.text,
      // a stack shows how many; a lone event is a plain dot
      text: marker.count > 1 ? String(marker.count) : '',
      id: marker.barStartNs.toString(),
    }))
    if (this.markerLayer === null) this.markerLayer = createSeriesMarkers(this.candles, markers)
    else this.markerLayer.setMarkers(markers)
  }

  // A drawing's time is a canonical UTC time; the chart's horizontal axis is the bars it holds.
  private syncDrawingAxis(): void {
    const last = this.bars[this.bars.length - 1]
    this.drawings.setBars(
      this.bars.map((bar) => bar.startNs),
      last === undefined ? 0n : last.endNs - last.startNs,
    )
    // M7.43-M7.49: the same bars, kept separately so a magnet can snap a placed/dragged anchor's
    // price onto one of them without the drawings primitive depending on the chart's own bar type.
    this.drawings.setOhlcBars(this.bars)
  }

  update(bar: CanonicalChartBar, historical: boolean): void {
    if (this.disposed) return
    if (historical) {
      // The library only lets `update` touch the newest bar, so a revision of an older bar is a
      // controlled `setData` of the whole held window (M5.63-M5.66).
      const at = this.bars.findIndex((held) => held.startNs === bar.startNs)
      if (at === -1) return
      this.bars[at] = bar
      this.render()
      return
    }
    const last = this.bars[this.bars.length - 1]
    if (last !== undefined && last.startNs === bar.startNs) this.bars[this.bars.length - 1] = bar
    else this.bars.push(bar)
    this.fitPricePrecision([bar], this.pricePrecision)
    timed('update', () => {
      this.candles.update({ ...barToLwcCandle(bar), time: toTime(bar) })
      this.volume.update(this.volumePoint(bar))
      this.syncDrawingAxis()
      this.renderEventMarkers()
    })
    this.announceData()
    this.announceDrawingView()
  }

  restoreViewport(range: VisibleRange): void {
    if (this.disposed) return
    this.chart.timeScale().setVisibleRange({
      from: Number(range.fromNs / NS_PER_SECOND) as UTCTimestamp,
      to: Number(range.toNs / NS_PER_SECOND) as UTCTimestamp,
    })
  }

  scrollToRealtime(): void {
    if (this.disposed) return
    this.chart.timeScale().scrollToRealTime()
  }

  // Replace the indicator layer. Series are matched by their stable key, so a recalculation updates
  // data in place; a removed indicator's series is removed from the chart (no ghost lines).
  setIndicators(plots: readonly IndicatorPlot[]): void {
    if (this.disposed) return
    this.indicatorPlots = plots
    const wanted = new Set(plots.map((plot) => plot.key))
    for (const [key, series] of this.indicatorSeries) {
      if (!wanted.has(key)) {
        this.chart.removeSeries(series)
        this.indicatorSeries.delete(key)
      }
    }
    for (const plot of plots) {
      let series = this.indicatorSeries.get(plot.key)
      if (series === undefined) {
        series = this.createIndicatorSeries(plot)
        this.indicatorSeries.set(plot.key, series)
      } else {
        // The series is reused across a recalculation (same instance, e.g. only its parameters or
        // style changed): title, colour and width must all be refreshed too, or a renamed
        // indicator, or a style edit, would keep showing its old look on the chart forever (found
        // the same way for the title: a stale badge in a real screenshot, not a unit test).
        series.applyOptions(
          plot.kind === 'line'
            ? { title: plot.title, color: this.lineColor(plot), lineWidth: this.lineWidth(plot) }
            : { title: plot.title },
        )
      }
      series.setData(this.indicatorData(plot) as never)
    }
    // whole panes are sized by the library; keep the price pane dominant
    const panes = this.chart.panes()
    panes[0]?.setStretchFactor(3)
    for (const pane of panes.slice(1)) pane.setStretchFactor(1)
    this.announceDrawingView()
  }

  // M6.172 `style.color`: an explicit override wins; otherwise indicators are told apart by their
  // palette slot, the same way before per-instance colour existed.
  private lineColor(plot: IndicatorPlot): string {
    return (
      plot.color ??
      this.colors.palette[plot.colorSlot % this.colors.palette.length] ??
      this.colors.text
    )
  }

  // M6.172 `style.line_width`: clamped into the library's own 1-4 range rather than rejected, since
  // the server already validated it as a plain int with no bounds of its own.
  private lineWidth(plot: IndicatorPlot): LineWidth {
    if (plot.lineWidth === null) return 2
    const rounded = Math.round(plot.lineWidth)
    if (rounded <= 1) return 1
    if (rounded >= 4) return 4
    return rounded as LineWidth
  }

  private createIndicatorSeries(plot: IndicatorPlot): ISeriesApi<'Line' | 'Histogram'> {
    if (plot.kind === 'histogram') {
      return this.chart.addSeries(
        HistogramSeries,
        { title: plot.title, priceLineVisible: false, lastValueVisible: false },
        plot.paneIndex,
      )
    }
    const fixed = plot.fixedRange
    const series = this.chart.addSeries(
      LineSeries,
      {
        color: this.lineColor(plot),
        lineWidth: this.lineWidth(plot),
        title: plot.title,
        priceLineVisible: false,
        lastValueVisible: !plot.onPriceScale,
        crosshairMarkerVisible: false,
        ...(fixed === null
          ? {}
          : {
              autoscaleInfoProvider: () => ({
                priceRange: { minValue: fixed.min, maxValue: fixed.max },
              }),
            }),
      },
      plot.paneIndex,
    )
    for (const level of plot.referenceLevels) {
      series.createPriceLine({
        price: level,
        color: this.colors.grid,
        lineWidth: 1,
        lineStyle: 2,
        axisLabelVisible: false,
        title: '',
      })
    }
    return series
  }

  private indicatorData(plot: IndicatorPlot): unknown[] {
    if (plot.kind !== 'histogram') return plot.data
    return (plot.data as { time: number; value?: number; colorToken?: string }[]).map((datum) => ({
      time: datum.time,
      ...(datum.value === undefined ? {} : { value: datum.value }),
      ...(datum.colorToken === undefined
        ? {}
        : {
            color: withAlpha(
              datum.colorToken === 'positive' ? this.colors.up : this.colors.down,
              0.7,
            ),
          }),
    }))
  }

  // -- drawing tools (M7): the app owns the drawings; the chart only paints and answers the pointer ----
  setDrawings(items: readonly DrawingItem[]): void {
    if (!this.disposed) {
      this.drawings.setItems(items)
      this.announceDrawingView()
    }
  }

  setDraftDrawing(draft: DrawingItem | null): void {
    if (!this.disposed) {
      this.drawings.setDraft(draft)
      this.announceDrawingView()
    }
  }

  setSelectedDrawing(id: string | null): void {
    if (!this.disposed) {
      this.drawings.setSelected(id)
      this.announceDrawingView()
    }
  }

  hitTestDrawing(point: Point, pointer: PointerKind = 'mouse'): DrawingHit | null {
    return this.disposed ? null : this.drawings.drawingAt(point, pointer)
  }

  anchorAt(
    point: Point,
    tool: DrawingTool,
    pointerKind: PointerKind = 'mouse',
    modifierHeld = false,
  ) {
    return this.disposed ? null : this.drawings.anchorAt(point, tool, pointerKind, modifierHeld)
  }

  setMagnetMode(mode: MagnetMode): void {
    if (!this.disposed) this.drawings.setMagnetMode(mode)
  }

  projectAnchor(anchor: DrawingAnchor): Point | null {
    return this.disposed ? null : this.drawings.projectAnchor(anchor)
  }

  paneRect(): Rect {
    return this.drawings.paneRect()
  }

  subscribeDrawingView(listener: () => void): () => void {
    if (this.disposed) return () => undefined
    this.drawingViewListeners.add(listener)
    return () => this.drawingViewListeners.delete(listener)
  }

  private announceDrawingView(): void {
    if (this.disposed) return
    for (const listener of [...this.drawingViewListeners]) listener()
  }

  // The chart's own event surface, for the pointer layer. The chart canvas is where clicks land.
  chartElement(): HTMLElement {
    return this.chart.chartElement()
  }

  // M6.181/M6.271: the chart's ONE crosshair, as the chart time (UTC seconds) of the bar under it, or
  // null when the pointer is not on the chart. The library also moves its crosshair on its own (e.g.
  // from a saved origin when data loads), and that event carries a real-looking time the user never
  // pointed at (found live: the legend showed an old bar's values until the first hover). So a time
  // is only passed on while the pointer is actually over the chart - one pointer listener pair on the
  // chart element, not one per line - and "leaving" is reported as null.
  subscribeCrosshair(listener: (time: number | null) => void): () => void {
    const element = this.chart.chartElement()
    let pointerOver = false
    const onMove = (): void => {
      pointerOver = true
    }
    const onLeave = (): void => {
      pointerOver = false
      listener(null)
    }
    const handler = (param: MouseEventParams<Time>): void => {
      timed('crosshair', () =>
        listener(pointerOver && typeof param.time === 'number' ? param.time : null),
      )
    }
    element.addEventListener('pointermove', onMove)
    element.addEventListener('pointerleave', onLeave)
    this.chart.subscribeCrosshairMove(handler)
    return () => {
      element.removeEventListener('pointermove', onMove)
      element.removeEventListener('pointerleave', onLeave)
      if (!this.disposed) this.chart.unsubscribeCrosshairMove(handler)
    }
  }

  // Pan and zoom are switched off while a drawing is being dragged, so one gesture does one thing.
  setInteractive(enabled: boolean): void {
    if (this.disposed) return
    this.chart.applyOptions({ handleScroll: enabled, handleScale: enabled })
  }

  dispose(): void {
    if (this.disposed) return
    this.disposed = true
    this.chart.timeScale().unsubscribeVisibleLogicalRangeChange(this.rangeHandler)
    this.chart.timeScale().unsubscribeSizeChange(this.sizeHandler)
    this.drawingViewListeners.clear()
    for (const type of TOUCH_EVENTS) this.container.removeEventListener(type, this.releaseFrame)
    for (const type of DRAWING_VIEW_TOUCH_EVENTS)
      this.container.removeEventListener(type, this.touchDrawingViewHandler)
    this.chart.remove()
  }

  // Volume takes the direction of its candle (a close at or above the open is "up"); a missing
  // volume stays a whitespace point with no colour.
  private volumePoint(bar: CanonicalChartBar) {
    const point = { ...barToLwcVolume(bar), time: toTime(bar) }
    if (!('value' in point)) return point
    const up = decimalToChartNumber(bar.close) >= decimalToChartNumber(bar.open)
    return { ...point, color: withAlpha(up ? this.colors.up : this.colors.down, 0.55) }
  }

  private report(logical: LogicalRange | null): void {
    if (this.disposed || logical === null) return
    const inRange = this.candles.barsInLogicalRange(logical)
    const time = this.chart.timeScale().getVisibleRange()
    if (inRange === null || time === null) return
    const from = time.from as number
    const to = time.to as number
    this.onRange({
      barsBefore: Math.max(0, inRange.barsBefore),
      barsAfter: Math.max(0, inRange.barsAfter),
      visibleBars: Math.max(1, Math.round(logical.to - logical.from)),
      range: { fromNs: BigInt(from) * NS_PER_SECOND, toNs: BigInt(to) * NS_PER_SECOND },
    })
  }
}

function toTime(bar: CanonicalChartBar): UTCTimestamp {
  return epochNsToChartSeconds(bar.startNs) as UTCTimestamp
}

// kept as a re-export: existing callers and tests import it from here
export { withAlpha }

// -- reference line (M5.119-M5.122, 05-B9) -----------------------------------------------------------
// A dated reference series (an ECB rate) is a LINE of one value per observation DATE: no candles, no
// volume, no session, and no invented time of day. The time handed to the library is the date.

function businessDayText(time: Time | undefined): string | null {
  if (typeof time === 'string') return time
  if (typeof time === 'object' && time !== null) {
    const pad = (n: number): string => String(n).padStart(2, '0')
    return `${time.year}-${pad(time.month)}-${pad(time.day)}`
  }
  return null
}

export class LwcLineController {
  private readonly chart: IChartApi
  private readonly line: ISeriesApi<'Line'>
  private points: LwcLinePoint[] = []
  private disposed = false

  constructor(container: HTMLElement, colors: ChartColors) {
    this.chart = createChart(container, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: colors.background },
        textColor: colors.text,
        attributionLogo: true, // the library's attribution, as on the market chart
      },
      grid: { vertLines: { color: colors.grid }, horzLines: { color: colors.grid } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: colors.grid },
      timeScale: { borderColor: colors.grid, timeVisible: false },
    })
    this.line = this.chart.addSeries(LineSeries, {
      color: colors.palette[0] ?? colors.text,
      lineWidth: 2,
    })
  }

  // The points are in date order. A date with no value is simply absent: the line has a gap there,
  // never a zero and never a carried-forward value.
  setPoints(points: readonly LwcLinePoint[]): void {
    if (this.disposed) return
    this.points = [...points]
    this.line.setData(
      this.points.map((point) => ({ time: point.time as Time, value: point.value })),
    )
    this.chart.timeScale().fitContent()
  }

  pointCount(): number {
    return this.points.length
  }

  pointAtIndex(index: number): LwcLinePoint | null {
    return this.points[index] ?? null
  }

  pointAtDate(date: string): LwcLinePoint | null {
    return this.points.find((point) => point.time === date) ?? null
  }

  latestPoint(): LwcLinePoint | null {
    return this.points[this.points.length - 1] ?? null
  }

  // Price or log only: a percentage scale of a rate would be a different claim.
  setScaleMode(mode: 'PRICE' | 'LOG'): void {
    if (this.disposed) return
    this.chart.priceScale('right').applyOptions({
      mode: mode === 'LOG' ? PriceScaleMode.Logarithmic : PriceScaleMode.Normal,
    })
  }

  resetView(): void {
    if (this.disposed) return
    this.chart.priceScale('right').applyOptions({ autoScale: true })
    this.chart.timeScale().fitContent()
  }

  applyColors(colors: ChartColors): void {
    if (this.disposed) return
    this.chart.applyOptions({
      layout: {
        background: { type: ColorType.Solid, color: colors.background },
        textColor: colors.text,
      },
      grid: { vertLines: { color: colors.grid }, horzLines: { color: colors.grid } },
    })
    this.line.applyOptions({ color: colors.palette[0] ?? colors.text })
  }

  takeScreenshot(): HTMLCanvasElement | null {
    return this.disposed ? null : this.chart.takeScreenshot(true, false)
  }

  // The chart's one crosshair as the observation date under it (null when the pointer is off the
  // chart), with the same guard as the market chart: the library also moves its crosshair on its own.
  subscribeCrosshair(listener: (date: string | null) => void): () => void {
    const element = this.chart.chartElement()
    let pointerOver = false
    const onMove = (): void => {
      pointerOver = true
    }
    const onLeave = (): void => {
      pointerOver = false
      listener(null)
    }
    const handler = (param: MouseEventParams<Time>): void => {
      listener(pointerOver ? businessDayText(param.time) : null)
    }
    element.addEventListener('pointermove', onMove)
    element.addEventListener('pointerleave', onLeave)
    this.chart.subscribeCrosshairMove(handler)
    return () => {
      element.removeEventListener('pointermove', onMove)
      element.removeEventListener('pointerleave', onLeave)
      if (!this.disposed) this.chart.unsubscribeCrosshairMove(handler)
    }
  }

  // The keyboard's position marker, as on the market chart.
  highlightPoint(index: number | null): void {
    if (this.disposed) return
    const point = index === null ? null : (this.points[index] ?? null)
    if (point === null) {
      this.chart.clearCrosshairPosition()
      return
    }
    this.chart.setCrosshairPosition(point.value, point.time as Time, this.line)
  }

  ensureVisible(index: number): void {
    if (this.disposed) return
    const scale = this.chart.timeScale()
    const range = scale.getVisibleLogicalRange()
    if (range === null) return
    if (index < range.from) {
      scale.setVisibleLogicalRange({ from: index, to: index + (range.to - range.from) })
    } else if (index > range.to) {
      scale.setVisibleLogicalRange({ from: index - (range.to - range.from), to: index })
    }
  }

  zoom(direction: 'in' | 'out'): void {
    if (this.disposed) return
    const scale = this.chart.timeScale()
    const range = scale.getVisibleLogicalRange()
    if (range === null) return
    const width = range.to - range.from
    const next = Math.max(
      MIN_VISIBLE_BARS,
      width * (direction === 'in' ? ZOOM_STEP_IN : ZOOM_STEP_OUT),
    )
    const centre = (range.from + range.to) / 2
    scale.setVisibleLogicalRange({ from: centre - next / 2, to: centre + next / 2 })
  }

  dispose(): void {
    if (this.disposed) return
    this.disposed = true
    this.chart.remove()
  }
}
