import type { JSX } from 'react'
import type { MarketEvent } from '../../../services/events.service'
import { EventCard } from './event-card'

// M9.25: what the markers on the chart stand for. A marker is a canvas dot, which a keyboard or a
// screen reader cannot open, so every event is also listed here with the facts the spec asks a popup
// to show: the headline, who published it, the type, when it happened and when this app first knew,
// the linked companies, whether the item was later corrected or retracted, and the link to the source.
export function ChartEventsList({
  events,
  instrumentId,
}: {
  events: readonly MarketEvent[]
  instrumentId?: string
}): JSX.Element | null {
  if (events.length === 0) return null
  return (
    <details className="rounded-tp-md border border-tp-line bg-tp-panel px-3 py-2 text-sm">
      <summary className="tp-target cursor-pointer font-semibold text-tp-text">
        Events on this chart ({events.length})
      </summary>
      <p className="mt-2 text-xs text-tp-muted">
        Each event is marked on the bar that was open when this app first knew of it, not when it
        happened; a marker with a number stands for several events on one bar.
      </p>
      <ul aria-label="Events on this chart, newest first" className="mt-1 flex flex-col">
        {events.map((event) => (
          <EventCard
            key={event.event_id}
            event={event}
            {...(instrumentId ? { instrumentId } : {})}
          />
        ))}
      </ul>
    </details>
  )
}
