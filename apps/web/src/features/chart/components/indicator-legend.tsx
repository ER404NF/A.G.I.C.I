// M6.179-M6.181: one line of indicator values that follows the chart's single shared crosshair (no
// second crosshair system, no per-line mouse listeners). It sits ABOVE the canvas so it never covers
// candles, and it is deliberately not a live region: values change on every pointer move, and
// announcing them would flood assistive technology (M6.275). The values are ordinary text, so they
// can be read by moving to them.
import { useEffect, useMemo, useState, type JSX } from 'react'
import type { IndicatorPlot } from '../chart-engine/chart-indicators'
import { legendRows, type LegendValue } from '../chart-engine/indicator-legend'

export interface CrosshairSource {
  subscribeCrosshair(listener: (time: number | null) => void): () => void
}

export interface IndicatorLegendProps {
  plots: readonly IndicatorPlot[]
  palette: readonly string[]
  crosshair: CrosshairSource | null
  // True once any indicator is chosen: the legend's line is held open (empty) while the
  // calculation is still on its way, so the chart does not jump down when the values arrive.
  reserveSpace: boolean
  priceDecimals?: number // of the instrument's price, for the lines on its scale
}

function Swatch({
  value,
  palette,
}: {
  value: LegendValue
  palette: readonly string[]
}): JSX.Element | null {
  if (value.signColoured) return null // a histogram is coloured by sign: no one swatch stands for it
  const color =
    value.color ?? palette[value.colorSlot % Math.max(palette.length, 1)] ?? 'currentColor'
  return (
    <span
      aria-hidden="true"
      className="inline-block size-2 self-center rounded-full"
      style={{ backgroundColor: color }}
    />
  )
}

export function IndicatorLegend({
  plots,
  palette,
  crosshair,
  reserveSpace,
  priceDecimals = 2,
}: IndicatorLegendProps): JSX.Element | null {
  const [time, setTime] = useState<number | null>(null)
  useEffect(() => {
    if (crosshair === null) return undefined
    return crosshair.subscribeCrosshair(setTime)
  }, [crosshair])
  const rows = useMemo(() => legendRows(plots, time, priceDecimals), [plots, time, priceDecimals])
  if (rows.length === 0) {
    return reserveSpace ? <div aria-hidden="true" className="min-h-5" /> : null
  }
  return (
    <div
      role="group"
      aria-label="Indicator values"
      className="flex min-h-5 flex-wrap gap-x-4 gap-y-1 text-sm tabular-nums text-tp-text-2"
    >
      {rows.map((row) => {
        const single = row.values.length === 1
        const only = row.values[0]
        return (
          <span key={row.instanceId} className="inline-flex items-baseline gap-1">
            {single && only !== undefined ? <Swatch value={only} palette={palette} /> : null}
            <span className="font-semibold text-tp-text">{row.label}</span>
            {row.values.map((value) => (
              <span key={value.outputKey} className="inline-flex items-baseline gap-1">
                {single ? null : <Swatch value={value} palette={palette} />}
                <span>
                  {' '}
                  {single ? '' : `${value.outputKey} `}
                  {value.text}
                </span>
              </span>
            ))}{' '}
          </span>
        )
      })}
    </div>
  )
}
