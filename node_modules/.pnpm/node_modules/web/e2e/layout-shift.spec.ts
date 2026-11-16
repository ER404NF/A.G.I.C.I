import { expect, test, type Page } from '@playwright/test'

// M2 (spec/milestones/M02.md line 120): "Loading states do not jump the whole layout." The spec gives no
// number, so the assertion uses the Core Web Vitals boundary for a good score (0.1) as the project's own
// bar; the measured values are printed so a regression shows before it crosses it. Measured with the
// browser's own layout-shift entries (input-driven shifts excluded, as the metric defines it) on a full
// page load of each route.
//
// It measures the PRODUCTION build: the development server injects its styles with JavaScript after the
// first paint, which shifts every page and says nothing about the product. Run it with
//   pnpm build && pnpm exec vite preview --host 127.0.0.1 --port 5173 --strictPort
// and the API up; against the dev server it skips and says so.
const email = process.env.E2E_OWNER_EMAIL
const password = process.env.E2E_OWNER_PASSWORD
const CLS_BUDGET = 0.1

test.skip(!email || !password, 'needs a running backend and E2E_OWNER_EMAIL/E2E_OWNER_PASSWORD')

declare global {
  interface Window {
    __cls: number
    __shifts: string[]
  }
}

async function signIn(page: Page): Promise<void> {
  await page.goto('/login')
  await page.getByLabel('Username').fill(email!)
  await page.getByLabel('Password', { exact: true }).fill(password!)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app/)
  await expect(page.getByRole('main')).toBeVisible()
}

/** One observer per document, installed before any page script runs. It also notes what moved. */
async function observeLayoutShift(page: Page): Promise<void> {
  await page.addInitScript(() => {
    window.__cls = 0
    window.__shifts = []
    const box = (r: DOMRectReadOnly) =>
      `${Math.round(r.x)},${Math.round(r.y)} ${Math.round(r.width)}x${Math.round(r.height)}`
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries() as unknown as {
        value: number
        hadRecentInput: boolean
        startTime: number
        sources?: {
          node: Element | null
          previousRect: DOMRectReadOnly
          currentRect: DOMRectReadOnly
        }[]
      }[]) {
        if (entry.hadRecentInput) continue
        window.__cls += entry.value
        for (const source of entry.sources ?? []) {
          const text = (source.node?.textContent ?? '').trim().slice(0, 30)
          window.__shifts.push(
            `${Math.round(entry.startTime)}ms ${entry.value.toFixed(3)} ${source.node?.tagName.toLowerCase()} "${text}" ${box(source.previousRect)} -> ${box(source.currentRect)}`,
          )
        }
      }
    }).observe({ type: 'layout-shift', buffered: true })
  })
}

async function loadAndMeasure(page: Page, path: string): Promise<{ cls: number; moved: string[] }> {
  await page.goto(path)
  await expect(page.getByRole('main')).toBeVisible()
  await page.waitForTimeout(1500) // let late data arrive
  return page.evaluate(() => ({ cls: window.__cls, moved: window.__shifts }))
}

async function requireProductionBuild(page: Page): Promise<void> {
  await page.goto('/login')
  const isDevServer = await page.evaluate(
    () => document.querySelector('script[src*="@vite/client"]') !== null,
  )
  test.skip(isDevServer, 'serves the dev server: layout shift is measured on the production build')
}

for (const [name, viewport] of [
  ['desktop', { width: 1440, height: 900 }],
  ['mobile', { width: 390, height: 844 }],
] as const) {
  test(`${name}: a full page load of each route stays within the layout-shift budget`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport)
    await observeLayoutShift(page)
    await requireProductionBuild(page)
    await signIn(page)
    const results: Record<string, number> = {}
    const moved: Record<string, string[]> = {}
    for (const path of ['/app', '/app/news', '/app/settings', '/app/settings/data-sources']) {
      const measured = await loadAndMeasure(page, path)
      results[path] = measured.cls
      moved[path] = measured.moved
    }
    info.annotations.push({ type: 'cls', description: JSON.stringify(results) })
    console.log(`CLS ${name}:`, JSON.stringify(results))
    for (const [path, value] of Object.entries(results)) {
      const what = moved[path]!.join(String.fromCharCode(10))
      expect(value, `${path} shifted ${value}: ${what}`).toBeLessThan(CLS_BUDGET)
    }
  })
}

test('the instrument page with its chart does not jump while it loads', async ({ page }, info) => {
  await observeLayoutShift(page)
  await requireProductionBuild(page)
  await signIn(page)
  const found = await page.request.get('/api/v1/instruments/search?q=ACME')
  const body = (await found.json()) as { items?: { instrument_id: string; symbol?: string }[] }
  const acme = body.items?.find((item) => item.symbol === 'ACME') ?? body.items?.[0]
  test.skip(!acme, 'seed data missing: run scripts/e2e_seed.py against the E2E db')
  await page.goto(`/app/instrument/${acme!.instrument_id}`)
  await expect(page.getByRole('region', { name: / candlestick chart/ })).toBeVisible()
  await page.waitForTimeout(2000)
  const value = await page.evaluate(() => window.__cls)
  info.annotations.push({ type: 'cls', description: String(value) })
  console.log('CLS instrument page:', value)
  expect(value).toBeLessThan(CLS_BUDGET)
})
