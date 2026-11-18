import { X } from 'lucide-react'
import { useId, type JSX } from 'react'
import { SearchField } from '../../../components/app-shell/header/search-field'
import { useWatchlistSummaries } from '../../../services/watchlists.service'
import { useVenues, type NewsFilters } from '../../../services/news.service'
import { EVENT_TYPE_OPTIONS, eventTypeLabel } from '../../events/labels'

const FIELD =
  'tp-target w-full min-w-0 max-w-full rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text'

// M9.26: the filters behind "More filters": instrument, watchlist, event type, market, country,
// language and a window of when this app first saw an item. They go through the event an item is
// the primary source of, so each says so: an item that is not an event has no company or market and
// is not in these views. A portfolio filter is not here because there is no portfolio yet.
export function NewsFilterPanel({
  filters,
  onChange,
}: {
  filters: NewsFilters
  onChange: (change: Partial<NewsFilters>) => void
}): JSX.Element {
  const ids = {
    instrument: useId(),
    watchlist: useId(),
    type: useId(),
    market: useId(),
    country: useId(),
    language: useId(),
    from: useId(),
    to: useId(),
    note: useId(),
  }
  const watchlists = useWatchlistSummaries()
  const venues = useVenues()
  const markets = (venues.data ?? [])
    .filter((v): v is typeof v & { mic: string } => v.mic !== null)
    .sort((a, b) => a.mic.localeCompare(b.mic))
  const countries = [
    ...new Set((venues.data ?? []).map((v) => v.country_code).filter((c): c is string => !!c)),
  ].sort()

  return (
    <div className="flex flex-col gap-3 rounded-tp-md border border-tp-line p-3 text-sm">
      <p id={ids.note} className="text-xs text-tp-muted">
        Instrument, watchlist, event type, market and country match items that are events tied to a
        company; a headline that is not an event is not in those views.
      </p>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4" aria-describedby={ids.note}>
        <div className="flex min-w-0 flex-col gap-1">
          <span className="text-tp-muted" aria-hidden="true">
            Instrument
          </span>
          {filters.instrument ? (
            <span className="inline-flex items-center gap-2 rounded-tp-md border border-tp-line-strong px-2 py-1 text-tp-text">
              <span className="tp-wrap">
                <span className="sr-only">Instrument: </span>
                {filters.instrument.label}
              </span>
              <button
                type="button"
                aria-label="Remove the instrument filter"
                onClick={() => onChange({ instrument: null })}
                className="tp-target inline-flex items-center"
              >
                <X aria-hidden="true" className="h-4 w-4" />
              </button>
            </span>
          ) : (
            <SearchField
              id={ids.instrument}
              label="Filter by instrument"
              placeholder="Symbol or name"
              onSelect={(result) =>
                onChange({
                  instrument: {
                    id: result.instrumentId,
                    label: `${result.symbol} · ${result.displayName}`,
                  },
                })
              }
            />
          )}
        </div>
        <div className="flex min-w-0 flex-col gap-1">
          <label htmlFor={ids.watchlist} className="text-tp-muted">
            Watchlist
          </label>
          <select
            id={ids.watchlist}
            value={filters.watchlistId ?? ''}
            onChange={(event) => onChange({ watchlistId: event.target.value || null })}
            className={FIELD}
          >
            <option value="">Any</option>
            {watchlists.data?.map((list) => (
              <option key={list.watchlist_id} value={list.watchlist_id}>
                {list.name}
              </option>
            ))}
          </select>
        </div>
        <div className="flex min-w-0 flex-col gap-1">
          <label htmlFor={ids.type} className="text-tp-muted">
            Type of event
          </label>
          <select
            id={ids.type}
            value={filters.eventType ?? ''}
            onChange={(event) => onChange({ eventType: event.target.value || null })}
            className={FIELD}
          >
            <option value="">Any</option>
            {EVENT_TYPE_OPTIONS.map((type) => (
              <option key={type} value={type}>
                {eventTypeLabel(type)}
              </option>
            ))}
          </select>
        </div>
        <div className="flex min-w-0 flex-col gap-1">
          <label htmlFor={ids.language} className="text-tp-muted">
            Language
          </label>
          <input
            id={ids.language}
            type="text"
            list={`${ids.language}-list`}
            value={filters.language}
            maxLength={16}
            placeholder="en"
            onChange={(event) => onChange({ language: event.target.value })}
            className={FIELD}
          />
          <datalist id={`${ids.language}-list`}>
            {['en', 'tr', 'de', 'fr', 'es'].map((code) => (
              <option key={code} value={code} />
            ))}
          </datalist>
        </div>
        <div className="flex min-w-0 flex-col gap-1">
          <label htmlFor={ids.market} className="text-tp-muted">
            Market
          </label>
          <select
            id={ids.market}
            value={filters.market ?? ''}
            onChange={(event) => onChange({ market: event.target.value || null })}
            className={FIELD}
          >
            <option value="">Any</option>
            {markets.map((venue) => (
              <option key={venue.mic} value={venue.mic}>
                {venue.mic} · {venue.name}
              </option>
            ))}
          </select>
        </div>
        <div className="flex min-w-0 flex-col gap-1">
          <label htmlFor={ids.country} className="text-tp-muted">
            Country
          </label>
          <select
            id={ids.country}
            value={filters.country ?? ''}
            onChange={(event) => onChange({ country: event.target.value || null })}
            className={FIELD}
          >
            <option value="">Any</option>
            {countries.map((code) => (
              <option key={code} value={code}>
                {code}
              </option>
            ))}
          </select>
        </div>
        <div className="flex min-w-0 flex-col gap-1">
          <label htmlFor={ids.from} className="text-tp-muted">
            First seen from (UTC)
          </label>
          <input
            id={ids.from}
            type="datetime-local"
            value={filters.from}
            max={filters.to || undefined}
            onChange={(event) => onChange({ from: event.target.value })}
            className={FIELD}
          />
        </div>
        <div className="flex min-w-0 flex-col gap-1">
          <label htmlFor={ids.to} className="text-tp-muted">
            First seen until (UTC)
          </label>
          <input
            id={ids.to}
            type="datetime-local"
            value={filters.to}
            min={filters.from || undefined}
            onChange={(event) => onChange({ to: event.target.value })}
            className={FIELD}
          />
        </div>
      </div>
    </div>
  )
}
