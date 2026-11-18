import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'
import { archiveWatchlistsNamed } from './archive-watchlists'

// M3.12 management journey against the REAL API and the seeded throwaway database
// (see instruments.spec.ts / scripts/e2e_seed.py). Every run uses uniquely named lists.
const email = process.env.E2E_OWNER_EMAIL
const password = process.env.E2E_OWNER_PASSWORD

test.skip(!email || !password, 'needs a running backend and E2E_OWNER_EMAIL/E2E_OWNER_PASSWORD')
test.use({ viewport: { width: 1440, height: 900 } })

async function signIn(page: Page): Promise<void> {
  await page.goto('/login')
  await page.getByLabel('Username').fill(email!)
  await page.getByLabel('Password', { exact: true }).fill(password!)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app/)
  await expect(page.getByRole('main')).toBeVisible()
}

async function requireSeed(page: Page): Promise<void> {
  const response = await page.request.get('/api/v1/instruments/search?q=ACME')
  const body = (await response.json()) as { items?: unknown[] }
  test.skip(!body.items?.length, 'seed data missing: run scripts/e2e_seed.py against the E2E db')
}

async function saveTo(page: Page, query: string, symbol: string, list: string): Promise<void> {
  await page.getByRole('combobox', { name: 'Global search' }).fill(query)
  await page.getByRole('option', { name: new RegExp(symbol) }).click()
  await expect(page.getByRole('heading', { name: symbol, level: 1 })).toBeVisible()
  await page.getByRole('button', { name: 'Save to watchlist' }).click()
  const dialog = page.getByRole('dialog', { name: `Save ${symbol} to a watchlist` })
  await dialog.getByRole('button', { name: `Add ${symbol} to ${list}` }).click()
  await expect(dialog.getByRole('button', { name: `Remove ${symbol} from ${list}` })).toBeVisible()
  await page.keyboard.press('Escape')
  // wait for the dialog to finish closing and hand focus back to its trigger; typing before
  // that races the focus restore, which blurs (and so closes) the search results
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Save to watchlist' })).toBeFocused()
}

// The watchlists this test made, archived again afterwards (pass or fail) so the shared owner's set of
// lists does not grow with every run: see archive-watchlists.ts.
const madeWatchlists: string[] = []
test.afterEach(async ({ page }) => {
  const names = madeWatchlists.splice(0)
  if (names.length > 0) await archiveWatchlistsNamed(page, names).catch(() => undefined)
})

test('create, rename, reorder, fill, export, re-import check and archive', async ({ page }) => {
  await signIn(page)
  await requireSeed(page)
  const stamp = Date.now()
  const first = `Alpha ${stamp}`
  const second = `Beta ${stamp}`
  const renamed = `Gamma ${stamp}`
  madeWatchlists.push(first, second, renamed) // `first` is renamed to `renamed` below

  await page.goto('/app/watchlists')
  for (const name of [first, second]) {
    await page.getByLabel('New watchlist').fill(name)
    await page.getByRole('button', { name: 'Create watchlist' }).click()
    await expect(page.getByRole('region', { name })).toBeVisible()
  }

  // duplicate name (case-insensitive) is refused with a clear message
  await page.getByLabel('New watchlist').fill(first.toUpperCase())
  await page.getByRole('button', { name: 'Create watchlist' }).click()
  await expect(page.getByText('You already have a watchlist with that name.')).toBeVisible()

  // rename
  await page.getByRole('button', { name: `Rename ${first}` }).click()
  await page.getByLabel(`Rename ${first}`).fill(renamed)
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByRole('region', { name: renamed })).toBeVisible()
  await expect(page.getByRole('region', { name: first })).toHaveCount(0)

  // reorder: move the newer list above the renamed one
  const names = () =>
    page
      .getByRole('region')
      .evaluateAll((els) =>
        els.map((el) => el.querySelector('h2')?.textContent ?? '').filter(Boolean),
      )
  const isAbove = async () => {
    const all = await names()
    return all.indexOf(second) < all.indexOf(renamed)
  }
  // New lists are appended to the owner's ONE ordered set, and other specs make theirs in it while this
  // one runs, so a list of theirs can land between these two and a single "Move up" is not always
  // enough (seen in a failing trace: the list moved up one place and two others still sat above it).
  // Keep moving it up, each click moving it exactly one place, until it is above - bounded, and never
  // a click once it is.
  for (let moves = 0; moves < 10 && !(await isAbove()); moves += 1) {
    const before = (await names()).indexOf(second)
    await page.getByRole('button', { name: `Move ${second} up` }).click()
    await expect.poll(async () => (await names()).indexOf(second)).toBe(before - 1)
  }
  await expect.poll(isAbove).toBe(true)

  // fill one list from an instrument page, then reorder/remove inside the list
  await saveTo(page, 'acme', 'ACME', renamed)
  await saveTo(page, 'globex', 'GLOBX', renamed)
  await page.goto('/app/watchlists')
  const region = page.getByRole('region', { name: renamed })
  const symbols = () => region.getByRole('link').allTextContents()
  await expect.poll(async () => (await symbols()).length).toBe(2)
  await region.getByRole('button', { name: `Move GLOBX up in ${renamed}` }).click()
  await expect.poll(async () => (await symbols())[0]).toContain('GLOBX')

  // export JSON: a real download with the list and the stable identity fields
  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('button', { name: /Export JSON/ }).click(),
  ])
  const path = await download.path()
  const fs = await import('node:fs/promises')
  const exported = JSON.parse(await fs.readFile(path, 'utf-8')) as {
    schema_version: number
    watchlists: { name: string; items: { instrument_id: string; symbol: string }[] }[]
  }
  expect(exported.schema_version).toBe(1)
  const mine = exported.watchlists.find((w) => w.name === renamed)
  expect(mine?.items.map((i) => i.symbol)).toEqual(['GLOBX', 'ACME'])
  expect(mine?.items[0]?.instrument_id).toMatch(/^[0-9a-f-]{36}$/)

  // re-importing the same file is checked first and is a no-op merge
  await page.getByLabel(/Import a watchlist file/).setInputFiles({
    name: 'export.json',
    mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify(exported)),
  })
  await page.getByRole('button', { name: 'Check file' }).click()
  await expect(page.getByText('Check result (nothing has been changed)')).toBeVisible()
  await expect(page.getByText(/0 new lists · 0 to add/)).toBeVisible()

  // a file with an unknown market-less ticker is reported, never guessed
  await page.getByLabel(/Import a watchlist file/).setInputFiles({
    name: 'tickers.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(`watchlist_name,symbol\n${renamed},DUPL\n${renamed},NOSUCH\n`),
  })
  await page.getByRole('button', { name: 'Check file' }).click()
  await expect(page.getByText('Ambiguous (1)')).toBeVisible()
  await expect(page.getByText('Not found (1)')).toBeVisible()

  // archive asks first, then hides the list without touching the instruments
  await page.getByRole('button', { name: `Archive ${second}` }).click()
  await expect(page.getByRole('dialog', { name: `Archive ${second}?` })).toBeVisible()
  await page.getByRole('dialog').getByRole('button', { name: 'Archive' }).click()
  await expect(page.getByRole('region', { name: second })).toHaveCount(0)
  await expect(page.getByRole('region', { name: renamed })).toBeVisible()
})

for (const [name, viewport] of [
  ['desktop', { width: 1440, height: 900 }],
  ['mobile', { width: 390, height: 844 }],
] as const) {
  for (const theme of ['dark', 'light'] as const) {
    test(`accessibility: watchlists page (${name}, ${theme})`, async ({ page }) => {
      await page.setViewportSize(viewport)
      await signIn(page)
      await requireSeed(page)
      await page.goto('/app/watchlists')
      await expect(page.getByRole('heading', { name: 'Watchlists', level: 1 })).toBeVisible()
      await page.evaluate((t) => document.documentElement.setAttribute('data-theme', t), theme)
      const results = await new AxeBuilder({ page })
        .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
        .analyze()
      const blocking = results.violations
        .filter((v) => v.impact === 'serious' || v.impact === 'critical')
        .map((v) => ({ id: v.id, nodes: v.nodes.slice(0, 3).map((n) => n.target.join(' ')) }))
      expect(blocking, `watchlists ${name} ${theme}`).toEqual([])
    })
  }
}
