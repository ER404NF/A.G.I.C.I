import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

// M9.23 browser journey for the Macro tab against the REAL API and the database seeded by
// `scripts/e2e_seed_news.py`: two invented series recorded through the product's own `add_value`.
// `example.cpi.yoy` has ten monthly releases, each with a consensus written down before it came out
// (the actuals alternate 0.1 above and below it); `example.jobs.level` has one release and no
// consensus at all. Read-only. Self-skips when the owner env vars or the series are missing.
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

async function openMacro(page: Page): Promise<void> {
  const response = await page.request.get('/api/v1/macro-series')
  expect(response.ok()).toBe(true)
  const body = (await response.json()) as { series: string[] }
  test.skip(!body.series.includes('example.cpi.yoy'), 'run scripts/e2e_seed_news.py')
  await page.goto('/app/news')
  await page.getByRole('tab', { name: 'Macro' }).click()
  await expect(page.getByLabel('Series')).toBeVisible()
  await page.getByLabel('Series').selectOption('example.cpi.yoy')
  await expect(
    page.getByRole('list', { name: 'Releases of example.cpi.yoy, newest first' }),
  ).toBeVisible()
}

test('macro: a release shows the actual, the consensus a person wrote, the surprise and where it came from', async ({
  page,
}) => {
  await signIn(page)
  await openMacro(page)
  const list = page.getByRole('list', { name: 'Releases of example.cpi.yoy, newest first' })
  const rows = list.getByRole('listitem')
  await expect(rows).toHaveCount(10)

  // the newest: 2.9 against a consensus of 3, so a miss, with nine earlier surprises to measure it by
  const newest = rows.first()
  await expect(newest).toContainText('Actual2.9%')
  await expect(newest).toContainText('Consensus3%')
  await expect(newest).toContainText('seasonally adjusted')
  await expect(newest).toContainText('Surprise -0.1% (actual minus consensus)')
  await expect(newest).toContainText(/Standardized -0\.9\d+ against 9 earlier surprises\./)
  await expect(newest).toContainText('Consensus from Example Consensus Provider (synthetic)')
  await expect(newest).toContainText('Actual from Example Statistics Office (synthetic)')

  // the eighth earlier surprise is the last one the standardized surprise had to wait for
  await expect(rows.nth(1)).toContainText('Surprise +0.1%')
  await expect(rows.nth(1)).toContainText(/Standardized \+0\.9\d+ against 8 earlier surprises\./)
  await expect(rows.nth(2)).toContainText('only 7 earlier surprises of the 8 needed')
  await expect(rows.last()).toContainText('there are no earlier surprises yet (8 are needed)')

  // the link to the release is a plain https one
  const link = newest.getByRole('link', { name: 'the release' })
  await expect(link).toHaveAttribute('href', 'https://stats.example.invalid/release')
  await expect(link).toHaveAttribute('rel', /noopener/)
})

test('macro: a series with no consensus says why it has no surprise, and shows no zero', async ({
  page,
}) => {
  await signIn(page)
  await openMacro(page)
  await page.getByLabel('Series').selectOption('example.jobs.level')
  const list = page.getByRole('list', { name: 'Releases of example.jobs.level, newest first' })
  const only = list.getByRole('listitem')
  await expect(only).toHaveCount(1)
  await expect(only).toContainText('Actual151 thousand')
  await expect(only).toContainText('Consensusnot recorded')
  await expect(only).toContainText('No surprise: no consensus is on record.')
  await expect(only).toContainText('No standardized surprise: there is no surprise to standardize.')
  await expect(only).not.toContainText(/Surprise [+-]?0/)
})

test('macro: the tab fits a phone', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 })
  await signIn(page)
  await openMacro(page)
  const overflow = await page.evaluate(() => ({
    scroll: document.documentElement.scrollWidth,
    inner: window.innerWidth,
    wide: [...document.querySelectorAll('main *')]
      .filter((element) => element.getBoundingClientRect().right > window.innerWidth + 1)
      .map((element) => `${element.tagName}.${element.className}`.slice(0, 60)),
  }))
  expect(overflow.wide, 'elements wider than the screen').toEqual([])
  expect(overflow.scroll).toBeLessThanOrEqual(overflow.inner)
})

test('macro: no serious accessibility violations, light and dark', async ({ page }) => {
  await signIn(page)
  await openMacro(page)
  const tags = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme })
    const results = await new AxeBuilder({ page }).withTags(tags).analyze()
    const blocking = results.violations
      .filter((v) => v.impact === 'serious' || v.impact === 'critical')
      .map((v) => ({ id: v.id, nodes: v.nodes.slice(0, 3).map((n) => n.target.join(' ')) }))
    expect(blocking, `${scheme}: serious/critical axe violations`).toEqual([])
  }
})
