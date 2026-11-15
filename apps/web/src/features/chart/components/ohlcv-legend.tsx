// M5.115-M5.118 (05-B4): one line with the open, high, low, close, volume and candle body of the bar
// under the chart's shared crosshair, or of the newest bar while the pointer is off the chart. It
// sits ABOVE the canvas so it never covers candles. It is not a live region (values change on every
// pointer move; announcing them would flood assistive technology) - the text can be read by moving
// to it, and the keyboard layer (05-B8) announces its own, separate, short messages.
//
// The pointer rate never reaches React directly: crosshair times are coalesced to one state change
// per animation frame, and the state lives HERE, so the page around the chart does not re-render.
import { useEffect, useMemo, useRef, useState, type JSX } from 'react'
import type { CanonicalChartBar } from '../chart-engine/chart.types'
import { EMPTY_FIELDS, legendFields } from '../chart-engine/chart-legend'
import { formatChartTime } from '../chart-engine/chart-time'

export interface LegendPort {
  subscribeCrosshair(listener: (time: number | null) => void): () => void
  // told whenever the chart's bars change (load, older history, a live bar)
  subscribeData(listener: () => void): () => void
  barAt(time: number): CanonicalChartBar | null
  latestBar(): CanonicalChartBar | null
}

export interface OhlcvLegendProps {
  port: LegendPort | null
  zone: string
  timeframeSeconds: number
  // the decimals every price keeps (zeros beyond them are padding and are not shown)
  minDecimals?: number
}

const DAY_SECONDS = 86_400

// Coalesces a stream of crosshair times to at most one state change per frame.
function useCoalescedCrosshair(port: LegendPort | null): number | null {
  const [time, setTime] = useState<number | null>(null)
  const pending = useRef<number | null>(null)
  const frame = useRef<number | null>(null)
  useEffect(() => {
    if (port === null) return undefined
    const flush = (): void => {
      frame.current = null
      setTime(pending.current)
    }
    const unsubscribe = port.subscribeCrosshair((next) => {
      pending.current = next
      if (frame.current === null) frame.current = requestAnimationFrame(flush)
    })
    return () => {
      unsubscribe()
      if (frame.current !== null) cancelAnimationFrame(frame.current)
      frame.current = null
      pending.current = null
      setTime(null)
    }
  }, [port])
  return time
}

// A number that changes (at most once a frame) whenever the chart's bars change, so the legend reads
// the newest bar again after a live update without the page around it rendering.
function useDataTick(port: LegendPort | null): number {
  const [tick, setTick] = useState(0)
  const frame = useRef<number | null>(null)
  useEffect(() => {
    if (port === null) return undefined
    const unsubscribe = port.subscribeData(() => {
      if (frame.current === null) {
        frame.current = requestAnimationFrame(() => {
          frame.current = null
          setTick((n) => n + 1)
        })
      }
    })
    return () => {
      unsubscribe()
      if (frame.current !== null) cancelAnimationFrame(frame.current)
      frame.current = null
    }
  }, [port])
  return tick
}

export function OhlcvLegend({
  port,
  zone,
  timeframeSeconds,
  minDecimals = 2,
}: OhlcvLegendProps): JSX.Element {
  const time = useCoalescedCrosshair(port)
  const dataTick = useDataTick(port)
  const fields = useMemo(() => {
    if (port === null) return EMPTY_FIELDS
    try {
      return legendFields(time === null ? port.latestBar() : port.barAt(time), minDecimals)
    } catch {
      return EMPTY_FIELDS // a chart that cannot answer is "no value", never a crash
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- dataTick re-reads the held bars
  }, [port, time, dataTick, minDecimals])
  const label =
    fields.timeSeconds === null
      ? ''
      : formatChartTime(
          fields.timeSeconds,
          zone,
          timeframeSeconds >= DAY_SECONDS ? 'date' : 'dateTime',
        )
  const cells: readonly (readonly [string, string, string, (string | undefined)?])[] = [
    ['O', 'Open', fields.open],
    ['H', 'High', fields.high],
    ['L', 'Low', fields.low],
    ['C', 'Close', fields.close],
    ['Vol', 'Volume', fields.volume, fields.volumeExact ?? undefined],
    ['Body', 'Close minus open', fields.body],
  ]
  return (
    <div
      role="group"
      aria-label="Price values"
      className="flex min-h-6 flex-wrap items-baseline gap-x-3 gap-y-1 text-sm tabular-nums text-tp-text-2"
    >
      <span className="text-tp-muted">
        {time === null ? 'Latest' : 'Bar'}
        {label === '' ? '' : ` ${label}`}
      </span>{' '}
      {cells.map(([name, title, value, exact]) => (
        <span key={name} title={exact}>
          <abbr title={title}>{name}</abbr> <span className="text-tp-text">{value}</span>{' '}
        </span>
      ))}
    </div>
  )
}
