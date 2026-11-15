import type { JSX } from 'react'
import { formatInstant } from '../../../lib/format-time'
import { safeExternalUrl } from '../../../lib/safe-url'
import type { MarketEvent } from '../../../services/events.service'
import { STATUS_LABEL } from '../../news/status-labels'
import { CONFIDENCE_LABEL, METHOD_LABEL, eventTypeLabel } from '../labels'
import { PriceResponse } from './price-response'

// M9.26: one event. What happened and when it happened (the source's own time) are shown apart from
// when this app first knew of it (the time research uses), and every company or instrument named is
// shown with HOW it was tied: nothing is presented as certain beyond what the method supports.
export function EventCard({
  event,
  instrumentId,
}: {
  event: MarketEvent
  // when the card is shown for one instrument, how its price responded can be opened (M9.24)
  instrumentId?: string
}): JSX.Element {
  const link = safeExternalUrl(event.source_url)
  const happened = event.event_time ? formatInstant(event.event_time) : 'time not stated'
  return (
    <li className="flex flex-col gap-1 border-t border-tp-line py-3 text-sm first:border-t-0">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
        <span className="rounded-tp-sm border border-tp-line-strong px-1 font-semibold text-tp-text-2">
          {eventTypeLabel(event.event_type)}
        </span>
        {event.source_name && <span className="text-tp-muted">{event.source_name}</span>}
        {event.source_status && STATUS_LABEL[event.source_status] && (
          <span className="rounded-tp-sm border border-tp-line-strong px-1 text-tp-text">
            {STATUS_LABEL[event.source_status]}
          </span>
        )}
        {event.scope === 'ISSUER' && (
          <span className="rounded-tp-sm border border-tp-line px-1 text-tp-text-2">
            About the company
          </span>
        )}
      </div>
      <p className="tp-wrap text-base font-semibold text-tp-text">
        {link ? (
          <a
            href={link}
            target="_blank"
            rel="noopener noreferrer"
            className="underline-offset-2 hover:underline"
          >
            {event.headline ?? eventTypeLabel(event.event_type)}
            <span className="sr-only"> (opens the source in a new tab)</span>
          </a>
        ) : (
          (event.headline ?? eventTypeLabel(event.event_type))
        )}
      </p>
      <p className="text-xs text-tp-muted">
        Happened {happened}. First known here {formatInstant(event.first_public_observed_at)}.{' '}
        {CONFIDENCE_LABEL[event.confidence] ?? event.confidence}.
        {event.classification_rule && (
          <>
            {' '}
            Type decided by <span className="tp-data">{event.classification_rule}</span>.
          </>
        )}
      </p>
      {event.entities.length > 0 && (
        <ul aria-label="Linked to" className="flex flex-col gap-0.5 text-xs text-tp-text-2">
          {event.entities.map((entity) => (
            <li key={`${entity.entity_type}-${entity.issuer_id ?? entity.instrument_id}`}>
              <span className="font-semibold">{entity.name}</span>
              {entity.entity_type === 'ISSUER' ? ' (company)' : ' (instrument)'}, tied by{' '}
              {METHOD_LABEL[entity.method] ?? entity.method}
              {entity.matched_value && entity.method !== 'CANONICAL_REGISTRY'
                ? `: ${entity.matched_value}`
                : ''}
            </li>
          ))}
        </ul>
      )}
      {instrumentId && <PriceResponse eventId={event.event_id} instrumentId={instrumentId} />}
    </li>
  )
}
