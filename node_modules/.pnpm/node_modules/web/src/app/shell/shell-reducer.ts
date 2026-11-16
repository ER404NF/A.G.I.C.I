import type { ShellAction } from './shell-actions'
import type { ShellUiState, SidebarMode } from './shell.types'

export function initialShellState(mode: SidebarMode, desktopOpen: boolean): ShellUiState {
  return {
    // Desktop restores the persisted preference; a drawer always starts closed.
    sidebar: { open: mode === 'docked' ? desktopOpen : false, mode },
    ai: { panelOpen: false },
    compactSearchOpen: false,
  }
}

export function shellReducer(state: ShellUiState, action: ShellAction): ShellUiState {
  switch (action.type) {
    case 'sidebar/open':
      return { ...state, sidebar: { ...state.sidebar, open: true } }
    case 'sidebar/close':
      return { ...state, sidebar: { ...state.sidebar, open: false } }
    case 'sidebar/toggle':
      return {
        ...state,
        sidebar: { ...state.sidebar, open: !state.sidebar.open },
      }

    case 'sidebar/set-mode': {
      if (action.mode === state.sidebar.mode) return state
      return {
        ...state,
        sidebar: {
          mode: action.mode,
          // docked -> restore the desktop preference; drawer -> start closed, so a
          // modal focus trap is never left dangling or opened unasked (M2.49).
          open: action.mode === 'docked' ? action.desktopOpen : false,
        },
      }
    }

    case 'ai/open':
      // M2.69: on a drawer, close the drawer BEFORE opening AI — never stack
      // two modals. (When docked the sidebar is not modal and stays open.)
      return {
        ...state,
        ai: { panelOpen: true },
        sidebar:
          state.sidebar.mode === 'drawer' ? { ...state.sidebar, open: false } : state.sidebar,
      }
    case 'ai/close':
      return { ...state, ai: { panelOpen: false } }

    case 'compact-search/open':
      return { ...state, compactSearchOpen: true }
    case 'compact-search/close':
      return { ...state, compactSearchOpen: false }

    case 'shell/reset':
      return initialShellState(action.mode, action.desktopOpen)
  }
}
