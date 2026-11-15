# Application shell

Source: `spec/milestones/M02.md`. Code: `apps/web/src/components/app-shell/`,
`apps/web/src/app/shell/`, `apps/web/src/router/`.

## Structure

```text
AppBootstrap -> QueryClientProvider -> ShellProvider -> RouterProvider
ProtectedLayout (fails closed) -> AppShell
  skip link
  AppHeader  [product] [search] [News] [Watchlists] [Profile]
  WorkspaceFrame: <main id="main-content"> (route outlet)  +  docked <aside> (>= 1180 px)
  MobileWatchlistDialog (< 1180 px)   AiPlaceholderDialog   floating AI launcher
```

* One scroll owner: `<main>`. The shell is `100dvh`; the header is sticky (56 px, 52 px
  on mobile).
* Routes: `/login` (public only), `/app` (Home), `/app/news`, `/app/settings`,
  `/app/settings/appearance`, `/app/settings/data-sources`, `/app/instrument/:id`
  (placeholder). Dev-only: `/dev/system`.
* State ownership: URL -> React Router; server data -> TanStack Query; ephemeral shell
  state -> `shell-reducer.ts` (sidebar open/mode, AI panel, compact search).

## AI launcher

Exactly one `AiLauncher` exists at all times (asserted in unit and browser tests):
sidebar open -> in the sidebar footer; otherwise on Home (circular, next to "Ask the
research AI") or floating bottom-right on other routes. The AI dialog state is shell
state, so relocating the button never resets it. The dialog is a truthful placeholder.

## Truthfulness rules

No invented prices, changes, volume, indicators, P/L, headlines or predictions; no
"partner" wording; capability status is text (Available / Configured / Limited /
Blocked / Offline), never colour alone; the AI capability is listed as Blocked.

## Session UX

A network/5xx failure is "unavailable" (retry), never "not signed in". A confirmed 401
on a protected request clears the session and private queries and goes to `/login` with
a safe `returnTo`. Sign-out: logout call -> drop private data -> reset shell state ->
`/login` with `replace`.
