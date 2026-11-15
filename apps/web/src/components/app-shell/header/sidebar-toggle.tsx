import { PanelRightClose, PanelRightOpen } from 'lucide-react'
import type { JSX } from 'react'
import { useShell } from '../../../app/shell/shell-context'
import { selectSidebarOpen } from '../../../app/shell/shell-selectors'

// M2.16 "Watchlists" control. It toggles the sidebar in place — the route does
// not change — and reports its state with aria-expanded (M2.29).
export function SidebarToggle(): JSX.Element {
  const { state, dispatch } = useShell()
  const open = selectSidebarOpen(state)
  const label = open ? 'Hide watchlists' : 'Show watchlists'
  const Icon = open ? PanelRightClose : PanelRightOpen

  return (
    <button
      type="button"
      data-sidebar-toggle=""
      aria-label={label}
      aria-expanded={open}
      aria-controls="watchlist-sidebar"
      onClick={() => dispatch({ type: 'sidebar/toggle' })}
      className="tp-target inline-flex shrink-0 items-center justify-center gap-2 rounded-tp-md px-3 font-semibold text-tp-text-2 hover:bg-tp-surface"
    >
      <Icon aria-hidden="true" className="h-5 w-5" />
      <span aria-hidden="true" className="hidden lg:inline">
        Watchlists
      </span>
    </button>
  )
}
