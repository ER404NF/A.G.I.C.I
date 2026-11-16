import type { SidebarMode } from './shell.types'

// M2.48: sidebar open/close/toggle, sidebar mode, AI open/close, compact
// search open/close — plus a reset for sign-out (M2.35 step 3).
export type ShellAction =
  | { type: 'sidebar/open' }
  | { type: 'sidebar/close' }
  | { type: 'sidebar/toggle' }
  // `desktopOpen` is the persisted desktop preference, restored when the
  // layout returns to docked; a drawer always starts closed (M2.79).
  | { type: 'sidebar/set-mode'; mode: SidebarMode; desktopOpen: boolean }
  | { type: 'ai/open' }
  | { type: 'ai/close' }
  | { type: 'compact-search/open' }
  | { type: 'compact-search/close' }
  | { type: 'shell/reset'; mode: SidebarMode; desktopOpen: boolean }
