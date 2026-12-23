import type { JSX, ReactNode } from 'react'
import { Link } from 'react-router'
import { instrumentPath, ROUTES } from '../../router/routes'
import { useHomeSavedState } from '../../services/saved.service'
import { Skeleton } from '../ui/skeleton'
import { MarketNotes } from './market-notes'

// The watchlist list itself (M2.28), shared by the docked <aside> and the
// mobile drawer so both show identical content. M2 renders fixture identity
// metadata only; when nothing is saved it says so plainly. Deferred controls
// are omitted, never shipped as dead buttons.
//
// Layout: grid rows `auto minmax(0,1fr) auto` (M2.40) so the footer (the AI
// launcher, when it lives here) never overlaps focused rows.
export function WatchlistPanel({ footer }: { footer: ReactNode }): JSX.Element {
  const saved = useHomeSavedState()

  return (
    <div className="grid h-full min-h-0 grid-rows-[auto_minmax(0,1fr)_auto]">
      <div className="flex items-center justify-between gap-2 px-4 py-3">
        <h2 className="text-base font-semibold text-tp-text">Watchlists</h2>
        <Link
          to={ROUTES.watchlists}
          className="tp-target inline-flex items-center rounded-tp-md px-2 text-sm font-semibold text-tp-accent hover:bg-tp-surface"
        >
          Manage
        </Link>
      </div>

      <div className="min-h-0 overflow-y-auto px-2 pb-2">
        {saved.kind === 'loading' && (
          <div aria-busy="true" className="flex flex-col gap-2 px-2">
            <Skeleton className="h-5 w-24" />
            <Skeleton className="h-9 w-full" />
            <Skeleton className="h-9 w-full" />
          </div>
        )}

        {saved.kind === 'error' && (
          <p role="status" className="px-2 py-4 text-sm text-tp-text-2">
            Watchlists are temporarily unavailable.
          </p>
        )}

        {saved.kind === 'empty' && (
          <p className="px-2 py-4 text-sm text-tp-text-2">
            No saved instruments yet. Instruments you save will be grouped here.
          </p>
        )}

        {saved.kind === 'populated' &&
          saved.groups.map((group) => (
            <section key={group.id} aria-labelledby={`wl-${group.id}`} className="mb-3">
              <h3
                id={`wl-${group.id}`}
                className="tp-wrap px-2 py-1 text-xs font-semibold uppercase tracking-wide text-tp-muted"
              >
                {group.name}
              </h3>
              <ul>
                {group.preview.map((row) => (
                  <li key={row.instrumentId}>
                    <Link
                      to={instrumentPath(row.instrumentId)}
                      className="tp-target flex flex-col rounded-tp-md px-2 py-1.5 hover:bg-tp-surface"
                    >
                      <span className="tp-data tp-wrap text-sm font-semibold text-tp-text">
                        {row.symbol}
                      </span>
                      <span className="tp-wrap text-xs text-tp-text-2">{row.displayName}</span>
                      {row.status && row.status !== 'ACTIVE' && (
                        <span className="text-xs text-tp-muted">{row.status.toLowerCase()}</span>
                      )}
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          ))}

        {saved.kind === 'populated' && saved.totalGroups > saved.groups.length && (
          <Link
            to={ROUTES.watchlists}
            className="tp-target mx-2 mb-2 flex items-center rounded-tp-md px-2 text-sm font-semibold text-tp-accent hover:bg-tp-surface"
          >
            View all {saved.totalGroups} watchlists
          </Link>
        )}
        <MarketNotes />
      </div>

      <div className="border-t border-tp-line p-3">{footer}</div>
    </div>
  )
}
