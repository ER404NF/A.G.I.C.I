import { expect, test, type Page } from '@playwright/test'

// M2.62 / M2.63 visual regression. Deterministic by construction: EVERY API
// response is mocked here (no backend, no live data, no clock, no random ids),
// the populated view uses the DEV-only `?fixture=` identity fixtures, and
// animations/caret are disabled.
//
// Playwright warns that rendering differs by OS/browser build, so baselines are
// only valid in ONE pinned environment. They are therefore OPT-IN
// (`VISUAL=1`) and stored per platform (`-chromium-win32` / `-chromium-linux`).
// The committed baselines were generated on the developer machine; CI must
// generate and review its own Linux set in its pinned image. NEVER run
// `--update-snapshots` automatically in CI (M2.62).
test.skip(!process.env.VISUAL, 'set VISUAL=1 to run screenshot comparisons')

const USER = {
  id: '00000000-0000-4000-8000-000000000001',
  email: 'owner@example.com',
  is_owner: true,
}

const CAPABILITIES = {
  capabilities: [
    [
      'alpaca_iex',
      'Alpaca Market Data - IEX',
      'market_data',
      'blocked',
      'licensed',
      ['Credentials not configured'],
    ],
    [
      'coinbase',
      'Coinbase Exchange public market data',
      'market_data',
      'available',
      'licensed',
      [],
    ],
    [
      'sec_edgar',
      'SEC EDGAR',
      'filings',
      'blocked',
      'official',
      ['Contact details for the request User-Agent are not configured'],
    ],
    [
      'bls',
      'BLS Public Data API',
      'macro',
      'limited',
      'official',
      ['Optional key not configured; lower limits apply'],
    ],
    ['ecb', 'ECB Data Portal - daily FX reference rates', 'macro', 'available', 'official', []],
    ['fred', 'FRED / ALFRED', 'macro', 'configured', 'official', []],
    ['gdelt', 'GDELT DOC 2.0', 'news', 'available', 'public', []],
    [
      'kap_public',
      'KAP public disclosure site',
      'news',
      'blocked',
      'public',
      ['Disabled in the source registry'],
    ],
    ['ai_research', 'AI research', 'ai', 'blocked', null, ['Not connected yet']],
  ].map(([id, display_name, category, status, mode, limitations]) => ({
    id,
    display_name,
    category,
    status,
    mode,
    short_description: null,
    limitations,
  })),
}

async function mockApi(
  page: Page,
  opts: { signedIn: boolean; login?: number } = { signedIn: true },
) {
  await page.route('**/api/v1/auth/me', (route) =>
    opts.signedIn
      ? route.fulfill({ status: 200, json: USER })
      : route.fulfill({ status: 401, json: { error: { code: 'AUTH_REQUIRED', message: 'x' } } }),
  )
  await page.route('**/api/v1/auth/login', (route) =>
    route.fulfill({ status: opts.login ?? 401, json: { error: { code: 'X', message: 'x' } } }),
  )
  // the installed app's setup state, as a development checkout reports it
  await page.route('**/api/v1/setup', (route) =>
    route.fulfill({ status: 200, json: { needs_action: 0, items: [] } }),
  )
  await page.route('**/api/v1/setup/keys', (route) =>
    route.fulfill({ status: 200, json: { desktop: false, items: [] } }),
  )
  await page.route('**/api/v1/meta/capabilities', (route) =>
    route.fulfill({ status: 200, json: CAPABILITIES }),
  )
  // M3: the workspace reads real watchlists; the visual baselines are for the empty state
  await page.route('**/api/v1/watchlists', (route) =>
    route.fulfill({ status: 200, json: { watchlists: [] } }),
  )
  // M3: the data-sources page reads the instrument-master source health from the real API; an
  // unmocked call would reach the dev server, get a 401 and sign the page out mid-test
  await page.route('**/api/v1/instrument-master/sources', (route) =>
    route.fulfill({ status: 200, json: { sources: [] } }),
  )
  // M10: the shell asks whether the assistant has a model (the panel says so before anyone types);
  // an unmocked call would reach the dev server, get a 401 and sign the page out mid-test
  await page.route('**/api/v1/ai/status', (route) =>
    route.fulfill({ status: 200, json: { configured: false, model: null } }),
  )
  // M9: the News page reads the collector's feed; the baseline is for the empty state
  await page.route('**/api/v1/news/sources', (route) =>
    route.fulfill({ status: 200, json: { sources: [] } }),
  )
  await page.route('**/api/v1/news?*', (route) =>
    route.fulfill({ status: 200, json: { items: [], next_cursor: null, as_of: null } }),
  )
}

async function settle(page: Page): Promise<void> {
  await page.waitForLoadState('networkidle')
  await page.evaluate(() => document.fonts.ready)
}

const SHOT = { animations: 'disabled', caret: 'hide', maxDiffPixelRatio: 0.002 } as const

const VIEWPORTS = {
  desktop: { width: 1440, height: 900 },
  laptop: { width: 1280, height: 800 },
  tablet: { width: 1024, height: 768 },
  mobile: { width: 390, height: 844 },
} as const

for (const [name, viewport] of Object.entries(VIEWPORTS)) {
  test.describe(`${name} ${viewport.width}x${viewport.height}`, () => {
    test.use({ viewport })

    test('login', async ({ page }) => {
      await mockApi(page, { signedIn: false })
      await page.goto('/login')
      await page.getByRole('heading', { name: 'Sign in' }).waitFor()
      await settle(page)
      await expect(page).toHaveScreenshot(`login-${name}.png`, SHOT)
    })

    test('home empty, sidebar closed', async ({ page }) => {
      await mockApi(page)
      await page.goto('/app')
      await page.getByText('View all data sources').waitFor()
      await settle(page)
      await expect(page).toHaveScreenshot(`home-empty-closed-${name}.png`, SHOT)
    })

    test('home populated, sidebar closed', async ({ page }) => {
      await mockApi(page)
      await page.goto('/app?fixture=populated')
      await page.getByRole('heading', { name: 'Your workspace' }).waitFor()
      await settle(page)
      await expect(page).toHaveScreenshot(`home-populated-closed-${name}.png`, SHOT)
    })

    test('home empty and populated with the sidebar open', async ({ page }) => {
      await mockApi(page)
      await page.goto('/app')
      await page.getByText('View all data sources').waitFor()
      await page.getByRole('button', { name: 'Show watchlists' }).click()
      await (
        name === 'desktop' || name === 'laptop'
          ? page.getByRole('complementary', { name: 'Watchlists' })
          : page.getByRole('dialog', { name: 'Watchlists' })
      ).waitFor()
      await settle(page)
      await expect(page).toHaveScreenshot(`home-empty-sidebar-open-${name}.png`, SHOT)

      await page.goto('/app?fixture=populated')
      await page.getByRole('heading', { name: 'Your workspace' }).waitFor()
      // desktop keeps its stored open preference; the drawer starts closed after a reload
      if ((await page.getByRole('button', { name: 'Show watchlists' }).count()) > 0) {
        await page.getByRole('button', { name: 'Show watchlists' }).click()
      }
      await page.getByText('US Market').first().waitFor()
      await settle(page)
      await expect(page).toHaveScreenshot(`home-populated-sidebar-open-${name}.png`, SHOT)
    })
  })
}

for (const name of ['desktop', 'mobile'] as const) {
  test.describe(`${name} states`, () => {
    test.use({ viewport: VIEWPORTS[name] })

    test('news, settings, data sources', async ({ page }) => {
      await mockApi(page)
      await page.goto('/app/news')
      await page.getByText('No news source is switched on').first().waitFor()
      await settle(page)
      await expect(page).toHaveScreenshot(`news-empty-${name}.png`, SHOT)

      await page.goto('/app/settings/appearance')
      await page.getByRole('heading', { name: 'Appearance', level: 1 }).waitFor()
      await settle(page)
      await expect(page).toHaveScreenshot(`settings-appearance-${name}.png`, SHOT)

      await page.goto('/app/settings/data-sources')
      await page.getByText('Alpaca Market Data - IEX').waitFor()
      await settle(page)
      await expect(page).toHaveScreenshot(`settings-data-sources-${name}.png`, SHOT)
    })

    test('profile menu and AI panel', async ({ page }) => {
      await mockApi(page)
      await page.goto('/app')
      await page.getByText('View all data sources').waitFor()
      await page.getByRole('button', { name: 'Open profile menu' }).click()
      await page.getByRole('menuitem', { name: 'Settings' }).waitFor()
      await expect(page).toHaveScreenshot(`profile-menu-open-${name}.png`, SHOT)
      await page.keyboard.press('Escape')

      await page.getByRole('button', { name: 'Ask the research AI' }).click()
      // desktop: docked beside the page; mobile: a modal sheet (M10.48)
      await page
        .getByRole(name === 'mobile' ? 'dialog' : 'complementary', { name: 'AI Research' })
        .waitFor()
      await expect(page).toHaveScreenshot(`ai-dialog-open-${name}.png`, SHOT)
    })

    test('login error states', async ({ page }) => {
      await mockApi(page, { signedIn: false, login: 401 })
      await page.goto('/login')
      await page.getByLabel('Username').fill('owner@example.com')
      await page.getByLabel('Password', { exact: true }).fill('not-the-password')
      await page.getByRole('button', { name: 'Sign in' }).click()
      await page.getByRole('alert').filter({ hasText: 'incorrect' }).waitFor()
      await expect(page).toHaveScreenshot(`login-invalid-credentials-${name}.png`, SHOT)

      await page.unroute('**/api/v1/auth/login')
      await page.route('**/api/v1/auth/login', (route) =>
        route.fulfill({ status: 503, json: { error: { code: 'X', message: 'x' } } }),
      )
      await page.getByRole('button', { name: 'Sign in' }).click()
      await page.getByRole('alert').filter({ hasText: 'temporarily unavailable' }).waitFor()
      await expect(page).toHaveScreenshot(`login-service-unavailable-${name}.png`, SHOT)
    })

    test('long names do not break the shell and cause no horizontal scroll (M2.100)', async ({
      page,
    }) => {
      await mockApi(page)
      await page.goto('/app?fixture=long')
      await page.getByRole('heading', { name: 'Your workspace' }).waitFor()
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      )
      expect(overflow).toBeLessThanOrEqual(0)
      await settle(page)
      await expect(page).toHaveScreenshot(`home-long-names-${name}.png`, SHOT)
    })
  })
}
