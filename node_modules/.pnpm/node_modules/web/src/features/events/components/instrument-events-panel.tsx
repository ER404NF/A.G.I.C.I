import { Newspaper } from 'lucide-react'
import type { JSX } from 'react'
import { EmptyState } from '../../../components/ui/empty-state'
import { ErrorState } from '../../../components/ui/error-state'
import { Skeleton } from '../../../components/ui/skeleton'
import { useInstrumentEvents } from '../../../services/events.service'
import { EventCard } from './event-card'

// M9.36 / M9.26: the events tied to this instrument, newest first. Today they are SEC filings, tied
// to the company by the identifier the filing itself carries; the panel says so and never implies a
// news search by name or ticker.
export function InstrumentEventsPanel({ instrumentId }: { instrumentId: string }): JSX.Element {
  const query = useInstrumentEvents(instrumentId)
  const events = query.data?.pages.flatMap((page) => page.events) ?? []

  if (query.isPending) return <Skeleton className="h-24 w-full" />
  if (query.isError) {
    return (
      <ErrorState
        title="Events are unavailable"
        description="The events for this instrument could not be loaded. Nothing was changed."
        action={
          <button
            type="button"
            onClick={() => void query.refetch()}
            className="tp-target inline-flex items-center rounded-tp-md border border-tp-line-strong bg-tp-surface px-4 font-semibold text-tp-text"
          >
            Try again
          </button>
        }
      />
    )
  }
  if (events.length === 0) {
    return (
      <EmptyState
        icon={<Newspaper aria-hidden="true" className="h-10 w-10" />}
        title="No events recorded for this instrument"
        description="SEC filings appear here once they have been stored for the company and turned into events with “trading-platform news filings”."
      />
    )
  }
  return (
    <div className="flex flex-col gap-3">
      <p className="text-xs text-tp-muted">
        Events tied to this instrument or its company, newest first. “First known here” is when this
        app first knew of the event; it can be later than when the event happened.
      </p>
      <ul aria-label="Events, newest first" className="flex flex-col">
        {events.map((event) => (
          <EventCard key={event.event_id} event={event} instrumentId={instrumentId} />
        ))}
      </ul>
      {query.hasNextPage && (
        <button
          type="button"
          onClick={() => void query.fetchNextPage()}
          disabled={query.isFetchingNextPage}
          className="tp-target self-start rounded-tp-md border border-tp-line-strong bg-tp-surface px-4 font-semibold text-tp-text"
        >
          {query.isFetchingNextPage ? 'Loading…' : 'Show older events'}
        </button>
      )}
    </div>
  )
}
