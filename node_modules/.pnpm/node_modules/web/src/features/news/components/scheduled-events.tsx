import { CalendarClock } from 'lucide-react'
import { useId, useState, type JSX } from 'react'
import { EmptyState } from '../../../components/ui/empty-state'
import { ErrorState } from '../../../components/ui/error-state'
import { Skeleton } from '../../../components/ui/skeleton'
import { formatInstant } from '../../../lib/format-time'
import { safeExternalUrl } from '../../../lib/safe-url'
import {
  useScheduledEvents,
  type ScheduleScope,
  type ScheduledEvent,
  type ScheduledRevision,
} from '../../../services/scheduled.service'
import { eventTypeLabel } from '../../events/labels'

const STATUS_LABEL: Record<string, string> = {
  CONFIRMED: 'Confirmed',
  EXPECTED: 'Expected',
  CANCELLED: 'Cancelled',
}

function statusLabel(status: string): string {
  return STATUS_LABEL[status] ?? status
}

// An exact moment, or a window: a window is never narrowed to its start.
function describeTiming(revision: ScheduledRevision): string {
  return revision.window_end
    ? `between ${formatInstant(revision.window_start)} and ${formatInstant(revision.window_end)}`
    : formatInstant(revision.window_start)
}

function sameTiming(a: ScheduledRevision, b: ScheduledRevision): boolean {
  return a.window_start === b.window_start && a.window_end === b.window_end
}

function ScheduledCard({ entry }: { entry: ScheduledEvent }): JSX.Element {
  const { current, history } = entry
  const previous = history.length > 1 ? history[history.length - 2] : undefined
  const link = safeExternalUrl(current.source_url)
  const moved = previous !== undefined && !sameTiming(previous, current)
  const restated = previous !== undefined && previous.status !== current.status
  return (
    <li className="flex flex-col gap-1 border-b border-tp-line py-3 last:border-b-0">
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <h3 className="font-semibold text-tp-text">{entry.title}</h3>
        <span className="rounded-tp-md border border-tp-line-strong px-2 text-xs text-tp-text-2">
          {statusLabel(current.status)}
        </span>
        {entry.expected_event_type && (
          <span className="rounded-tp-md border border-tp-line px-2 text-xs text-tp-muted">
            {eventTypeLabel(entry.expected_event_type)}
          </span>
        )}
      </div>
      <p className="text-sm text-tp-text">
        {current.status === 'CANCELLED' ? 'Was scheduled for ' : 'Scheduled for '}
        {describeTiming(current)}
        {current.time_precision === 'WINDOW' ? ' (a window, not a time)' : ''}
      </p>
      {entry.issuer_name && <p className="text-xs text-tp-text-2">About {entry.issuer_name}</p>}
      {moved && previous && (
        <p className="text-xs text-tp-text-2">Moved from {describeTiming(previous)}.</p>
      )}
      {restated && previous && (
        <p className="text-xs text-tp-text-2">
          Was {statusLabel(previous.status).toLowerCase()} before.
        </p>
      )}
      <p className="text-xs text-tp-muted">
        Source: {current.basis}
        {link && (
          <>
            {' '}
            <a
              href={link}
              target="_blank"
              rel="noopener noreferrer"
              className="underline underline-offset-2"
            >
              the page
            </a>
          </>
        )}
      </p>
      <p className="text-xs text-tp-muted">
        First recorded here {formatInstant(entry.first_recorded_at)}
        {history.length > 1 ? `; last changed ${formatInstant(current.observed_at)}` : ''}.
      </p>
      {current.note && <p className="text-xs text-tp-muted">Note: {current.note}</p>}
      {history.length > 1 && (
        <details className="text-xs text-tp-text-2">
          <summary className="cursor-pointer">History ({history.length} revisions)</summary>
          <ol aria-label={`History of ${entry.title}`} className="mt-1 flex flex-col gap-1 pl-4">
            {history.map((revision) => (
              <li key={revision.revision_number}>
                Revision {revision.revision_number}, recorded {formatInstant(revision.observed_at)}:{' '}
                {statusLabel(revision.status)}, {describeTiming(revision)}. Source: {revision.basis}
                {revision.note ? ` Note: ${revision.note}` : ''}
              </li>
            ))}
          </ol>
        </details>
      )}
    </li>
  )
}

// M9.22, M9.35: what is going to happen, soonest first, as this app recorded it. A date here is what
// a source said when it was recorded, not a promise: every earlier value is kept and shown.
export function ScheduledEvents(): JSX.Element {
  const scopeId = useId()
  const cancelledId = useId()
  const [scope, setScope] = useState<ScheduleScope>('upcoming')
  const [cancelled, setCancelled] = useState(false)
  const query = useScheduledEvents(scope, cancelled)
  const entries = query.data?.pages.flatMap((page) => page.scheduled_events) ?? []

  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-tp-text-2">
        The calendar as this app recorded it. A date is what a source said when it was recorded, not
        a promise; when a date moves, the earlier one is kept.
      </p>
      <div className="flex flex-wrap items-end gap-3 text-sm">
        <div className="flex flex-col gap-1">
          <label htmlFor={scopeId} className="text-tp-muted">
            Show
          </label>
          <select
            id={scopeId}
            value={scope}
            onChange={(event) => setScope(event.target.value as ScheduleScope)}
            className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
          >
            <option value="upcoming">Upcoming</option>
            <option value="recent">The last 30 days and upcoming</option>
          </select>
        </div>
        <label htmlFor={cancelledId} className="tp-target flex items-center gap-2 text-tp-text">
          <input
            id={cancelledId}
            type="checkbox"
            checked={cancelled}
            onChange={(event) => setCancelled(event.target.checked)}
          />
          Include cancelled
        </label>
      </div>

      {query.isPending && <Skeleton className="h-40 w-full" />}
      {query.isError && (
        <ErrorState
          title="The calendar is unavailable"
          description="The scheduled events could not be loaded. Nothing was changed."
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
      {query.isSuccess && entries.length === 0 && (
        <EmptyState
          icon={<CalendarClock aria-hidden="true" className="h-10 w-10" />}
          title={scope === 'upcoming' ? 'Nothing is scheduled' : 'Nothing scheduled or recent'}
          description="Entries appear once someone records them with “trading-platform news schedule add”. Nothing is guessed or fetched."
        />
      )}
      {entries.length > 0 && (
        <>
          <ul aria-label="Scheduled events, soonest first" className="flex flex-col">
            {entries.map((entry) => (
              <ScheduledCard key={entry.scheduled_event_id} entry={entry} />
            ))}
          </ul>
          {query.hasNextPage && (
            <button
              type="button"
              onClick={() => void query.fetchNextPage()}
              disabled={query.isFetchingNextPage}
              className="tp-target self-start rounded-tp-md border border-tp-line-strong bg-tp-surface px-4 font-semibold text-tp-text"
            >
              {query.isFetchingNextPage ? 'Loading…' : 'Show later entries'}
            </button>
          )}
        </>
      )}
    </div>
  )
}
