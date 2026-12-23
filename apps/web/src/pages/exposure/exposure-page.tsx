import { useState, type JSX } from 'react'
import { Button } from '../../components/ui/button'
import { ErrorState } from '../../components/ui/error-state'
import { Skeleton } from '../../components/ui/skeleton'
import { usePageTitle } from '../../hooks/use-page-title'
import { formatInstant } from '../../lib/format-time'
import {
  errorText,
  isBusy,
  useExposureEvents,
  useExposureStatus,
  type EventKind,
  type ExposureEvent,
  type ExposureStatus,
} from '../../services/exposure.service'
import { EventView, EvidenceTag } from './event-view'
import { HoldingsPanel } from './holdings-panel'
import { Panel, SELECT } from './panel'
import { SourcesPanel, TurnOn } from './sources-panel'
import { KINDS } from './wording'

// ADR-0105. Which US industrial sites an event reached, who owns them, and which of the user's own
// holdings that touches. The answer is worked out on this computer.
export function ExposurePage(): JSX.Element {
  usePageTitle('Exposure')
  const status = useExposureStatus()
  return (
    <div className="mx-auto flex max-w-[960px] flex-col gap-4 p-6">
      <h1 className="text-2xl font-semibold text-tp-text">Physical exposure</h1>
      <p className="text-tp-text-2">
        When an earthquake or severe weather hits the United States, see which large industrial and
        energy sites it reached, who owns them, and which of your holdings that touches.
      </p>
      {status.isPending && <Skeleton className="h-40 w-full" />}
      {status.isError && !status.data && (
        <ErrorState
          title="Physical exposure is not available"
          description={errorText(status.error)}
          action={<Button onClick={() => void status.refetch()}>Try again</Button>}
        />
      )}
      {status.data && <Content status={status.data} />}
    </div>
  )
}

function Content({ status }: { status: ExposureStatus }): JSX.Element {
  // Saved events stay readable while the feature is off; only collecting stops.
  const hasData = status.facility_years.length > 0
  const late = status.sources.filter((source) => source.stale || source.last_error)
  return (
    <>
      <details className="rounded-tp-lg border border-tp-line bg-tp-panel p-4" open>
        <summary className="cursor-pointer font-semibold text-tp-text">
          What this cannot tell you
        </summary>
        <ul className="ml-5 mt-2 list-disc text-sm text-tp-text-2">
          {status.limits.map((limit) => (
            <li key={limit}>{limit}</li>
          ))}
        </ul>
      </details>
      {!status.enabled && <TurnOn />}
      {status.enabled && late.length > 0 && (
        <p
          role="status"
          className="rounded-tp-md border border-tp-warning bg-tp-panel p-3 text-sm text-tp-text"
        >
          Some sources are late or did not answer: {late.map((s) => s.name).join(', ')}. What is
          shown may be out of date.
        </p>
      )}
      {status.enabled && isBusy(status) && (
        <p role="status" className="text-sm text-tp-text-2">
          Downloading public records. New events appear as they arrive.
        </p>
      )}
      <HoldingsPanel />
      {(status.enabled || hasData) && <Events status={status} />}
      {status.enabled && <SourcesPanel status={status} />}
    </>
  )
}

// The input has no time zone of its own; it is labelled and read as UTC.
function asInstant(text: string): string | null {
  return text === '' ? null : `${text}:00Z`
}

function Events({ status }: { status: ExposureStatus }): JSX.Element {
  const [moment, setMoment] = useState('')
  const [holdingsThen, setHoldingsThen] = useState(false)
  const [kind, setKind] = useState<EventKind | ''>('')
  const [mineOnly, setMineOnly] = useState(false)
  const [chosen, setChosen] = useState<string | null>(null)
  const asOf = asInstant(moment)
  const events = useExposureEvents(asOf, true)
  const shown = (events.data ?? []).filter(
    (event) => (kind === '' || event.kind === kind) && (!mineOnly || event.holding_ids.length > 0),
  )
  const stillThere = events.data?.some((event) => event.event_id === chosen)

  return (
    <>
      <Panel title="Events">
        <div className="flex flex-wrap items-end gap-3">
          <label className="flex flex-col gap-1 text-sm font-semibold text-tp-text">
            Look from this moment (UTC)
            <input
              type="datetime-local"
              className={SELECT}
              value={moment}
              onChange={(event) => setMoment(event.target.value)}
            />
          </label>
          <Button disabled={moment === ''} onClick={() => setMoment('')}>
            Back to now
          </Button>
          <label className="flex flex-col gap-1 text-sm font-semibold text-tp-text">
            Kind
            <select
              className={SELECT}
              value={kind}
              onChange={(event) => setKind(event.target.value as EventKind | '')}
            >
              <option value="">All kinds</option>
              {Object.entries(KINDS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="tp-target inline-flex items-center gap-2 text-sm text-tp-text">
            <input
              type="checkbox"
              checked={mineOnly}
              onChange={(event) => setMineOnly(event.target.checked)}
            />
            Only events that reach my holdings
          </label>
          {asOf && (
            <label className="tp-target inline-flex items-center gap-2 text-sm text-tp-text">
              <input
                type="checkbox"
                checked={holdingsThen}
                onChange={(event) => setHoldingsThen(event.target.checked)}
              />
              Use my holdings as they were then
            </label>
          )}
        </div>
        {asOf && (
          <p className="text-sm text-tp-text-2">
            Only records that existed by {formatInstant(asOf)} are used. “Observed” was saved here
            at the time; “Reconstructed” is today’s copy of an older record.
          </p>
        )}
        {events.isPending && <Skeleton className="h-24 w-full" />}
        {events.isError && (
          <ErrorState
            title="The events could not be loaded"
            description={errorText(events.error)}
            action={<Button onClick={() => void events.refetch()}>Try again</Button>}
          />
        )}
        {events.data && shown.length === 0 && (
          <p className="text-sm text-tp-text">
            {events.data.length > 0
              ? 'No event fits these filters.'
              : asOf
                ? 'Nothing saved had happened by that moment.'
                : isBusy(status)
                  ? 'The first download is running.'
                  : 'No events saved yet.'}
          </p>
        )}
        {shown.length > 0 && (
          <ul
            aria-label="Events"
            className="flex max-h-[360px] flex-col divide-y divide-tp-line overflow-auto"
          >
            {shown.map((event) => (
              <EventRow
                key={event.event_id}
                event={event}
                open={event.event_id === chosen}
                choose={() => setChosen(event.event_id)}
              />
            ))}
          </ul>
        )}
      </Panel>
      {chosen && stillThere && (
        <EventView
          key={`${chosen} ${asOf ?? ''}`}
          eventId={chosen}
          asOf={asOf}
          holdingsThen={holdingsThen && asOf !== null}
        />
      )}
    </>
  )
}

function EventRow({
  event,
  open,
  choose,
}: {
  event: ExposureEvent
  open: boolean
  choose: () => void
}): JSX.Element {
  const area = typeof event.details.area === 'string' ? event.details.area : null
  return (
    <li>
      <button
        type="button"
        aria-pressed={open}
        onClick={choose}
        className={`tp-target flex w-full flex-wrap items-center justify-between gap-2 px-2 py-2 text-left text-sm text-tp-text hover:bg-tp-surface ${open ? 'bg-tp-surface' : ''}`}
      >
        <span>
          <span className="block font-semibold">
            {event.title}
            {event.holding_ids.length > 0 && ' ◆ reaches your holdings'}
          </span>
          <span className="block text-tp-text-2">
            {KINDS[event.kind]} · {formatInstant(event.started_at)}
            {area ? ` · ${area}` : ''}
          </span>
        </span>
        <span className="flex items-center gap-2">
          <span className="text-tp-text-2">
            {!event.has_map
              ? 'No map of the area'
              : event.sites === null
                ? 'Not counted'
                : `${event.sites} ${event.sites === 1 ? 'site' : 'sites'}`}
          </span>
          <EvidenceTag evidence={event.evidence} />
        </span>
      </button>
    </li>
  )
}
