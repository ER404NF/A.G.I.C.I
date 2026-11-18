import type { AiPlacement, RouteKind, ShellUiState } from './shell.types'

// M2.31's exact rule. Exactly ONE AiLauncher renders, at the returned place.
export function selectAiPlacement(routeKind: RouteKind, sidebarOpen: boolean): AiPlacement {
  if (sidebarOpen) return 'sidebar'
  if (routeKind === 'home') return 'home'
  return 'floating'
}

export const selectSidebarOpen = (state: ShellUiState): boolean => state.sidebar.open
export const selectSidebarMode = (state: ShellUiState) => state.sidebar.mode
export const selectAiPanelOpen = (state: ShellUiState): boolean => state.ai.panelOpen

// A docked sidebar changes the width available to the main region; a drawer
// is a modal overlay and does not (M2.14, M2.27).
export const selectSidebarDocked = (state: ShellUiState): boolean =>
  state.sidebar.open && state.sidebar.mode === 'docked'
export const selectSidebarDrawerOpen = (state: ShellUiState): boolean =>
  state.sidebar.open && state.sidebar.mode === 'drawer'
