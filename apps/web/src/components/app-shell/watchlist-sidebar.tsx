import type { JSX, ReactNode } from 'react'
import { Z } from '../../lib/z-index'
import { WatchlistPanel } from './watchlist-panel'

// Desktop docked sidebar (M2.27, M2.29): a plain <aside aria-label="Watchlists">,
// NOT a dialog — it does not trap focus and does not cover the main region.
// 336px wide (range 300-380); the route does not change when it opens.
export function WatchlistSidebar({ footer }: { footer: ReactNode }): JSX.Element {
  return (
    <aside
      id="watchlist-sidebar"
      aria-label="Watchlists"
      style={{ zIndex: Z.dockedPanel, width: 'var(--sidebar-width)' }}
      className="min-h-0 shrink-0 border-l border-tp-line bg-tp-panel"
    >
      <WatchlistPanel footer={footer} />
    </aside>
  )
}
