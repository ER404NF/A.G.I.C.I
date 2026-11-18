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
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts'
import { barToLwcCandle, barToLwcVolume } from '../adapters/bar-to-lwc'
import type { CanonicalChartBar } from './chart.types'
import { placeEventMarkers, type MarkerEvent } from './chart-event-markers'
import type { IndicatorPlot } from './chart-indicators'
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
import { epochNsToChartSeconds } from './chart-time'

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

export class LwcChartController implements ChartControllerPort {
  private readonly chart: IChartApi
  private readonly candles: ISeriesApi<'Candlestick'>
  private readonly volume: ISeriesApi<'Histogram'>
  private readonly onRange: (report: RangeReport) => void
  private readonly colors: ChartColors
  private bars: CanonicalChartBar[] = []
  private indicatorSeries = new Map<string, ISeriesApi<'Line' | 'Histogram'>>()
  private readonly drawings: DrawingsPrimitive
  private markerEvents: readonly MarkerEvent[] = []
  private markerLayer: ISeriesMarkersPluginApi<Time> | null = null
  private disposed = false
  // kept so dispose can unsubscribe the very same function (M5.239 item 23)
  private readonly rangeHandler = (range: LogicalRange | null): void => this.report(range)

  constructor(container: HTMLElement, colors: ChartColors, onRange: (report: RangeReport) => void) {
    this.onRange = onRange
    this.colors = colors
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
      // keep the price range clear of the volume strip that sits under it
      rightPriceScale: {
        borderColor: colors.grid,
        scaleMargins: { top: 0.08, bottom: VOLUME_HEIGHT_FRACTION + 0.03 },
      },
      timeScale: { borderColor: colors.grid, timeVisible: true, secondsVisible: false },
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
  }

  setData(bars: readonly CanonicalChartBar[]): void {
    if (this.disposed) return
    this.bars = [...bars]
    this.render()
  }

  private render(): void {
    const bars = this.bars
    this.candles.setData(bars.map((bar) => ({ ...barToLwcCandle(bar), time: toTime(bar) })))
    this.volume.setData(bars.map((bar) => this.volumePoint(bar)))
    this.syncDrawingAxis()
    this.renderEventMarkers()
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
    this.candles.update({ ...barToLwcCandle(bar), time: toTime(bar) })
    this.volume.update(this.volumePoint(bar))
    this.syncDrawingAxis()
    this.renderEventMarkers()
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
    if (!this.disposed) this.drawings.setItems(items)
  }

  setDraftDrawing(draft: DrawingItem | null): void {
    if (!this.disposed) this.drawings.setDraft(draft)
  }

  setSelectedDrawing(id: string | null): void {
    if (!this.disposed) this.drawings.setSelected(id)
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
      listener(pointerOver && typeof param.time === 'number' ? param.time : null)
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
