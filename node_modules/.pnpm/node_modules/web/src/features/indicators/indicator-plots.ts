// M6.154-M6.164, M6.182-M6.186: turn a calculated series into what a chart draws, without a chart
// library. The chart layer never infers pane or scale from an indicator's name: it reads the
// rendering metadata the backend registry provides.
import type { components } from '../../api/schema'
import { nsToMilliseconds } from '../../lib/decimal'
import type { IndicatorDefinition } from './indicator-registry'

type Series = components['schemas']['IndicatorSeriesOut']
type Rendering = components['schemas']['RenderingOut']
type Plot = components['schemas']['PlotOut']

// Canonical UTC seconds: the same time coordinate the candles use (the M5 decision).
export function nsToChartSeconds(ns: string): number {
  return Math.floor(nsToMilliseconds(ns) / 1000)
}

export interface LineDatum {
  time: number
  value?: number // absent = an explicit whitespace point: the line breaks here (M6.185)
}

export interface HistogramDatum {
  time: number
  value?: number
  colorToken?: 'positive' | 'negative' // semantic tokens, never a trading signal (M6.186)
}

// Warm-up produces NO points (the series begins at its first valid time, and nothing is drawn as
// zero, M6.182). After the first value, an undefined point becomes whitespace so the line breaks
// instead of bridging or dropping to zero (M6.184-M6.185). Tainted points are still drawn: the pane
// shows a quality warning instead (M6.183).
export function linePoints(series: Series, outputKey: string): LineDatum[] {
  const result: LineDatum[] = []
  let started = false
  for (const point of series.points) {
    const value = point.values[outputKey]
    const time = nsToChartSeconds(point.time_ns)
    if (value === null || value === undefined) {
      if (started) result.push({ time })
      continue
    }
    started = true
    result.push({ time, value })
  }
  return result
}

export function histogramPoints(series: Series, outputKey: string): HistogramDatum[] {
  return linePoints(series, outputKey).map((datum) =>
    datum.value === undefined
      ? datum
      : { ...datum, colorToken: datum.value >= 0 ? ('positive' as const) : ('negative' as const) },
  )
}

export interface PlotDescriptor {
  outputKey: string
  plotType: Plot['plot_type']
  scalePolicy: Plot['scale_policy']
  data: LineDatum[] | HistogramDatum[]
}

export function plotDescriptors(series: Series, rendering: Rendering): PlotDescriptor[] {
  return rendering.plots.map((plot) => ({
    outputKey: plot.output_key,
    plotType: plot.plot_type,
    scalePolicy: plot.scale_policy,
    data:
      plot.plot_type === 'HISTOGRAM'
        ? histogramPoints(series, plot.output_key)
        : linePoints(series, plot.output_key),
  }))
}

export interface VisibleRange {
  min: number
  max: number
}

// M6.162-M6.163: a fixed visible range only for the bounded oscillators; everything else autoscales.
export function fixedRangeFor(scalePolicy: Plot['scale_policy']): VisibleRange | null {
  return scalePolicy === 'BOUNDED_0_100' ? { min: 0, max: 100 } : null
}

export function usesPriceScale(rendering: Rendering): boolean {
  return rendering.pane_policy === 'PRICE_OVERLAY'
}

// M6.164-M6.165: the reference lines to draw. The user's levels are STYLE state (they never
// recalculate anything); with none chosen the registry defaults apply.
export function referenceLines(
  rendering: Rendering,
  styleLevels: readonly number[] | null,
): number[] {
  const levels = styleLevels ?? rendering.reference_lines
  return [...new Set(levels.filter((level) => Number.isFinite(level)))].sort((a, b) => a - b)
}

// M6.183/M6.209: the pane header warning, or null when the data is clean.
export function qualityWarning(series: Series): string | null {
  if (series.error) return series.error
  if (series.quality.gap_quality === 'TAINTED_INPUT_GAP') {
    return 'Some values were calculated across a data gap.'
  }
  if (series.quality.contains_provisional_bar) return 'Includes a bar that is still forming.'
  if (series.quality.contains_revised_bar) return 'Includes a revised bar.'
  return null
}

// M6.233: short data is a normal answer; say how many bars are still needed.
export function warmupMessage(series: Series): string | null {
  const {
    first_valid_time_ns: first,
    bars_required: required,
    bars_available: available,
  } = series.warmup
  if (first !== null) return null
  return `Needs ${required} bars; ${available} available.`
}

export function seriesLabel(
  definition: IndicatorDefinition,
  parameters: Record<string, unknown>,
): string {
  const values = definition.parameters
    .map((param) => parameters[param.name])
    .filter((value) => value !== undefined && value !== null && typeof value !== 'boolean')
  const short = definition.indicator_id.toUpperCase()
  return values.length > 0 ? `${short} (${values.join(', ')})` : short
}
