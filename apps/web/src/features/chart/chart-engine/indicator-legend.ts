// M6.179-M6.181, M6.260, M6.271: what the indicator legend shows. Pure. The values follow the M5
// shared crosshair (the bar under it) and fall back to the LATEST value when the pointer is off the
// chart (M6.179). A bar the indicator has no value for (warm-up, or an undefined point) shows no
// number at all, never a zero (M6.182).
import type { IndicatorPlot } from './chart-indicators'

export const NO_VALUE = '—'

export interface LegendValue {
  outputKey: string
  value: number | null
  text: string
  colorSlot: number // the palette slot this output's line uses on the chart
  color: string | null // a custom colour overrides the palette
  signColoured: boolean // histograms colour by sign, so no single swatch stands for them
}

export interface LegendRow {
  instanceId: string
  label: string
  values: LegendValue[]
}

// M6.260 asks for decimals by indicator type (RSI 2, price-like values at price precision, ROC 2-4,
// OBV a volume formatter). Plots do not yet carry their indicator type, so this is the one rule that
// serves them all: two decimals from 1 upward, four below 1. The underlying value is never rounded
// (the legend only formats what it shows). `priceDecimals` is given for a line on the price scale: a
// currency pair near 1.0677 shows its own decimals, because two would hide every movement.
export function formatLegendValue(value: number, priceDecimals = 2): string {
  const size = Math.abs(value)
  const decimals = value === 0 || size >= 10 ? 2 : size >= 1 ? priceDecimals : 4
  return value.toLocaleString('en-US', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })
}

interface Datum {
  time: number
  value?: number
}

// data is sorted by time; `time === null` means "no crosshair": the latest defined value.
function valueAt(data: readonly Datum[], time: number | null): number | null {
  if (time === null) {
    for (let i = data.length - 1; i >= 0; i -= 1) {
      const value = data[i]?.value
      if (value !== undefined) return value
    }
    return null
  }
  let low = 0
  let high = data.length - 1
  while (low <= high) {
    const mid = (low + high) >> 1
    const datum = data[mid]
    if (datum === undefined) return null
    if (datum.time === time) return datum.value ?? null
    if (datum.time < time) low = mid + 1
    else high = mid - 1
  }
  return null
}

// M6.274: the same values, as a sentence for the textual chart summary and the keyboard reading
// of one bar. `time === null` reads the latest defined values. A bar with no value says so in words
// (never a zero), and an output is named only when the indicator has several.
export function indicatorSentence(
  plots: readonly IndicatorPlot[],
  time: number | null,
  priceDecimals = 2,
): string {
  const rows = legendRows(plots, time, priceDecimals)
  if (rows.length === 0) return ''
  const parts = rows.map((row) => {
    const values = row.values.map((value) => {
      const text = value.value === null ? 'no value' : value.text
      return row.values.length === 1 ? text : `${value.outputKey} ${text}`
    })
    return `${row.label} ${values.join(', ')}`
  })
  return `Indicators: ${parts.join('; ')}.`
}

export function legendRows(
  plots: readonly IndicatorPlot[],
  time: number | null,
  priceDecimals = 2,
): LegendRow[] {
  const rows = new Map<string, LegendRow>()
  for (const plot of plots) {
    let row = rows.get(plot.instanceId)
    if (row === undefined) {
      row = { instanceId: plot.instanceId, label: plot.label, values: [] }
      rows.set(plot.instanceId, row)
    }
    const value = valueAt(plot.data, time)
    row.values.push({
      outputKey: plot.outputKey,
      value,
      text:
        value === null ? NO_VALUE : formatLegendValue(value, plot.onPriceScale ? priceDecimals : 2),
      colorSlot: plot.colorSlot,
      color: plot.color,
      signColoured: plot.kind === 'histogram',
    })
  }
  return [...rows.values()]
}
