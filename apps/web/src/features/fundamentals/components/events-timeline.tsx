import { useState, type JSX } from 'react'
import { useIssuerEvents, type CompanyEvent } from '../../../services/fundamentals.service'
import { ErrorState } from '../../../components/ui/error-state'
import { Skeleton } from '../../../components/ui/skeleton'
import { formatInstant } from '../format'
import { safeExternalUrl } from '../safe-url'

const PAGE = 25

// An 8-K reports an event, not a period: its "report date" is the day the event happened, so it
// is labelled as an event date rather than as a period the filing covers.
function dateLabel(event: CompanyEvent): string | null {
  if (!event.effective_date) return null
  const form = event.payload?.form
  const reportsAnEvent = typeof form === 'string' && form.startsWith('8-K')
  return reportsAnEvent
    ? `Event date ${event.effective_date}. `
    : `Covers period ending ${event.effective_date}. `
}

function EventItem({ event }: { event: CompanyEvent }): JSX.Element {
  const link = safeExternalUrl(event.source_url)
  // The announcement time when the source gave one; otherwise the moment we first saw it, said so.
  const when = event.occurred_at ?? event.observed_at
  return (
    <li className="flex flex-col gap-0.5 border-t border-tp-line py-2 text-sm">
      <div className="flex flex-wrap items-baseline gap-x-2">
        <span className="tp-data rounded-tp-sm border border-tp-line-strong px-1 text-xs font-semibold text-tp-text-2">
          {event.source}
        </span>
        <span className="font-semibold text-tp-text">{event.title ?? event.event_type}</span>
        <time dateTime={when} className="tp-data text-tp-muted">
          {formatInstant(when)}
          {event.occurred_at ? '' : ' (first seen)'}
        </time>
      </div>
      {event.summary && <p className="text-tp-text-2">{event.summary}</p>}
      <p className="text-xs text-tp-muted">
        {dateLabel(event)}
        First seen by this app {formatInstant(event.observed_at)}.{' '}
        {link && (
          <a
            href={link}
            target="_blank"
            rel="noopener noreferrer"
            className="text-tp-accent underline"
          >
            Open the source
            <span className="sr-only"> for {event.title ?? event.event_type}</span>
          </a>
        )}
      </p>
    </li>
  )
}

// M8.82: one chronological list. SEC filings today; news (M9) will join it with its own badge.
export function EventsTimeline({ issuerId }: { issuerId: string }): JSX.Element {
  const [limit, setLimit] = useState(PAGE)
  const query = useIssuerEvents(issuerId, limit)

  if (query.isPending) return <Skeleton className="h-24 w-full" />
  if (query.isError) {
    return (
      <ErrorState
        title="Events are unavailable"
        description="Try again in a moment. Nothing was changed."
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
  if (query.data.events.length === 0) {
    return (
      <p className="text-sm text-tp-text-2">
        No events yet. SEC filings show up here once this company&apos;s submissions are loaded.
      </p>
    )
  }
  return (
    <div className="flex flex-col gap-2">
      <ol aria-label="Company events, newest first">
        {query.data.events.map((event) => (
          <EventItem key={event.event_id} event={event} />
        ))}
      </ol>
      <p className="text-xs text-tp-muted">
        Showing {query.data.events.length} of {query.data.total}.
      </p>
      {query.data.total > query.data.events.length && (
        <button
          type="button"
          onClick={() => setLimit((current) => current + PAGE)}
          className="tp-target self-start rounded-tp-md border border-tp-line-strong bg-tp-surface px-4 font-semibold text-tp-text"
        >
          Show more
        </button>
      )}
    </div>
  )
}
