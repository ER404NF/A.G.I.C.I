import type { Page } from '@playwright/test'

// The e2e owner's watchlists are ONE persistent, shared set, and both the save dialog and the Watchlists
// page read one detail request per list in it before they show anything. A spec that makes lists and
// leaves them behind therefore slows every later run (and every parallel worker) a little more, until the
// 5 s expectations in those same specs start to time out. So a spec that creates lists archives them again
// (soft: the product's own archive, nothing is destroyed), by the exact names it made and nothing else.
//
// Best effort by design: it runs from `afterEach`, where a second error would bury the real one, so a
// failure to clean up never fails the test; a leak shows up as a growing list count instead.
export async function archiveWatchlistsNamed(page: Page, names: readonly string[]): Promise<void> {
  // the product's own client echoes the CSRF cookie in a header on every state-changing call
  const csrf = (await page.context().cookies()).find((cookie) => cookie.name === 'trading_csrf')
  if (!csrf) return // never signed in: nothing was created

  const listed = await page.request.get('/api/v1/watchlists')
  if (!listed.ok()) return
  const { watchlists } = (await listed.json()) as {
    watchlists: { watchlist_id: string; name: string }[]
  }
  for (const list of watchlists.filter((w) => names.includes(w.name))) {
    await page.request.delete(`/api/v1/watchlists/${list.watchlist_id}`, {
      headers: { 'X-CSRF-Token': csrf.value },
    })
  }
}
