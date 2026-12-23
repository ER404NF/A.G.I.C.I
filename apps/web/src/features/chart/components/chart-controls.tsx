// M5 DoD UX (05-B1, 05-B2, 05-B3, 05-B10, 05-B14): the controls that change HOW the chart shows the
// data it already holds: price scale, volume, session, time-zone labels, reset. Presentational: the
// page owns the state and calls the controller; this renders the choices and says why one is off.
import { useId, type JSX } from 'react'
import { useMediaQuery } from '../../../hooks/use-media-query'
import type {
  ChartPriceScaleMode,
  ChartSessionMode,
  DisplayTimezoneMode,
} from '../chart-engine/chart.types'
import type { ScaleAvailability } from '../chart-engine/chart-price-format'
import { sessionControlFor } from '../chart-engine/chart-controls-model'

const SCALE_LABELS: Readonly<Record<ChartPriceScaleMode, string>> = {
  PRICE: 'Price',
  LOG: 'Log',
  PERCENT: '%',
  INDEXED: 'Indexed',
}
const ZONE_LABELS: Readonly<Record<DisplayTimezoneMode, string>> = {
  EXCHANGE: 'Exchange time',
  LOCAL: 'My time',
  UTC: 'UTC',
}
const SESSION_LABELS: Readonly<Record<ChartSessionMode, string>> = {
  REGULAR_ONLY: 'Regular hours',
  EXTENDED: 'Extended hours',
  ALL_PROVIDER: 'As the source provides',
  CONTINUOUS: '24/7',
  REFERENCE_DAILY: 'Daily observations',
}

export interface ChartControlsProps {
  symbol: string
  instrumentType: string
  scaleMode: ChartPriceScaleMode
  scaleAvailability: Readonly<Record<ChartPriceScaleMode, ScaleAvailability>>
  onScaleMode: (mode: ChartPriceScaleMode) => void
  showVolume: boolean
  onShowVolume: (show: boolean) => void
  sessionMode: ChartSessionMode
  onSessionMode: (mode: ChartSessionMode) => void
  zoneMode: DisplayTimezoneMode
  onZoneMode: (mode: DisplayTimezoneMode) => void
  onReset: () => void
  // M5.206: save the chart as an image on this device
  onSaveImage?: () => void
}

function pressed(on: boolean): string {
  return on
    ? 'border-tp-accent bg-tp-accent text-tp-on-accent'
    : 'border-tp-line-strong bg-tp-surface text-tp-text'
}

export function ChartControls(props: ChartControlsProps): JSX.Element {
  const compact = useMediaQuery('(max-width: 639px)')
  const sessionId = useId()
  const zoneId = useId()
  const session = sessionControlFor(props.instrumentType)
  const body = (
    <div className="flex flex-wrap items-center gap-2">
      <div role="group" aria-label={`Price scale for ${props.symbol}`} className="flex gap-1">
        {(Object.keys(SCALE_LABELS) as ChartPriceScaleMode[]).map((mode) => {
          const availability = props.scaleAvailability[mode]
          return (
            <button
              key={mode}
              type="button"
              aria-pressed={props.scaleMode === mode}
              disabled={!availability.enabled}
              title={availability.reason ?? undefined}
              aria-description={availability.reason ?? undefined}
              onClick={() => props.onScaleMode(mode)}
              className={`tp-target rounded-tp-md border px-2 text-sm font-semibold disabled:opacity-50 ${pressed(props.scaleMode === mode)}`}
            >
              {SCALE_LABELS[mode]}
            </button>
          )
        })}
      </div>
      <button
        type="button"
        aria-pressed={props.showVolume}
        onClick={() => props.onShowVolume(!props.showVolume)}
        className={`tp-target rounded-tp-md border px-2 text-sm font-semibold ${pressed(props.showVolume)}`}
      >
        Volume
      </button>
      {session.kind === 'CHOICE' ? (
        <div role="group" aria-label="Session" className="flex gap-1">
          {session.modes.map((mode) => (
            <button
              key={mode}
              type="button"
              aria-pressed={props.sessionMode === mode}
              onClick={() => props.onSessionMode(mode)}
              className={`tp-target rounded-tp-md border px-2 text-sm font-semibold ${pressed(props.sessionMode === mode)}`}
            >
              {SESSION_LABELS[mode]}
            </button>
          ))}
        </div>
      ) : (
        <span id={sessionId} className="text-sm text-tp-text-2">
          Session:{' '}
          {props.instrumentType === 'FX_SPOT_PAIR'
            ? 'Open Monday to Friday, day and night'
            : SESSION_LABELS[session.mode]}
          <span className="sr-only"> (fixed for this market)</span>
        </span>
      )}
      <label htmlFor={zoneId} className="flex items-center gap-1 text-sm text-tp-text-2">
        Time labels
        <select
          id={zoneId}
          value={props.zoneMode}
          onChange={(event) => props.onZoneMode(event.target.value as DisplayTimezoneMode)}
          className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-1 text-sm text-tp-text"
        >
          {(Object.keys(ZONE_LABELS) as DisplayTimezoneMode[]).map((mode) => (
            <option key={mode} value={mode}>
              {ZONE_LABELS[mode]}
            </option>
          ))}
        </select>
      </label>
      <button
        type="button"
        onClick={props.onReset}
        className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-sm font-semibold text-tp-text"
      >
        Reset view
      </button>
      {props.onSaveImage !== undefined && (
        <button
          type="button"
          onClick={props.onSaveImage}
          className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-sm font-semibold text-tp-text"
        >
          Save image
        </button>
      )}
    </div>
  )
  // M5.158-M5.165: on a phone the options fold into one disclosure so the timeframes and the chart
  // keep the screen; nothing is removed, only folded.
  return compact ? (
    <details>
      <summary className="tp-target cursor-pointer text-sm font-semibold text-tp-text">
        Chart options
      </summary>
      <div className="mt-2">{body}</div>
    </details>
  ) : (
    body
  )
}
