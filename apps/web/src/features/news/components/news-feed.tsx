import { Newspaper } from 'lucide-react'
import { useEffect, useId, useState, type JSX } from 'react'
import { EmptyState } from '../../../components/ui/empty-state'
import { ErrorState } from '../../../components/ui/error-state'
import { Skeleton } from '../../../components/ui/skeleton'
import {
  EMPTY_FILTERS,
  hasFilters,
  hasMoreFilters,
  useNewsFeed,
  useNewsSources,
  type NewsFilters,
} from '../../../services/news.service'
import { NewsCard } from './news-card'
import { NewsFilterPanel } from './news-filters'

const SEARCH_DELAY_MS = 300

// M9.26: the feed with its filters: text search, one source, official sources only, items the
// publisher changed after publishing, and behind "More filters" the instrument, watchlist, event
// type, market, country, language and the window of when this app first saw an item.
export function NewsFeed(): JSX.Element {
  const searchId = useId()
  const sourceId = useId()
  const morePanelId = useId()
  const [typed, setTyped] = useState('')
  const [filters, setFilters] = useState<NewsFilters>(EMPTY_FILTERS)
  // the panel cannot be closed while a filter in it is set (the toggle is disabled), so a filter
  // that is in effect is never hidden
  const [moreOpen, setMoreOpen] = useState(false)

  // search waits for a pause in typing instead of asking the server for every keystroke
  useEffect(() => {
    const timer = setTimeout(
      () => setFilters((current) => ({ ...current, q: typed })),
      SEARCH_DELAY_MS,
    )
    return () => clearTimeout(timer)
  }, [typed])

  const sources = useNewsSources()
  const feed = useNewsFeed(filters)
  const items = feed.data?.pages.flatMap((page) => page.items) ?? []

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end gap-3 text-sm">
        <div className="flex min-w-[12rem] flex-1 flex-col gap-1">
          <label htmlFor={searchId} className="text-tp-muted">
            Search headlines
          </label>
          <input
            id={searchId}
            type="search"
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
            maxLength={200}
            className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-3 text-tp-text"
          />
        </div>
        {/* A fixed width: a select is as wide as its longest option, so it grew from 105 px to 445 px when
            the source list arrived and pushed the filter row and the list below it (layout shift 0.203). */}
        <div className="flex min-w-0 max-w-full flex-col gap-1">
          <label htmlFor={sourceId} className="text-tp-muted">
            Source
          </label>
          <select
            id={sourceId}
            value={filters.sourceId ?? ''}
            onChange={(event) =>
              setFilters((current) => ({ ...current, sourceId: event.target.value || null }))
            }
            className="tp-target w-64 max-w-full rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
          >
            <option value="">All sources</option>
            {sources.data?.sources.map((source) => (
              <option key={source.source_id} value={source.source_id}>
                {source.display_name}
              </option>
            ))}
          </select>
        </div>
        <label className="tp-target inline-flex items-center gap-2 text-tp-text">
          <input
            type="checkbox"
            checked={filters.officialOnly}
            onChange={(event) =>
              setFilters((current) => ({ ...current, officialOnly: event.target.checked }))
            }
          />
          Official sources only
        </label>
        <label className="tp-target inline-flex items-center gap-2 text-tp-text">
          <input
            type="checkbox"
            checked={filters.updatesOnly}
            onChange={(event) =>
              setFilters((current) => ({ ...current, updatesOnly: event.target.checked }))
            }
          />
          Changed after publishing
        </label>
        <button
          type="button"
          aria-expanded={moreOpen}
          aria-controls={morePanelId}
          disabled={hasMoreFilters(filters)}
          onClick={() => setMoreOpen((open) => !open)}
          className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-3 text-tp-text disabled:opacity-60"
        >
          More filters
        </button>
        {hasFilters(filters) && (
          <button
            type="button"
            onClick={() => {
              setTyped('')
              setFilters(EMPTY_FILTERS)
              setMoreOpen(false)
            }}
            className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-3 text-tp-text"
          >
            Clear filters
          </button>
        )}
      </div>
      <div id={morePanelId}>
        {moreOpen && (
          <NewsFilterPanel
            filters={filters}
            onChange={(change) => setFilters((current) => ({ ...current, ...change }))}
          />
        )}
      </div>

      {feed.isPending && <Skeleton className="h-40 w-full" />}
      {feed.isError && (
        <ErrorState
          title="News is unavailable"
          description="The feed could not be loaded. Nothing was changed."
          action={
            <button
              type="button"
              onClick={() => void feed.refetch()}
              className="tp-target inline-flex items-center rounded-tp-md border border-tp-line-strong bg-tp-surface px-4 font-semibold text-tp-text"
            >
              Try again
            </button>
          }
        />
      )}
      {feed.isSuccess && items.length === 0 && (
        <EmptyState
          icon={<Newspaper aria-hidden="true" className="h-10 w-10" />}
          title={
            hasFilters(filters) ? 'Nothing matches these filters' : 'No news has been collected yet'
          }
          description={
            hasFilters(filters)
              ? 'Try fewer filters or a different search.'
              : 'Headlines appear here once the collector has read a feed. Run “trading-platform news sources sync”, then “trading-platform news poll”.'
          }
        />
      )}
      {items.length > 0 && (
        <>
          <ul aria-label="News, newest first" className="flex flex-col">
            {items.map((item) => (
              <NewsCard key={item.news_id} item={item} />
            ))}
          </ul>
          {feed.hasNextPage && (
            <button
              type="button"
              onClick={() => void feed.fetchNextPage()}
              disabled={feed.isFetchingNextPage}
              className="tp-target self-start rounded-tp-md border border-tp-line-strong bg-tp-surface px-4 font-semibold text-tp-text"
            >
              {feed.isFetchingNextPage ? 'Loading…' : 'Show older news'}
            </button>
          )}
        </>
      )}
    </div>
  )
}
