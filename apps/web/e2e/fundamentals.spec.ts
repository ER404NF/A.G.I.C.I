import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

// M8 browser journey against the REAL API and the database seeded by `scripts/e2e_seed.py` and
// `scripts/e2e_seed_fundamentals.py`: invented company Initech (instrument INIT), invented numbers,
// pushed through the product's own ingestion, normalization and event code. Read-only, so it does
// not race the other specs.
const email = process.env.E2E_OWNER_EMAIL
const password = process.env.E2E_OWNER_PASSWORD

test.use({ viewport: { width: 1440, height: 900 } })

async function signIn(page: Page, username: string, secret: string): Promise<void> {
  await page.goto('/login')
  await page.getByLabel('Username').fill(username)
  await page.getByLabel('Password', { exact: true }).fill(secret)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app/)
  await expect(page.getByRole('main')).toBeVisible()
}

// Finds INIT, checks the fundamentals seed is there, and opens the instrument page.
async function openInit(page: Page): Promise<void> {
  const search = await page.request.get('/api/v1/instruments/search?q=INIT')
  const items = ((await search.json()) as { items?: { instrument_id: string; symbol: string }[] })
    .items
  const init = items?.find((item) => item.symbol === 'INIT')
  test.skip(!init, 'seed data missing: run scripts/e2e_seed.py against the E2E db')
  const detail = await page.request.get(`/api/v1/instruments/${init!.instrument_id}`)
  const issuers = ((await detail.json()) as { issuers: { issuer_id: string }[] }).issuers
  let seeded = false
  for (const issuer of issuers) {
    const response = await page.request.get(`/api/v1/issuers/${issuer.issuer_id}/filings`)
    if (response.ok() && ((await response.json()) as { total: number }).total > 0) seeded = true
  }
  test.skip(!seeded, 'fundamentals seed missing: run scripts/e2e_seed_fundamentals.py')
  await page.goto(`/app/instrument/${init!.instrument_id}`)
  await expect(page.getByRole('heading', { name: 'INIT', level: 1 })).toBeVisible()
}

function section(page: Page) {
  return page.locator('section[aria-labelledby="sec-fundamentals"]')
}

test('fundamentals: values open their provenance, in every period view', async ({ page }) => {
  // Match the throwaway owner defaults in e2e_seed.py for local runs.
  await signIn(page, email ?? 'owner@example.com', password ?? 'devpassword123')
  await page.getByRole('combobox', { name: 'Global search' }).fill('INIT')
  const result = page.getByRole('option', { name: /\bINIT\b/ })
  await expect(result).toContainText('Initech Software Inc.')
  await result.click()
  await expect(page.getByRole('heading', { name: 'INIT', level: 1 })).toBeVisible()
  const fundamentals = section(page)
  await expect(fundamentals.getByRole('heading', { name: 'Fundamentals' })).toBeVisible()
  await expect(fundamentals).toContainText('Initech Software Inc.')

  // Quarterly is the default: numbers come from the real API, grouped like a statement
  const revenue = fundamentals.getByRole('button', { name: /^Revenue, 2026-03-31: \$140M\./ })
  await expect(revenue).toBeVisible()
  await expect(
    fundamentals.getByRole('button', { name: /^Net income, 2026-03-31: \$16M\./ }),
  ).toBeVisible()
  await expect(
    fundamentals.getByRole('button', { name: /^Total assets, 2026-03-31: \$1\.02B\./ }),
  ).toBeVisible()
  await expect(fundamentals.getByText('Income statement')).toBeVisible()
  await expect(fundamentals.getByText('Balance sheet')).toBeVisible()

  // a value opens where it came from: the exact number, the source tag, the filing, UTC times
  await revenue.click()
  const dialog = page.getByRole('dialog', { name: /Revenue, 2026-03-31 — where this came from/ })
  await expect(dialog).toBeVisible()
  await expect(dialog).toContainText('140000000')
  await expect(dialog).toContainText('Reported by the company')
  await expect(dialog).toContainText('us-gaap:Revenues')
  await expect(dialog).toContainText('0009990001-26-000005')
  await expect(dialog).toContainText('2026-05-05 20:00:00 UTC') // the regulator's acceptance time
  await expect(dialog.getByRole('link', { name: 'Open the filing' })).toHaveAttribute(
    'href',
    'https://www.sec.gov/Archives/edgar/data/9990001/000999000126000005/0009990001-26-000005.htm',
  )
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await expect(revenue).toBeFocused() // focus comes back to the value it opened from

  // annual: fiscal-year columns, with the balance sheet matched onto them
  await fundamentals.getByRole('radio', { name: 'Annual' }).check()
  await expect(
    fundamentals.getByRole('button', { name: /^Revenue, 2025-12-31: \$460M\./ }),
  ).toBeVisible()
  await expect(
    fundamentals.getByRole('button', { name: /^Total assets, 2025-12-31: \$990M\./ }),
  ).toBeVisible()

  // TTM: computed here (said so), and a window that cannot be summed says why instead of a number
  await fundamentals.getByRole('radio', { name: 'TTM' }).check()
  await expect(fundamentals.getByText(/computed here, not filed/)).toBeVisible()
  const ttm = fundamentals.getByRole('button', { name: /^Revenue, 2026-03-31: \$500M, derived/ })
  await expect(ttm).toBeVisible() // 110 + 120 + 130 + 140
  await expect(
    fundamentals.getByRole('button', { name: /^Revenue, 2025-12-31: \$460M, derived/ }),
  ).toBeVisible() // 100 + 110 + 120 + 130
  await fundamentals.getByRole('button', { name: /^Revenue, 2025-06-30: n\/a, derived/ }).click()
  await expect(page.getByRole('dialog')).toContainText('Unavailable: a quarter is missing')
  await page.keyboard.press('Escape')
  await ttm.click()
  const window = page.getByRole('dialog')
  await expect(window).toContainText('Q0 + Q-1 + Q-2 + Q-3')
  await expect(window).toContainText('Derived here, not reported by the company')
  await expect(window).toContainText('4 normalized quarterly facts')
  await page.keyboard.press('Escape')
})

test('fundamentals: filings and events come from the same real filings', async ({ page }) => {
  test.skip(!email || !password, 'needs E2E_OWNER_EMAIL/E2E_OWNER_PASSWORD')
  await signIn(page, email!, password!)
  await openInit(page)
  const fundamentals = section(page)

  await fundamentals.getByRole('tab', { name: 'Filings' }).click()
  await expect(fundamentals.getByText('Showing 6 of 6.')).toBeVisible()
  const rows = fundamentals.getByRole('row')
  await expect(rows.filter({ hasText: '10-K' })).toHaveCount(1)
  await expect(rows.filter({ hasText: '10-Q' })).toHaveCount(4)
  // filed date, acceptance moment and period end are three different columns
  const eightK = rows.filter({ hasText: '8-K' })
  await expect(eightK).toContainText('2026-06-10')
  await expect(eightK).toContainText('2026-06-10 13:30:00 UTC')
  await fundamentals.getByLabel('Form').selectOption('8-K')
  await expect(fundamentals.getByText('Showing 1 of 1.')).toBeVisible()
  await fundamentals.getByLabel('Form').selectOption('')

  await fundamentals.getByRole('tab', { name: 'Events' }).click()
  const events = fundamentals.getByRole('list', { name: 'Company events, newest first' })
  await expect(events.getByRole('listitem')).toHaveCount(6)
  const first = events.getByRole('listitem').first()
  await expect(first).toContainText('8-K filed') // newest first
  await expect(first).toContainText('Items: 2.02,9.01')
  await expect(first).toContainText('SEC')
  await expect(first.getByRole('link', { name: /Open the source/ })).toHaveAttribute(
    'href',
    /^https:\/\/www\.sec\.gov\//,
  )
})

test('fundamentals: two filings are compared with the context a bare delta would lack', async ({
  page,
}) => {
  test.skip(!email || !password, 'needs E2E_OWNER_EMAIL/E2E_OWNER_PASSWORD')
  await signIn(page, email!, password!)
  await openInit(page)
  const fundamentals = section(page)
  await fundamentals.getByRole('tab', { name: 'Compare' }).click()

  // the Q1 2026 10-Q against the 10-K before it: each filing's own reporting period, side by side
  await fundamentals
    .getByLabel('Current filing')
    .selectOption({ label: '10-Q filed 2026-05-05, period ending 2026-03-31' })
  await fundamentals
    .getByLabel('Compared with')
    .selectOption({ label: '10-K filed 2026-02-20, period ending 2025-12-31' })
  const table = fundamentals.getByRole('table')
  await expect(table).toBeVisible()

  const revenue = table.getByRole('row', { name: /^Revenue/ }).first()
  // the quarter is set against the quarter (Q4, $130M), not against the $460M year ending that day
  await expect(revenue).toContainText('$140M')
  await expect(revenue).toContainText('$130M')
  await expect(revenue).toContainText('+$10M')
  await expect(revenue).toContainText('+7.692308%')
  await expect(table.getByRole('row', { name: /Net income/ })).toContainText('+$1M')
  await expect(table.getByRole('row', { name: /Total assets/ })).toContainText('+3.030303%')
  // the year-to-year figure only the 10-K carries is shown as left over, never as a delta
  await expect(
    table.getByRole('row', { name: /Revenue/ }).filter({ hasText: 'only in the previous filing' }),
  ).toContainText('$460M')

  // an amendment comparison needs an amendment: the server says so and the UI shows its reason
  await fundamentals.getByLabel('Comparison').selectOption('amendment_diff')
  await expect(fundamentals.getByText('These filings cannot be compared that way')).toBeVisible()
  await expect(fundamentals.getByText(/needs the current filing to be an amendment/)).toBeVisible()
})

test('fundamentals: no serious accessibility violations, light and dark', async ({ page }) => {
  test.skip(!email || !password, 'needs E2E_OWNER_EMAIL/E2E_OWNER_PASSWORD')
  await signIn(page, email!, password!)
  await openInit(page)
  const fundamentals = section(page)
  await expect(fundamentals.getByRole('button', { name: /^Revenue, 2026-03-31/ })).toBeVisible()
  const tags = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme })
    for (const tab of ['Overview', 'Filings', 'Compare', 'Events']) {
      await fundamentals.getByRole('tab', { name: tab }).click()
      await expect(fundamentals.getByRole('tab', { name: tab })).toHaveAttribute(
        'aria-selected',
        'true',
      )
      const results = await new AxeBuilder({ page })
        .include('section[aria-labelledby="sec-fundamentals"]')
        .withTags(tags)
        .analyze()
      const blocking = results.violations
        .filter((v) => v.impact === 'serious' || v.impact === 'critical')
        .map((v) => ({ id: v.id, nodes: v.nodes.slice(0, 3).map((n) => n.target.join(' ')) }))
      expect(blocking, `${scheme} / ${tab}: serious/critical axe violations`).toEqual([])
    }
  }
})

test('fundamentals: the seeded knowledge cutoff survives reload and chart navigation', async ({ page }) => {
  await signIn(page, email ?? 'owner@example.com', password ?? 'devpassword123')
  await page.getByRole('combobox', { name: 'Global search' }).fill('INIT')
  await page.getByRole('option', { name: /\bINIT\b/ }).click()
  const panel = section(page)
  const date = panel.getByLabel('As of (end of day UTC)')
  const cutoff = '2026-06-11'
  const previous = '2026-06-10'
  const revenue = panel.getByRole('button', { name: /^Revenue, 2026-03-31: \$140M\./ })
  const atDate = async (day: string) => {
    const response = page.waitForResponse(r => {
      const url = new URL(r.url())
      return url.pathname.endsWith('/fundamentals') && url.searchParams.get('as_of') === day + 'T23:59:59.999999Z'
    })
    await date.fill(day)
    expect((await response).status()).toBe(200)
    await expect(page).toHaveURL(new RegExp('as_of=' + day))
  }
  await expect(revenue).toBeVisible()
  await atDate(previous)
  await expect(panel.getByText('No fundamentals in this dataset are available for this view by the end of ' + previous + ' UTC.')).toBeVisible()
  await expect(panel.getByRole('button', { name: /^Revenue,/ })).toHaveCount(0)
  await atDate(cutoff)
  await expect(revenue).toBeVisible()
  await revenue.click()
  const dialog = page.getByRole('dialog')
  for (const field of ['140000000', 'us-gaap:Revenues', '0009990001-26-000005', '2026-05-05 20:00:00 UTC']) await expect(dialog).toContainText(field)
  await expect(dialog.getByRole('link', { name: 'Open the filing' })).toHaveAttribute('href', 'https://www.sec.gov/Archives/edgar/data/9990001/000999000126000005/0009990001-26-000005.htm')
  await page.keyboard.press('Escape')
  await expect(revenue).toBeFocused()
  await page.getByRole('button', { name: '15m', exact: true }).click()
  await expect(page).toHaveURL(new RegExp('as_of=' + cutoff))
  await page.reload()
  await expect(date).toHaveValue(cutoff)
  await expect(revenue).toBeVisible()
  await expect(page.getByRole('button', { name: '15m', exact: true })).toHaveAttribute('aria-pressed', 'true')
  const historical = page.url()
  await page.getByRole('combobox', { name: 'Global search' }).fill('ACME')
  await page.getByRole('option', { name: /\bACME\b/ }).click()
  await expect(page.getByRole('heading', { name: 'ACME', level: 1 })).toBeVisible()
  await page.goBack()
  await expect(page).toHaveURL(historical)
  await expect(date).toHaveValue(cutoff)
  await panel.getByRole('button', { name: 'Clear date' }).click()
  await expect(page).not.toHaveURL(/as_of=/)
  await page.reload()
  await expect(date).toHaveValue('')
  await expect(revenue).toBeVisible()
  await expect(page.getByRole('button', { name: '15m', exact: true })).toHaveAttribute('aria-pressed', 'true')
})
