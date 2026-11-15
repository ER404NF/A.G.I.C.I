# ADR-0010 --- Shell state via Context + useReducer

Status: Accepted

Date: 2026-09-21

## Context

The sidebar, the AI panel and the compact search must survive navigation inside `/app`, and the AI launcher must be able to relocate without resetting the AI state.

## Source requirements

`spec/milestones/M02.md` M2.30, M2.31, M2.48-M2.50, M2.79.

## Decision

Ephemeral shell state lives in a `ShellProvider` (React Context + `useReducer`) between the QueryClientProvider and the router; URL state stays in React Router and server state in TanStack Query. AI open/closed is shell state, not launcher state. `selectAiPlacement(route, sidebarOpen)` returns home/sidebar/floating and exactly one `AiLauncher` renders. Only the desktop sidebar preference persists (`tp.ui.preferences.v1`, the only browser-storage key, in one audited module); a drawer always starts closed. No Redux/Zustand.

## Consequences

The reducer is a pure function with exhaustive unit tests. Opening AI from an open drawer closes the drawer first so two modals never stack.
