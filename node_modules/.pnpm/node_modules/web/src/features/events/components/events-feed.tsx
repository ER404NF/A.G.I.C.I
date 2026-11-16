import { Newspaper } from 'lucide-react'
import { useId, useState, type JSX } from 'react'
import { EmptyState } from '../../../components/ui/empty-state'
import { ErrorState } from '../../../components/ui/error-state'
import { Skeleton } from '../../../components/ui/skeleton'
import { useEventsFeed } from '../../../services/events.service'
import { EVENT_TYPE_OPTIONS, eventTypeLabel, type EventTypeName } from '../labels'
import { EventCard } from './event-card'

// M9.26: every event, newest first, of one type if asked. An event is the real-world thing; the
// headlines are what was published about it, on the Headlines tab.
export function EventsFeed(): JSX.Element {
  const typeId = useId()
  const [eventType, setEventType] = useState<EventTypeName | null>(null)
  const query = useEventsFeed(eventType)
  const events = query.data?.pages.flatMap((page) => page.events) ?? []

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end gap-3 text-sm">
        <div className="flex flex-col gap-1">
          <label htmlFor={typeId} className="text-tp-muted">
            Type of event
          </label>
          <select
            id={typeId}
            value={eventType ?? ''}
            onChange={(event) => setEventType((event.target.value || null) as EventTypeName | null)}
            className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
          >
            <option value="">All types</option>
            {EVENT_TYPE_OPTIONS.map((type) => (
              <option key={type} value={type}>
                {eventTypeLabel(type)}
              </option>
            ))}
          </select>
        </div>
        {eventType && (
          <button
            type="button"
            onClick={() => setEventType(null)}
            className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-3 text-tp-text"
          >
            Clear filter
          </button>
        )}
      </div>

      {query.isPending && <Skeleton className="h-40 w-full" />}
      {query.isError && (
        <ErrorState
          title="Events are unavailable"
          description="The events could not be loaded. Nothing was changed."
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
      )}
      {query.isSuccess && events.length === 0 && (
        <EmptyState
          icon={<Newspaper aria-hidden="true" className="h-10 w-10" />}
          title={eventType ? 'No events of this type' : 'No events have been recorded yet'}
          description={
            eventType
              ? 'Try another type, or clear the filter.'
              : 'Events appear once filings have been turned into events with “trading-platform news filings”, or headlines typed with “trading-platform news classify”.'
          }
        />
      )}
      {events.length > 0 && (
        <>
          <ul aria-label="Events, newest first" className="flex flex-col">
            {events.map((event) => (
              <EventCard key={event.event_id} event={event} />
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
        </>
      )}
    </div>
  )
}
