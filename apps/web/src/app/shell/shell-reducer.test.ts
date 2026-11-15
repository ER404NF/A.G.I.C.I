import { describe, expect, it } from 'vitest'
import { initialShellState, shellReducer } from './shell-reducer'
import { selectAiPlacement, selectSidebarDocked, selectSidebarDrawerOpen } from './shell-selectors'
import type { ShellUiState } from './shell.types'

const docked = (open: boolean): ShellUiState => initialShellState('docked', open)
const drawer = (): ShellUiState => initialShellState('drawer', true)

describe('initial state (M2.79)', () => {
  it('restores the persisted desktop sidebar preference when docked', () => {
    expect(docked(true).sidebar).toEqual({ open: true, mode: 'docked' })
    expect(docked(false).sidebar).toEqual({ open: false, mode: 'docked' })
  })

  it('always starts a drawer closed, whatever was persisted', () => {
    expect(drawer().sidebar).toEqual({ open: false, mode: 'drawer' })
  })

  it('starts with the AI panel and compact search closed', () => {
    const state = docked(true)
    expect(state.ai.panelOpen).toBe(false)
    expect(state.compactSearchOpen).toBe(false)
  })
})

describe('sidebar actions', () => {
  it('opens, closes and toggles without touching the mode', () => {
    let state = docked(false)
    state = shellReducer(state, { type: 'sidebar/open' })
    expect(state.sidebar).toEqual({ open: true, mode: 'docked' })
    state = shellReducer(state, { type: 'sidebar/toggle' })
    expect(state.sidebar.open).toBe(false)
    state = shellReducer(state, { type: 'sidebar/toggle' })
    state = shellReducer(state, { type: 'sidebar/close' })
    expect(state.sidebar).toEqual({ open: false, mode: 'docked' })
  })

  it('docked -> drawer closes the sidebar (no dangling modal)', () => {
    const state = shellReducer(docked(true), {
      type: 'sidebar/set-mode',
      mode: 'drawer',
      desktopOpen: true,
    })
    expect(state.sidebar).toEqual({ open: false, mode: 'drawer' })
  })

  it('drawer -> docked restores the desktop preference', () => {
    const open = shellReducer(drawer(), { type: 'sidebar/open' })
    expect(open.sidebar.open).toBe(true)
    const restored = shellReducer(open, {
      type: 'sidebar/set-mode',
      mode: 'docked',
      desktopOpen: true,
    })
    expect(restored.sidebar).toEqual({ open: true, mode: 'docked' })
    const closedPref = shellReducer(open, {
      type: 'sidebar/set-mode',
      mode: 'docked',
      desktopOpen: false,
    })
    expect(closedPref.sidebar).toEqual({ open: false, mode: 'docked' })
  })

  it('setting the mode it already has is a no-op (same object)', () => {
    const state = docked(true)
    expect(
      shellReducer(state, {
        type: 'sidebar/set-mode',
        mode: 'docked',
        desktopOpen: false,
      }),
    ).toBe(state)
  })
})

describe('AI actions (M2.69)', () => {
  it('opens and closes the AI panel independently of the launcher', () => {
    let state = docked(false)
    state = shellReducer(state, { type: 'ai/open' })
    expect(state.ai.panelOpen).toBe(true)
    state = shellReducer(state, { type: 'ai/close' })
    expect(state.ai.panelOpen).toBe(false)
  })

  it('opening AI from an open drawer closes the drawer first (never two modals)', () => {
    const open = shellReducer(drawer(), { type: 'sidebar/open' })
    const next = shellReducer(open, { type: 'ai/open' })
    expect(next.ai.panelOpen).toBe(true)
    expect(next.sidebar.open).toBe(false)
  })

  it('opening AI from a docked sidebar leaves the (non-modal) sidebar open', () => {
    const next = shellReducer(docked(true), { type: 'ai/open' })
    expect(next.ai.panelOpen).toBe(true)
    expect(next.sidebar.open).toBe(true)
  })

  it('AI state survives the launcher relocating (it lives in shell state, not the button)', () => {
    let state = shellReducer(docked(false), { type: 'ai/open' })
    state = shellReducer(state, { type: 'sidebar/open' }) // launcher moves to the sidebar
    expect(state.ai.panelOpen).toBe(true)
    state = shellReducer(state, { type: 'sidebar/close' }) // ... and back
    expect(state.ai.panelOpen).toBe(true)
  })
})

describe('compact search and reset', () => {
  it('opens and closes the compact search surface', () => {
    let state = shellReducer(docked(false), { type: 'compact-search/open' })
    expect(state.compactSearchOpen).toBe(true)
    state = shellReducer(state, { type: 'compact-search/close' })
    expect(state.compactSearchOpen).toBe(false)
  })

  it('sign-out reset clears every ephemeral flag (M2.35 step 3)', () => {
    let state = shellReducer(docked(true), { type: 'ai/open' })
    state = shellReducer(state, { type: 'compact-search/open' })
    const reset = shellReducer(state, {
      type: 'shell/reset',
      mode: 'docked',
      desktopOpen: false,
    })
    expect(reset).toEqual(initialShellState('docked', false))
  })
})

describe('selectAiPlacement (M2.31 exact rule)', () => {
  it.each([
    ['home', true, 'sidebar'],
    ['other', true, 'sidebar'],
    ['home', false, 'home'],
    ['other', false, 'floating'],
  ] as const)('route %s, sidebar open=%s -> %s', (route, open, expected) => {
    expect(selectAiPlacement(route, open)).toBe(expected)
  })
})

describe('layout selectors', () => {
  it('only a docked, open sidebar takes width; a drawer is an overlay', () => {
    expect(selectSidebarDocked(docked(true))).toBe(true)
    expect(selectSidebarDocked(docked(false))).toBe(false)
    const openDrawer = shellReducer(drawer(), { type: 'sidebar/open' })
    expect(selectSidebarDocked(openDrawer)).toBe(false)
    expect(selectSidebarDrawerOpen(openDrawer)).toBe(true)
  })
})
