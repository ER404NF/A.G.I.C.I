// M2.30 shell UI state. URL state lives in React Router, server state in
// TanStack Query; this is the ephemeral shell state only (M2.48).
export type SidebarMode = 'docked' | 'drawer'

export interface ShellUiState {
  sidebar: {
    open: boolean
    mode: SidebarMode
  }
  ai: {
    panelOpen: boolean
  }
  compactSearchOpen: boolean
}

export type AiPlacement = 'home' | 'sidebar' | 'floating'
export type RouteKind = 'home' | 'other'
