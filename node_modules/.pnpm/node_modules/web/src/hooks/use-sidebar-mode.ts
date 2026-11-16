import type { SidebarMode } from '../app/shell/shell.types'
import { useMediaQuery } from './use-media-query'

// M2.38 project breakpoints (decisions, not standards).
export const DOCKED_SIDEBAR_MIN_WIDTH = 1180
export const FULL_SEARCH_MIN_WIDTH = 900

// >= 1180px docked; below that the sidebar is a modal drawer.
export function useSidebarMode(): SidebarMode {
  return useMediaQuery(`(min-width: ${DOCKED_SIDEBAR_MIN_WIDTH}px)`) ? 'docked' : 'drawer'
}

// >= 900px: full search input; below: compact trigger -> expanded surface.
export function useFullSearch(): boolean {
  return useMediaQuery(`(min-width: ${FULL_SEARCH_MIN_WIDTH}px)`)
}
