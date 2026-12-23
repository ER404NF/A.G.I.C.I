import type { JSX } from 'react'
import { Link } from 'react-router'
import { instrumentPath } from '../../../router/routes'
import { formatInstant } from '../../../lib/format-time'
import { safeExternalUrl } from '../../../lib/safe-url'
import type { NewsItem } from '../../../services/news.service'
import { eventTypeLabel } from '../../events/labels'
import { STATUS_LABEL } from '../status-labels'
import { NewsDetailDialog } from './news-detail-dialog'

// M9.26: the card carries what a reader needs to weigh the item: who published it and how far that
// source is trusted, the publisher's claimed time and WHEN THIS APP FIRST SAW IT as two different
// times, whether it was changed after publication, and the link to the source. Nothing about a
// publisher is dressed up: a source is "official" only if the registry says so, and is never called
// a partner for having a public feed.
export function NewsCard({ item }: { item: NewsItem }): JSX.Element {
  const link = safeExternalUrl(item.canonical_url)
  const claimed = item.published_at
    ? formatInstant(item.published_at)
    : item.published_at_original
      ? `${item.published_at_original} (zone not stated)`
      : 'not stated'
  return (
    <li className="flex flex-col gap-1 border-t border-tp-line py-3 first:border-t-0">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
        <span className="font-semibold text-tp-text-2">{item.source_name}</span>
        {item.is_official && (
          <span className="rounded-tp-sm border border-tp-line-strong px-1 font-semibold text-tp-text-2">
            Official
          </span>
        )}
        {item.event_type && (
          <span className="rounded-tp-sm border border-tp-line px-1 text-tp-text-2">
            {eventTypeLabel(item.event_type)}
          </span>
        )}
        {STATUS_LABEL[item.status] && (
          <span className="rounded-tp-sm border border-tp-line-strong px-1 text-tp-text">
            {STATUS_LABEL[item.status]}
          </span>
        )}
      </div>
      <h3 className="tp-wrap text-base font-semibold text-tp-text">
        {link ? (
          <a
            href={link}
            target="_blank"
            rel="noopener noreferrer"
            className="underline-offset-2 hover:underline"
          >
            {item.title}
            <span className="sr-only"> (opens the source in a new tab)</span>
          </a>
        ) : (
          item.title
        )}
      </h3>
      {(item.display_summary ?? item.summary) && (
        <p className="tp-wrap text-sm text-tp-text-2">{item.display_summary ?? item.summary}</p>
      )}
      {item.entities.length > 0 && (
        <p className="tp-wrap text-xs text-tp-text-2">
          <span className="text-tp-muted">About </span>
          {item.entities.map((entity, index) => (
            <span key={`${entity.entity_type}-${entity.name}`}>
              {index > 0 && ', '}
              {entity.instrument_id ? (
                <Link
                  to={instrumentPath(entity.instrument_id)}
                  className="underline-offset-2 hover:underline"
                >
                  {entity.name}
                </Link>
              ) : (
                entity.name
              )}
            </span>
          ))}
        </p>
      )}
      <p className="text-xs text-tp-muted">
        Published {claimed}. First seen here {formatInstant(item.first_observed_at)}.
      </p>
      <div>
        <NewsDetailDialog newsId={item.news_id} title={item.title} />
      </div>
    </li>
  )
}
