import type { JSX } from 'react'
import { Link } from 'react-router'
import { instrumentPath } from '../../router/routes'
import type { SavedGroupSummary } from '../../services/saved.service'
import { HOME_MAX_ROWS_PER_GROUP } from './home.fixtures'

// M2.22 / M2.96: one saved group — up to 5 identity rows (symbol, name, asset
// class). Identity only: no price, change, volume or P/L is representable.
export function SavedGroupPreview({ group }: { group: SavedGroupSummary }): JSX.Element {
  const rows = group.preview.slice(0, HOME_MAX_ROWS_PER_GROUP)
  return (
    <section
      aria-labelledby={`home-group-${group.id}`}
      className="rounded-tp-lg border border-tp-line bg-tp-panel p-4"
    >
      <h2 id={`home-group-${group.id}`} className="tp-wrap text-base font-semibold text-tp-text">
        {group.name}
      </h2>
      <ul className="mt-2">
        {rows.map((row) => (
          <li key={row.instrumentId}>
            <Link
              to={instrumentPath(row.instrumentId)}
              className="tp-target flex items-baseline gap-3 rounded-tp-md px-2 py-1.5 hover:bg-tp-surface"
            >
              <span className="tp-data w-24 shrink-0 text-sm font-semibold text-tp-text">
                {row.symbol}
              </span>
              <span className="tp-wrap min-w-0 flex-1 text-sm text-tp-text-2">
                {row.displayName}
              </span>
              <span className="shrink-0 text-xs uppercase text-tp-muted">{row.assetClass}</span>
            </Link>
          </li>
        ))}
      </ul>
      {group.instrumentCount > rows.length && (
        <p className="mt-1 px-2 text-xs text-tp-muted">
          +{group.instrumentCount - rows.length} more
        </p>
      )}
    </section>
  )
}
