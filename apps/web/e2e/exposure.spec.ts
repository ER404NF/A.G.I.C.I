import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'
import { readFile } from 'node:fs/promises'

// ADR-0105 browser journey against the REAL API and the database seeded by
// `scripts/e2e_seed_exposure.py`: small saved pieces of real EPA and USGS records. The feature stays
// off, so nothing is downloaded. Self-skips without the owner env vars or the seed.
const email = process.env.E2E_OWNER_EMAIL
const password = process.env.E2E_OWNER_PASSWORD

test.skip(!email || !password, 'needs a running backend and E2E_OWNER_EMAIL/E2E_OWNER_PASSWORD')
test.describe.configure({ mode: 'serial' })
test.use({ viewport: { width: 1440, height: 1000 } })

const HOLDING = 'Searles Valley Minerals'

async function open(page: Page): Promise<void> {
  await page.goto('/login')
  await page.getByLabel('Username').fill(email!)
  await page.getByLabel('Password', { exact: true }).fill(password!)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app/)
  const events = await page.request.get('/api/v1/exposure/events')
  const body = (await events.json()) as { events?: { source_event_id: string }[] }
  const seeded = body.events?.some((event) => event.source_event_id === 'ci38457511')
  test.skip(!seeded, 'exposure seed missing: run scripts/e2e_seed_exposure.py against the E2E db')
  await page.goto('/app/exposure')
  await expect(page.getByRole('heading', { name: 'Physical exposure', level: 1 })).toBeVisible()
  await expect(page.getByRole('list', { name: 'Events' })).toBeVisible()
}

async function noViolations(page: Page, state: string): Promise<void> {
  const tags = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']
  const results = await new AxeBuilder({ page }).withTags(tags).analyze()
  const blocking = results.violations
    .filter((v) => v.impact === 'serious' || v.impact === 'critical')
    .map((v) => ({ id: v.id, nodes: v.nodes.slice(0, 3).map((n) => n.target.join(' ')) }))
  expect(blocking, `${state}: serious/critical axe violations`).toEqual([])
}

test('from a holdings file to a saved report, without leaving this computer', async ({
  page,
  baseURL,
}) => {
  const outside: string[] = []
  const addresses: string[] = []
  page.on('request', (request) => {
    const url = new URL(request.url())
    addresses.push(decodeURIComponent(request.url()))
    if (url.protocol.startsWith('http') && url.host !== new URL(baseURL!).host)
      outside.push(request.url())
  })
  await open(page)
  // a clean start, whatever an earlier run left
  const old = page.getByRole('button', { name: `Remove ${HOLDING}` })
  await expect(page.getByLabel('Company name', { exact: true })).toBeVisible()
  await page.waitForLoadState('networkidle')
  if (await old.count()) {
    await old.click()
    await expect(old).toHaveCount(0)
  }

  await page.getByLabel('CSV file with company names').setInputFiles({
    name: 'holdings.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(`name,weight\n${HOLDING},5\n,1\n`),
  })
  await expect(
    page.getByText('1 of 2 lines can be added. Nothing has been added yet.'),
  ).toBeVisible()
  await expect(page.getByText(/Line 3: a company name is needed/)).toBeVisible()
  await page.getByRole('button', { name: 'Add 1 holding' }).click()
  await expect(page.getByText('No owner name confirmed, so it cannot show up yet.')).toBeVisible()

  await page.getByRole('button', { name: /M7.1 Ridgecrest/ }).click()
  await expect(page.getByText(/No site here is linked to a holding you confirmed/)).toBeVisible()

  await page.getByRole('button', { name: `Find owner names for ${HOLDING}` }).click()
  await page.getByRole('button', { name: 'Decide about SEARLES VALLEY MINERALS INC' }).click()
  const yes = page.getByRole('button', { name: `Yes, this is ${HOLDING}` })
  await expect(yes).toBeDisabled() // no basis, no link
  await page.getByLabel('How do you know?').fill('Its own web site')
  await yes.click()
  await expect(page.getByText(/1 site, highest 7.2/)).toBeVisible()
  await expect(page.getByRole('img', { name: /Map of M7.1/ })).toBeVisible()
  const table = page.getByRole('region', { name: 'Affected sites table' })
  await expect(table.getByRole('row', { name: /Searles Valley Minerals.*7\.2/ })).toBeVisible()

  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('button', { name: 'Save report' }).click(),
  ])
  const report = await readFile((await download.path())!, 'utf8')
  expect(report).toContain(HOLDING)
  expect(report).toContain('Reconstructed')

  expect(outside).toEqual([])
  expect(addresses.filter((address) => /searles/i.test(address))).toEqual([])
})

test('an earlier moment uses the earlier map and says it is reconstructed', async ({ page }) => {
  await open(page)
  await page.getByLabel('Look from this moment (UTC)').fill('2019-09-01T00:00')
  await expect(page.getByRole('button', { name: /M5.4 Coalson Draw/ })).toHaveCount(0)
  await page.getByRole('button', { name: /M7.1 Ridgecrest/ }).click()
  await expect(page.getByText('Did not exist yet at this moment')).toBeVisible()
  await expect(
    page.getByRole('listitem').filter({ hasText: /^us\/ci38457511.*In use$/ }),
  ).toBeVisible()
  await page.getByRole('button', { name: 'Back to now' }).click()
  await expect(page.getByRole('button', { name: /M5.4 Coalson Draw/ })).toBeVisible()
})

test('filters, a narrow screen and accessibility', async ({ page }) => {
  await open(page)
  await page.getByRole('button', { name: /M5.4 Coalson Draw/ }).click()
  await page.getByLabel('Shaking').selectOption('6')
  await expect(page.getByRole('heading', { name: 'Affected sites (1)' })).toBeVisible()
  await expect(page.getByRole('img', { name: /with 1 affected sites/ })).toBeVisible()
  const background = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor)
  const seen = new Set<string>()
  for (const theme of ['light', 'dark'] as const) {
    await page.evaluate((value) => {
      document.documentElement.setAttribute('data-theme', value)
    }, theme)
    seen.add(await background())
    await noViolations(page, theme)
  }
  expect(seen.size).toBe(2) // the theme really changed
  await page.setViewportSize({ width: 390, height: 844 })
  const wide = await page.evaluate(
    () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
  )
  expect(wide).toBe(false)
  await noViolations(page, 'narrow')
  // the header has one more link now: nothing may cover the search button
  await page.getByRole('button', { name: 'Search', exact: true }).click()
  await expect(page.getByRole('dialog', { name: 'Search markets' })).toBeVisible()
})
