import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { expect, test, type Page } from '@playwright/test'

// M9.27 browser journey against the REAL API, the real database and the real WebSocket: with the
// Events tab open, a market event is written by ANOTHER process (as `news classify` or `news
// filings` would write one), the API's poller notices it and pushes `market_event.created` over the
// tab's system socket, and the list shows it without the page being reloaded. The event is removed
// again afterwards. Self-skips when the owner env vars are missing.
const email = process.env.E2E_OWNER_EMAIL
const password = process.env.E2E_OWNER_PASSWORD

test.skip(!email || !password, 'needs a running backend and E2E_OWNER_EMAIL/E2E_OWNER_PASSWORD')

test.use({ viewport: { width: 1440, height: 900 } })

// Playwright runs from apps/web
const API_DIR = path.resolve(process.cwd(), '..', 'api')
const SCRIPT = path.resolve(process.cwd(), '..', '..', 'scripts', 'e2e_live_event.py')

function run(...args: string[]): string {
  return execFileSync('uv', ['run', 'python', SCRIPT, ...args], {
    cwd: API_DIR,
    env: { ...process.env, POSTGRES_DB: process.env.POSTGRES_DB ?? 'trading_platform_e2e' },
    encoding: 'utf8',
    shell: process.platform === 'win32',
  }).trim()
}

async function signIn(page: Page): Promise<void> {
  await page.goto('/login')
  await page.getByLabel('Username').fill(email!)
  await page.getByLabel('Password', { exact: true }).fill(password!)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app/)
  await expect(page.getByRole('main')).toBeVisible()
}

test('live: an event written by another process appears in the open Events tab without a reload', async ({
  page,
}) => {
  await signIn(page)
  await page.goto('/app/news')
  await page.getByRole('tab', { name: 'Events' }).click()
  const cards = page.getByRole('list', { name: 'Events, newest first' }).getByRole('listitem')
  await expect(page.getByLabel('Type of event')).toBeVisible()
  // the system socket is open (its hello has been heard) before anything is written
  await page.evaluate(() => {
    ;(window as unknown as { __loaded: number }).__loaded = 1
  })
  await page.waitForTimeout(1500)
  const rated = cards.filter({ hasText: 'Credit rating' })
  const before = await rated.count()

  const eventId = run('create')
  try {
    expect(eventId).toMatch(/^[0-9a-f-]{36}$/)
    await expect
      .poll(async () => rated.count(), {
        timeout: 20_000,
        intervals: [250],
      })
      .toBe(before + 1)
    // the same page: nothing reloaded it
    expect(await page.evaluate(() => (window as unknown as { __loaded?: number }).__loaded)).toBe(1)
  } finally {
    run('delete', eventId)
  }
})
