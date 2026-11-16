import type { JSX } from 'react'
import { Outlet, useMatch, useNavigation } from 'react-router'
import { useLiveEvents } from '../../api/use-live-events'
import { useShell } from '../../app/shell/shell-context'
import {
  selectAiPanelOpen,
  selectAiPlacement,
  selectSidebarDocked,
  selectSidebarDrawerOpen,
} from '../../app/shell/shell-selectors'
import { Z } from '../../lib/z-index'
import { ROUTES } from '../../router/routes'
import { AiLauncher } from '../ai/ai-launcher'
import { AiDock } from '../ai/ai-dock'
import { AiPanel } from '../ai/ai-panel'
import { AppHeader } from './header/app-header'
import { MobileWatchlistDialog } from './mobile-watchlist-dialog'
import { WatchlistSidebar } from './watchlist-sidebar'
import { WorkspaceFrame } from './workspace-frame'

// M2.50 ProtectedLayout content: AppHeader, WorkspaceFrame (main route outlet
// + docked sidebar or mobile drawer) and the AI dialog. The header and frame
// stay mounted across route changes; only the outlet swaps (M2.56).
export function AppShell(): JSX.Element {
  const { state, dispatch } = useShell()
  // M9.27: new market events arrive over the tab's one system socket and refresh what is shown
  useLiveEvents()
  const navigation = useNavigation()
  const isHome = useMatch({ path: ROUTES.app, end: true }) !== null
  const placement = selectAiPlacement(isHome ? 'home' : 'other', state.sidebar.open)
  // M10.48: on desktop the assistant is docked beside the page; on compact screens it is a modal
  const aiDocked = state.sidebar.mode === 'docked'

  // Exactly one launcher exists: in the sidebar footer when the sidebar is
  // open, otherwise on Home (rendered by the page) or floating (below).
  const sidebarLauncher = <AiLauncher placement="sidebar" />

  return (
    <div className="flex h-dvh flex-col bg-tp-app text-tp-text">
      <a
        href="#main-content"
        className="tp-skip-link"
        onClick={(event) => {
          event.preventDefault()
          document.getElementById('main-content')?.focus()
        }}
      >
        Skip to main content
      </a>
      <AppHeader />
      <WorkspaceFrame
        sidebar={selectSidebarDocked(state) ? <WatchlistSidebar footer={sidebarLauncher} /> : null}
        aiPanel={aiDocked && selectAiPanelOpen(state) ? <AiDock /> : null}
      >
        <Outlet />
      </WorkspaceFrame>
      {/* M2.56: route-local pending state only — the header and frame stay mounted; a
          thin, non-layout-shifting bar shows while a lazy route module loads. */}
      <div
        role="progressbar"
        aria-label="Loading page"
        aria-hidden={navigation.state === 'idle'}
        hidden={navigation.state === 'idle'}
        className="fixed left-0 top-0 h-0.5 w-full animate-pulse bg-tp-accent"
        style={{ zIndex: Z.stickyHeader + 1 }}
      />

      <MobileWatchlistDialog
        open={selectSidebarDrawerOpen(state)}
        onOpenChange={(open) => dispatch({ type: open ? 'sidebar/open' : 'sidebar/close' })}
        footer={sidebarLauncher}
      />

      {placement === 'floating' && <AiLauncher placement="floating" />}
      {!aiDocked && <AiPanel />}
    </div>
  )
}
