import { useId, useState, type JSX } from 'react'
import { formatInstant, formatSeconds } from '../../../lib/format-time'
import { formatPercent } from '../../../lib/format-percent'
import {
  useEventOutcomes,
  type EventOutcomes,
  type OutcomeReading,
} from '../../../services/events.service'

// M9.24: how the instrument's price moved after this event, from the stored bars, anchored at when
// this app first knew of the event. Loaded only when the section is opened. These are outcomes of the
// past, not a forecast, and a number that could not be measured says why instead of showing zero.
const TIMEFRAMES: readonly (readonly [number, string])[] = [
  [60, '1 minute'],
  [300, '5 minutes'],
  [900, '15 minutes'],
  [3600, '1 hour'],
  [86400, '1 day'],
]

const REASON: Record<string, string> = {
  NO_BAR_AFTER_EVENT: 'no bar after the event',
  BARS_LONGER_THAN_HORIZON: 'the bars are longer than this span',
  GAP_AT_HORIZON: 'no bar near that time (a gap, or it has not happened yet)',
  NO_BASELINE: 'too few earlier hours with bars to compare with',
  ZERO_BASELINE: 'the earlier hours had no volume or movement to compare with',
  TOO_FEW_BARS: 'too few bars in the hour after entry',
}

function reading(value: OutcomeReading, show: (v: number) => string): string {
  if (value.value !== null) return show(value.value)
  return `not measured: ${(value.reason && REASON[value.reason]) ?? value.reason ?? 'no reason given'}`
}

function Body({ data }: { data: EventOutcomes }): JSX.Element {
  if (data.unavailable_reason) {
    return <p>No price data to measure from: {data.unavailable_reason}.</p>
  }
  if (!data.entry) {
    return <p>No bar starts after this app knew of the event, so there is nothing to measure.</p>
  }
  const { entry, excursion } = data
  return (
    <div className="flex flex-col gap-2">
      <p>
        Measured from the open of the first bar after this app knew of the event:{' '}
        {formatInstant(entry.start)}, at {entry.price}
        {entry.delay_seconds > 0
          ? ` (${formatSeconds(entry.delay_seconds)} after it was known)`
          : ''}
        .
      </p>
      <table className="w-full max-w-sm text-left">
        <caption className="sr-only">Price change after the event, by span</caption>
        <tbody>
          {data.horizons.map((h) => (
            <tr key={h.label} className="border-t border-tp-line">
              <th scope="row" className="py-0.5 pr-3 font-semibold text-tp-text">
                {h.label}
              </th>
              <td className="tp-data py-0.5">{reading(h.result, formatPercent)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {excursion && (
        <p>
          Over the next 24 hours, for someone who bought at the entry: the highest price reached was{' '}
          {reading(excursion.max_favorable, formatPercent)} and the lowest{' '}
          {reading(excursion.max_adverse, formatPercent)}
          {excursion.complete
            ? '.'
            : ` (the bars cover ${formatSeconds(excursion.covered_seconds)} of the 24 hours, so this is partial).`}
        </p>
      )}
      <p>
        Volume in the hour after entry:{' '}
        {reading(data.volume_response.ratio, (v) => `${v.toFixed(1)}× the usual hour`)}. Movement:{' '}
        {reading(data.volatility_response.ratio, (v) => `${v.toFixed(1)}× the usual hour`)}.
      </p>
      {data.bars_truncated && (
        <p>There were more bars than one request returns, so the later spans may be cut short.</p>
      )}
      {!data.event_is_linked_to_instrument && (
        <p>This event is not tied to this instrument; the price is shown for comparison only.</p>
      )}
    </div>
  )
}

export function PriceResponse({
  eventId,
  instrumentId,
}: {
  eventId: string
  instrumentId: string
}): JSX.Element {
  const selectId = useId()
  // true from the first time the section is opened: it is measured then, and kept
  const [opened, setOpened] = useState(false)
  // hourly bars are the finest an instrument usually has stored; finer ones can be chosen
  const [timeframe, setTimeframe] = useState(3600)
  const query = useEventOutcomes(eventId, instrumentId, timeframe, opened)
  return (
    <details className="text-xs text-tp-text-2" onToggle={() => setOpened(true)}>
      <summary className="tp-target cursor-pointer">How price responded</summary>
      {opened && (
        <div className="mt-2 flex flex-col gap-2 rounded-tp-md border border-tp-line bg-tp-panel p-2">
          <div className="flex items-center gap-2">
            <label htmlFor={selectId} className="text-tp-muted">
              Bars
            </label>
            <select
              id={selectId}
              value={timeframe}
              onChange={(event) => setTimeframe(Number(event.target.value))}
              className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
            >
              {TIMEFRAMES.map(([seconds, label]) => (
                <option key={seconds} value={seconds}>
                  {label}
                </option>
              ))}
            </select>
          </div>
          {query.isPending && <p>Measuring…</p>}
          {query.isError && (
            <p>
              The price response could not be loaded.{' '}
              <button
                type="button"
                onClick={() => void query.refetch()}
                className="tp-target underline underline-offset-2"
              >
                Try again
              </button>
            </p>
          )}
          {query.isSuccess && <Body data={query.data} />}
          {query.isSuccess && (
            <details>
              <summary className="cursor-pointer text-tp-muted">How this is measured</summary>
              <ul className="mt-1 flex list-disc flex-col gap-1 pl-4">
                {query.data.definitions.map((definition) => (
                  <li key={definition}>{definition}</li>
                ))}
              </ul>
            </details>
          )}
        </div>
      )}
    </details>
  )
}
