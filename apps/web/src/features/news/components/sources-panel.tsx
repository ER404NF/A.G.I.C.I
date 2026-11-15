import type { JSX } from 'react'
import { ErrorState } from '../../../components/ui/error-state'
import { Skeleton } from '../../../components/ui/skeleton'
import { formatInstant, formatSeconds } from '../../../lib/format-time'
import {
  useNewsLatency,
  useNewsSources,
  type NewsLatency,
  type SourceLatency,
} from '../../../services/news.service'

const HEALTH_LABEL: Record<string, string> = {
  HEALTHY: 'Healthy',
  DEGRADED: 'Degraded',
  STALE: 'Stale',
  RATE_LIMITED: 'Rate limited',
  AUTH_ERROR: 'Refused access',
  PARSER_BROKEN: 'Cannot read feed',
  DISABLED: 'Switched off',
}

const AUTHORITY_LABEL: Record<string, string> = {
  PRIMARY_REGULATOR: 'Regulator',
  PRIMARY_CENTRAL_BANK: 'Central bank',
  PRIMARY_STATISTICS: 'Statistics office',
  PRIMARY_ISSUER: 'Issuer',
  NEWS_PUBLISHER: 'News publisher',
  NEWS_AGGREGATOR: 'Aggregator',
  OTHER: 'Other',
}

// M9.39: what the source's latency was over the last week, said in the words of what it is. The
// publisher-to-first-seen leg includes the feed's own delay and our polling interval, which this app
// does not control; an item the publisher stamped later than we saw it is counted apart, never as a
// negative.
function LatencyLine({ latency }: { latency: SourceLatency | undefined }): JSX.Element {
  const publish = latency?.publish_to_first_observed
  const persist = latency?.observe_to_persist
  if (!latency || latency.items === 0) {
    return (
      <p className="mt-2 text-xs text-tp-muted">No items were first seen in the last 7 days.</p>
    )
  }
  return (
    <p className="mt-2 text-xs text-tp-muted">
      Last 7 days, {latency.items} item{latency.items === 1 ? '' : 's'}.{' '}
      {publish && publish.count > 0 && publish.p50_seconds !== null && publish.p95_seconds !== null
        ? `Seen a median of ${formatSeconds(publish.p50_seconds)} after the publisher's time (95% within ${formatSeconds(publish.p95_seconds)}; ${publish.count} with a usable publisher time). `
        : latency.backlog_items >= latency.items
          ? 'Everything seen so far was already on the feed when it was first read, so there is no delay to measure yet. '
          : 'No item carried a publisher time with a known zone. '}
      {persist && persist.count > 0 && persist.p95_seconds !== null
        ? `Stored within ${formatSeconds(persist.p95_seconds)} of being seen (95%). `
        : ''}
      {latency.backlog_items > 0 && latency.backlog_items < latency.items
        ? `${latency.backlog_items} already on the feed when it was first read are history, not delay, and are not counted. `
        : ''}
      {latency.publisher_clock_ahead > 0
        ? `${latency.publisher_clock_ahead} stamped later than we saw them and are not counted. `
        : ''}
      That includes the feed's own delay and our polling interval, which this app does not control.
    </p>
  )
}

// M9.27, M9.39: how long a new event waited between being stored and being handed to the open
// browser connections, since the API started. Said as it is: switched off, nothing delivered yet, or
// measured. The browser's own drawing time is never measured, and the line says so.
function LiveDeliveryLine({ latency }: { latency: NewsLatency | undefined }): JSX.Element | null {
  if (!latency) return null
  const delivery = latency.live_delivery
  let text: string
  if (!delivery) {
    text =
      'Live delivery of new events is switched off: this page only refreshes by polling, once a minute.'
  } else if (delivery.p50_seconds === null || delivery.p95_seconds === null) {
    // the API sends no percentile until something was delivered
    text =
      'Live delivery is on. No event has been delivered since this app started, so its delay has not been measured yet.'
  } else {
    text = `Live delivery is on. Since this app started, ${delivery.count} new event${delivery.count === 1 ? '' : 's'} reached the open browser connection a median of ${formatSeconds(delivery.p50_seconds)} after being stored (95% within ${formatSeconds(delivery.p95_seconds)}). The time the browser takes to draw it is not measured.`
  }
  return <p className="text-sm text-tp-text-2">{text}</p>
}

// M9.38: where each feed stands, read from what the collector recorded. A quiet feed is not shown as
// broken: "stale" only ever means this app has not managed to read the feed for a long time.
export function SourcesPanel(): JSX.Element {
  const query = useNewsSources()
  const latency = useNewsLatency().data
  if (query.isPending) return <Skeleton className="h-32 w-full" />
  if (query.isError) {
    return (
      <ErrorState
        title="Sources are unavailable"
        description="The source list could not be loaded. Nothing was changed."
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
  return (
    <div className="flex flex-col gap-4">
      <LiveDeliveryLine latency={latency} />
      <ul className="flex flex-col gap-4">
        {query.data.sources.map((source) => (
          <li
            key={source.source_id}
            className="rounded-tp-lg border border-tp-line bg-tp-panel p-3"
          >
            <div className="flex flex-wrap items-baseline gap-x-2">
              <h3 className="text-base font-semibold text-tp-text">{source.display_name}</h3>
              <span className="text-xs text-tp-muted">
                {AUTHORITY_LABEL[source.authority_class] ?? source.authority_class}
                {source.is_official ? ' · official' : ''}
                {source.enabled ? '' : ' · switched off'}
              </span>
            </div>
            <LatencyLine latency={latency?.sources.find((l) => l.source_id === source.source_id)} />
            <ul className="mt-2 flex flex-col gap-2">
              {source.feeds.map((feed) => (
                <li key={feed.url} className="text-sm">
                  <p className="tp-wrap tp-data text-xs text-tp-muted">{feed.url}</p>
                  <p className="text-tp-text">
                    <span className="font-semibold">
                      {HEALTH_LABEL[feed.health] ?? feed.health}
                    </span>
                    <span className="text-tp-text-2"> — {feed.reason}</span>
                  </p>
                  <p className="text-xs text-tp-muted">
                    Last successful read{' '}
                    {feed.last_success_at ? formatInstant(feed.last_success_at) : 'never'}; last new
                    item {feed.last_new_item_at ? formatInstant(feed.last_new_item_at) : 'never'};{' '}
                    {feed.items_last_24h} new in 24 hours; {feed.failures_last_24h} failed read
                    {feed.failures_last_24h === 1 ? '' : 's'}.
                  </p>
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </div>
  )
}
