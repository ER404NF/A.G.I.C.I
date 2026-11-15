import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'
import { archiveWatchlistsNamed } from './archive-watchlists'

// M3 browser journey against the REAL API and a database seeded by
// `scripts/e2e_seed.py` (synthetic listing files through the real import ->
// reconcile -> search-index pipeline; never the development database). Self-skips
// when the owner env vars are missing or the seed data is not there.
const email = process.env.E2E_OWNER_EMAIL
const password = process.env.E2E_OWNER_PASSWORD

test.skip(!email || !password, 'needs a running backend and E2E_OWNER_EMAIL/E2E_OWNER_PASSWORD')

async function signIn(page: Page): Promise<void> {
  await page.goto('/login')
  await page.getByLabel('Username').fill(email!)
  await page.getByLabel('Password', { exact: true }).fill(password!)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app/)
  await expect(page.getByRole('main')).toBeVisible() // shell rendered (any viewport)
}

async function requireSeed(page: Page): Promise<void> {
  const response = await page.request.get('/api/v1/instruments/search?q=ACME')
  const body = (await response.json()) as { items?: unknown[] }
  test.skip(!body.items?.length, 'seed data missing: run scripts/e2e_seed.py against the E2E db')
}

test.use({ viewport: { width: 1440, height: 900 } })

test('search finds a seeded instrument and opens its identity page', async ({ page }) => {
  await signIn(page)
  await requireSeed(page)

  await page.getByRole('combobox', { name: 'Global search' }).fill('acme rob')
  const option = page.getByRole('option', { name: /ACME/ })
  await expect(option).toBeVisible()
  await expect(option).toContainText('Acme Robotics Inc.')
  await expect(option).toContainText('XNAS')
  await option.click()

  await expect(page).toHaveURL(/\/app\/instrument\/[0-9a-f-]{36}$/)
  await expect(page.getByRole('heading', { name: 'ACME', level: 1 })).toBeVisible()
  // M5: a real chart canvas is drawn by the library, and with no stored market data the page says
  // so plainly instead of drawing or inventing anything.
  const chart = page.getByRole('region', { name: /^ACME candlestick chart/ })
  await expect(chart).toBeVisible()
  await expect(chart.locator('canvas').first()).toBeVisible()
  await expect(
    page.getByText('No stored market data exists for this instrument and timeframe yet.'),
  ).toBeVisible()
  await page.getByRole('button', { name: '15m' }).click()
  await expect(page.getByRole('button', { name: '15m' })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByRole('heading', { name: 'Where this came from' })).toBeVisible()
  await expect(page).toHaveTitle(/^ACME — /)
})

test('a symbol on two markets lists both, labelled', async ({ page }) => {
  await signIn(page)
  await requireSeed(page)
  await page.getByRole('combobox', { name: 'Global search' }).fill('dupl')
  const options = page.getByRole('option')
  await expect(options).toHaveCount(2)
  const text = (await options.allTextContents()).join(' | ')
  expect(text).toContain('XNYS')
  expect(text).toContain('XNAS')
})

test('typo-tolerant and Turkish-insensitive search reach the same instrument', async ({ page }) => {
  await signIn(page)
  await requireSeed(page)
  await page.getByRole('combobox', { name: 'Global search' }).fill('globex')
  await expect(page.getByRole('option', { name: /GLOBX/ })).toBeVisible()
  await page.getByRole('combobox', { name: 'Global search' }).fill('inithec')
  await expect(page.getByRole('option', { name: /INIT/ })).toBeVisible()
})

// The watchlists this test made, archived again afterwards (pass or fail) so the shared owner's set of
// lists does not grow with every run: see archive-watchlists.ts.
const madeWatchlists: string[] = []
test.afterEach(async ({ page }) => {
  const names = madeWatchlists.splice(0)
  if (names.length > 0) await archiveWatchlistsNamed(page, names).catch(() => undefined)
})

test('save to a new watchlist, see it in the sidebar, remove it again', async ({ page }) => {
  await signIn(page)
  await requireSeed(page)
  const listName = `E2E ${Date.now()}`
  madeWatchlists.push(listName)

  await page.getByRole('combobox', { name: 'Global search' }).fill('wayne')
  await page.getByRole('option', { name: /WAYNE/ }).click()
  await expect(page.getByRole('heading', { name: 'WAYNE', level: 1 })).toBeVisible()

  await page.getByRole('button', { name: 'Save to watchlist' }).click()
  const dialog = page.getByRole('dialog', { name: 'Save WAYNE to a watchlist' })
  await dialog.getByLabel('New watchlist').fill(listName)
  await dialog.getByRole('button', { name: 'Create and add' }).click()
  await expect(dialog.getByRole('button', { name: `Remove WAYNE from ${listName}` })).toBeVisible()
  await expect(
    dialog
      .getByRole('listitem')
      .filter({ hasText: listName })
      .getByText(/saved here/),
  ).toBeVisible()

  // adding twice is impossible from the UI and harmless from the API
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toHaveCount(0)

  await page.getByRole('button', { name: 'Show watchlists' }).click()
  const aside = page.getByRole('complementary', { name: 'Watchlists' })
  // the docked sidebar lists the first 12 lists and links to the rest, so with a long-lived
  // E2E database the new list is either shown there or reachable through "View all"
  await expect(
    aside
      .getByRole('region', { name: listName })
      .getByRole('link', { name: /WAYNE/ })
      .or(aside.getByRole('link', { name: /View all \d+ watchlists/ })),
  ).toBeVisible()
  await aside.getByRole('link', { name: 'Manage' }).click()
  await expect(page).toHaveURL(/\/app\/watchlists$/)
  // inside `main`: the docked sidebar is still open and, while it shows this list too (it lists the
  // first 12), has a region of the same name with its own WAYNE link, so the page-wide locator matched
  // twice whenever the sidebar had finished loading by the time this ran
  await expect(
    page
      .getByRole('main')
      .getByRole('region', { name: listName })
      .getByRole('link', { name: /WAYNE/ }),
  ).toBeVisible()
  await page.goBack()
  await expect(page.getByRole('heading', { name: 'WAYNE', level: 1 })).toBeVisible()

  // remove it again through the dialog
  await page.getByRole('button', { name: 'Save to watchlist' }).click()
  await page
    .getByRole('dialog', { name: 'Save WAYNE to a watchlist' })
    .getByRole('button', { name: `Remove WAYNE from ${listName}` })
    .click()
  await expect(
    page
      .getByRole('dialog', { name: 'Save WAYNE to a watchlist' })
      .getByRole('button', { name: `Add WAYNE to ${listName}` }),
  ).toBeVisible()
})

test('an unknown instrument id shows a not-found state, not a crash', async ({ page }) => {
  await signIn(page)
  await page.goto('/app/instrument/00000000-0000-4000-8000-000000000000')
  await expect(page.getByText('Instrument not found')).toBeVisible()
  await page.goto('/app/instrument/not-a-uuid')
  await expect(page.getByText('Instrument not found')).toBeVisible()
})

// M2.60 applies to every new surface: zero serious/critical axe violations, both themes
// and both widths, on the search list, the instrument page and the save dialog.
const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']

async function scan(page: Page, label: string): Promise<void> {
  const results = await new AxeBuilder({ page }).withTags(TAGS).analyze()
  const blocking = results.violations
    .filter((v) => v.impact === 'serious' || v.impact === 'critical')
    .map((v) => ({
      id: v.id,
      impact: v.impact,
      nodes: v.nodes.slice(0, 3).map((n) => n.target.join(' ')),
    }))
  expect(blocking, `${label}: serious/critical axe violations`).toEqual([])
}

for (const [name, viewport] of [
  ['desktop', { width: 1440, height: 900 }],
  ['mobile', { width: 390, height: 844 }],
] as const) {
  for (const theme of ['dark', 'light'] as const) {
    test(`accessibility: search results, instrument page and save dialog (${name}, ${theme})`, async ({
      page,
    }) => {
      await page.setViewportSize(viewport)
      await signIn(page)
      await requireSeed(page)
      await page.evaluate((t) => document.documentElement.setAttribute('data-theme', t), theme)

      const search =
        name === 'desktop'
          ? page.getByRole('combobox', { name: 'Global search' })
          : page.getByRole('combobox', { name: 'Search markets' })
      if (name === 'mobile') await page.getByRole('button', { name: 'Search', exact: true }).click()
      await search.fill('acme')
      await expect(page.getByRole('option', { name: /ACME/ })).toBeVisible()
      await scan(page, `search results ${name} ${theme}`)

      await page.getByRole('option', { name: /ACME/ }).click()
      await expect(page.getByRole('heading', { name: 'ACME', level: 1 })).toBeVisible()
      await scan(page, `instrument page ${name} ${theme}`)

      await page.getByRole('button', { name: 'Save to watchlist' }).click()
      await expect(page.getByRole('dialog', { name: 'Save ACME to a watchlist' })).toBeVisible()
      await scan(page, `save dialog ${name} ${theme}`)
    })
  }
}

// M5 against REAL stored data: needs a crypto pair with bars backfilled from the public Coinbase
// candles source (`instrument-master refresh --source coinbase_public_products`, then
// `market-data backfill --execute`). Skips itself when that has not been done.
test('a backfilled crypto instrument draws real candles with its named source', async ({
  page,
}) => {
  await signIn(page)
  const found = await page.request.get('/api/v1/instruments/search?q=BTC-USD')
  const items = ((await found.json()) as { items?: { instrument_id: string; symbol: string }[] })
    .items
  const btc = items?.find((item) => item.symbol === 'BTC-USD')
  test.skip(!btc, 'no BTC-USD instrument: import the Coinbase products first')
  await page.goto(`/app/instrument/${btc!.instrument_id}`)
  const status = page.getByRole('status').filter({ hasText: /bars|No stored market data/ })
  await expect(status).toBeVisible({ timeout: 15_000 })
  test.skip(/No stored market data/.test((await status.textContent()) ?? ''), 'no bars backfilled')
  await expect(status).toContainText(/\d+ bars · source coinbase_exchange/)
  const canvas = page.getByRole('region', { name: /^BTC-USD candlestick chart/ }).locator('canvas')
  await expect(canvas.first()).toBeVisible()
  // the canvas actually has drawn pixels (not a blank surface)
  const drawn = await canvas.first().evaluate((node) => {
    const el = node as HTMLCanvasElement
    const context = el.getContext('2d')
    if (context === null) return false
    const { data } = context.getImageData(0, 0, el.width, el.height)
    let painted = 0
    for (let i = 3; i < data.length; i += 4) if (data[i] !== 0) painted += 1
    return painted > 100
  })
  expect(drawn).toBe(true)
})

// M6 on the chart: the SERVER calculates; the browser only asks. Needs the same backfilled data.
// One big sequential test, not several small ones: every chart-indicator e2e test shares the same
// owner's one "Default Analysis" layout row against the real (persistent, non-CI) database, and
// Playwright runs files in parallel — a second test touching that same row concurrently would
// race with this one (found exactly this way while adding the dialog assertions below: a second,
// separate test picked up EMA AND this test's RSI, then failed a strict-mode selector match).
// These two change state that every chart shares (the one "Default Analysis" indicator layout, and a
// drawing on BTC-USD): run in parallel, one test's EMA and RSI panes resize the chart under the
// other's drag and the handle is not where it was measured. A group that runs in order, in one
// worker, makes each start from the other's cleaned-up state.
test.describe.serial('charts that change shared state', () => {
  test('adding indicators draws server-calculated overlays and panes on the chart', async ({
    page,
  }) => {
    await signIn(page)
    const found = await page.request.get('/api/v1/instruments/search?q=BTC-USD')
    const items = ((await found.json()) as { items?: { instrument_id: string; symbol: string }[] })
      .items
    const btc = items?.find((item) => item.symbol === 'BTC-USD')
    test.skip(!btc, 'no BTC-USD instrument: import the Coinbase products first')
    await page.goto(`/app/instrument/${btc!.instrument_id}`)
    const status = page.getByRole('status').filter({ hasText: /bars|No stored market data/ })
    await expect(status).toBeVisible({ timeout: 15_000 })
    test.skip(
      /No stored market data/.test((await status.textContent()) ?? ''),
      'no bars backfilled',
    )

    const calculations: number[] = []
    let lastEma: number | null = null // the server's own newest EMA value, to check the legend against
    page.on('response', (response) => {
      if (!response.url().includes('/api/v1/indicators/calculate')) return
      calculations.push(response.status())
      void response
        .json()
        .then(
          (body: {
            series?: { indicator_id: string; points: { values: Record<string, number | null> }[] }[]
          }) => {
            const value = body.series?.find((s) => s.indicator_id === 'ema')?.points.at(-1)
              ?.values.value
            if (typeof value === 'number') lastEma = value
          },
        )
        .catch(() => undefined)
    })
    for (const label of ['Exponential Moving Average', 'Relative Strength Index']) {
      await page.getByRole('button', { name: 'Indicators' }).click()
      await page.getByRole('button', { name: label }).click()
    }
    const list = page.getByRole('list', { name: 'Indicators on the chart' })
    await expect(list).toContainText('EMA')
    await expect(list).toContainText('RSI')
    await expect.poll(() => calculations.at(-1), { timeout: 15_000 }).toBe(200)

    // M6.179-M6.181 (acceptance 261-262): the legend shows each indicator's LATEST value, follows the
    // chart's one shared crosshair onto an earlier bar, and returns to the latest when the pointer
    // leaves. Found live that the values are real calculations, not placeholders: a different bar
    // must give different numbers.
    const legend = page.getByRole('group', { name: 'Indicator values' })
    await expect(legend).toContainText('EMA')
    await expect(legend).toContainText('RSI')
    await expect(legend).toContainText(/\d/)
    await expect(legend).not.toHaveAttribute('aria-live', /.+/) // never announced (M6.275)
    // wait for the calculation to settle: the first answer can be for an earlier loaded window
    await expect
      .poll(
        async () => {
          const before = await legend.textContent()
          await page.waitForTimeout(500)
          return before === (await legend.textContent())
        },
        { timeout: 15_000 },
      )
      .toBe(true)
    const latest = (await legend.textContent()) ?? ''
    // acceptance 262: with no pointer on the chart the legend shows the NEWEST value - the server's
    // own last point. Found live: the chart's own load-time crosshair move once made it show an old
    // bar's value here until the first hover.
    expect(lastEma).not.toBeNull()
    expect(latest).toContain(
      lastEma!.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
    )
    const chartBox = await page
      .getByRole('region', { name: /^BTC-USD candlestick chart/ })
      .boundingBox()
    expect(chartBox).not.toBeNull()
    const { x, y, width, height } = chartBox!
    // The loaded bars can be a small cluster inside the plot (empty space has no bar, so the legend
    // correctly stays on the latest value there, and a warm-up bar correctly shows no number): sweep
    // across until the pointer is on a bar with a real, different EMA value.
    const emaNumber = /EMA \(\d+\) [\d,]+\.\d+/
    let hovered = latest
    for (let step = 1; step <= 48; step += 1) {
      await page.mouse.move(x + (width * step) / 49, y + height * 0.3)
      await page.waitForTimeout(60)
      hovered = (await legend.textContent()) ?? ''
      if (hovered !== latest && emaNumber.test(hovered)) break
    }
    expect(hovered).not.toBe(latest)
    expect(hovered).toMatch(emaNumber)
    await page.mouse.move(x + width / 2, y - 60) // off the chart
    await expect.poll(async () => (await legend.textContent()) ?? '').toBe(latest)

    // M6.251 / acceptance 247: a multi-line overlay (Bollinger Bands: upper, basis, lower) calculates
    // on the server and its three lines get three DIFFERENT colours, matched by the legend swatches.
    // Added with the KEYBOARD ALONE (acceptance 266): opening puts focus in the search box, Escape
    // closes and returns focus to the button, choosing a result by Enter returns it there too (found
    // live: it used to fall to <body>, and Escape did nothing).
    const picker = page.getByRole('button', { name: 'Indicators' })
    const addPanel = page.getByRole('region', { name: 'Add an indicator' })
    await picker.focus()
    await page.keyboard.press('Enter')
    await expect(page.getByLabel('Search indicators')).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(addPanel).toHaveCount(0)
    await expect(picker).toBeFocused()
    await page.keyboard.press('Enter')
    await page.keyboard.type('bollinger')
    await page.keyboard.press('Tab')
    await page.keyboard.press('Enter')
    await expect(addPanel).toHaveCount(0)
    await expect(picker).toBeFocused()
    await expect(legend).toContainText(
      /BB \(20, 2, SMA\) upper [\d,]+\.\d+ basis [\d,]+\.\d+ lower/,
    )
    const bandColours = await legend
      .locator('xpath=./span[contains(., "BB")]')
      .locator('[aria-hidden="true"]')
      .evaluateAll((nodes) => nodes.map((node) => getComputedStyle(node).backgroundColor))
    expect(bandColours).toHaveLength(3)
    expect(new Set(bandColours).size).toBe(3)

    // M6.347 item 276: the settings dialog is a real modal (Radix Dialog), not a hand-rolled `<div>`
    // with no Escape handling, no focus trap and no returned focus — found by auditing the
    // acceptance inventory, fixed by rebuilding it on the same primitive as the app's other dialogs.
    const trigger = page.getByRole('button', { name: /^EMA \(\d+\) settings$/ })
    await trigger.click()
    const dialog = page.getByRole('dialog')
    await expect(dialog).toBeVisible()
    await scan(page, 'indicator settings dialog')
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    await expect(trigger).toBeFocused()

    // Leave the shared default layout as empty as it was found: this test is not the only one that
    // may run against a persistent (non-CI) database, and a leftover indicator would otherwise
    // accumulate across manual re-runs.
    await page.getByRole('button', { name: /^Remove BB/ }).click()
    await expect(list).not.toContainText('BB')
    await page.getByRole('button', { name: /^Remove RSI/ }).click()
    await expect(list).not.toContainText('RSI')
    await page.getByRole('button', { name: /^Remove EMA/ }).click()
    await expect(list).not.toContainText('EMA')
  })

  // M6.130-M6.133 (acceptance 216, 224, 226, 228): live indicators ride the SAME authenticated
  // market-data socket. Real API, real socket: the browser subscribes the chart's visible instances,
  // the server answers for each one, and removing the instance releases it. Only ONE socket exists.
  test('indicators subscribe live on the one market-data socket and are released with the instance', async ({
    page,
  }) => {
    await signIn(page)
    const found = await page.request.get('/api/v1/instruments/search?q=BTC-USD')
    const items = ((await found.json()) as { items?: { instrument_id: string; symbol: string }[] })
      .items
    const btc = items?.find((item) => item.symbol === 'BTC-USD')
    test.skip(!btc, 'no BTC-USD instrument: import the Coinbase products first')
    const sockets: string[] = []
    const sent: string[] = []
    const received: string[] = []
    page.on('websocket', (socket) => {
      sockets.push(socket.url())
      if (!socket.url().includes('/ws/market-data')) return
      socket.on('framesent', (frame) => sent.push(String(frame.payload)))
      socket.on('framereceived', (frame) => received.push(String(frame.payload)))
    })
    await page.goto(`/app/instrument/${btc!.instrument_id}`)
    const status = page.getByRole('status').filter({ hasText: /bars|No stored market data/ })
    await expect(status).toBeVisible({ timeout: 15_000 })
    test.skip(
      /No stored market data/.test((await status.textContent()) ?? ''),
      'no bars backfilled',
    )

    await page.getByRole('button', { name: 'Indicators' }).click()
    await page.getByRole('button', { name: 'Exponential Moving Average' }).click()
    const list = page.getByRole('list', { name: 'Indicators on the chart' })
    try {
      await expect(list).toContainText('EMA')

      const ackOf = () => received.find((frame) => frame.includes('"indicator_subscription_ack"'))
      await expect.poll(ackOf, { timeout: 15_000 }).toBeTruthy()
      const ack = JSON.parse(ackOf()!) as { accepted: unknown[]; rejected: unknown[] }
      expect(ack.rejected).toEqual([])
      expect(ack.accepted).toHaveLength(1)
      const subscribe = JSON.parse(
        sent.find((frame) => frame.includes('"indicator_subscribe"'))!,
      ) as Record<string, unknown>
      expect(subscribe).toMatchObject({
        type: 'indicator_subscribe',
        instrument_id: btc!.instrument_id,
        session_policy: 'REGULAR_ONLY',
        instances: [{ indicator_id: 'ema' }],
      })
      // candles and indicators share one connection; the page opens no second one for either
      expect(sockets.filter((url) => url.includes('/ws/market-data'))).toHaveLength(1)

      await page.getByRole('button', { name: /^Remove EMA/ }).click()
      await expect(list).not.toContainText('EMA')
      await expect
        .poll(() => sent.some((frame) => frame.includes('"indicator_unsubscribe"')), {
          timeout: 10_000,
        })
        .toBe(true)
    } finally {
      // whatever happened above, this test leaves the shared default layout as it found it
      const remove = page.getByRole('button', { name: /^Remove / })
      while ((await remove.count()) > 0) {
        await remove.first().click()
        await page.waitForTimeout(200)
      }
    }
  })

  // M6.52-M6.53, M6.221-M6.223 (acceptance 143-145, 248): VWAP on a real chart. The server places the
  // bars in sessions (crypto: the UTC day) and the anchor the person picks changes the answer.
  test('VWAP draws on the chart from the server and the anchor choice changes it', async ({
    page,
  }) => {
    await signIn(page)
    const found = await page.request.get('/api/v1/instruments/search?q=BTC-USD')
    const items = ((await found.json()) as { items?: { instrument_id: string; symbol: string }[] })
      .items
    const btc = items?.find((item) => item.symbol === 'BTC-USD')
    test.skip(!btc, 'no BTC-USD instrument: import the Coinbase products first')
    type Answer = { series?: { indicator_id: string; error: string | null; points: unknown[] }[] }
    const answers: Answer[] = []
    page.on('response', (response) => {
      if (!response.url().includes('/api/v1/indicators/calculate')) return
      void response
        .json()
        .then((body: Answer) => answers.push(body))
        .catch(() => undefined)
    })
    await page.goto(`/app/instrument/${btc!.instrument_id}`)
    const status = page.getByRole('status').filter({ hasText: /bars|No stored market data/ })
    await expect(status).toBeVisible({ timeout: 15_000 })
    test.skip(
      /No stored market data/.test((await status.textContent()) ?? ''),
      'no bars backfilled',
    )
    const list = page.getByRole('list', { name: 'Indicators on the chart' })
    try {
      await page.getByRole('button', { name: 'Indicators' }).click()
      await page.getByRole('button', { name: 'Volume Weighted Average Price' }).click()
      await expect(list).toContainText('VWAP')
      await expect
        .poll(
          () =>
            answers.some((a) =>
              a.series?.some(
                (s) => s.indicator_id === 'vwap' && s.error === null && s.points.length > 0,
              ),
            ),
          { timeout: 15_000 },
        )
        .toBe(true)
      // the page does not say the anchors are unavailable
      await expect(page.getByText(/session anchors for this market are not available/)).toHaveCount(
        0,
      )
    } finally {
      const remove = page.getByRole('button', { name: /^Remove / })
      while ((await remove.count()) > 0) {
        await remove.first().click()
        await page.waitForTimeout(200)
      }
    }
  })

  // M7: drawing tools on the real chart, against the real API and database. Own instrument-scoped
  // rows only (drawings belong to one instrument), so unlike the indicator layout it cannot collide
  // with the other chart tests; it still removes what it drew, for the persistent E2E database.
  test('drawing tools place, persist across a reload, and delete', async ({ page, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write']) // M7.76-M7.77
    await signIn(page)
    const found = await page.request.get('/api/v1/instruments/search?q=BTC-USD')
    const items = ((await found.json()) as { items?: { instrument_id: string; symbol: string }[] })
      .items
    const btc = items?.find((item) => item.symbol === 'BTC-USD')
    test.skip(!btc, 'no BTC-USD instrument: import the Coinbase products first')
    // M7.43-M7.49: the real bars behind this chart, captured as they load (before `goto`, so none are
    // missed), so the magnet check below can confirm a snapped price against the server's own OHLC
    // rather than just trusting the UI.
    // Every bar any response delivered, keyed by start time: a later history request for an older,
    // empty range must not wipe out the bars that are actually on the chart.
    type SeenBar = { bar_start_ns: string; open: string; high: string; low: string; close: string }
    const seenBars = new Map<string, SeenBar>()
    let bars: SeenBar[] = []
    page.on('response', (response) => {
      if (
        response.url().includes('/api/v1/market-data/bars') &&
        response.request().method() === 'GET'
      ) {
        void response
          .json()
          .then((body: { bars?: SeenBar[] }) => {
            for (const bar of body.bars ?? []) seenBars.set(bar.bar_start_ns, bar)
            bars = [...seenBars.values()]
          })
          .catch(() => undefined)
      }
    })
    await page.goto(`/app/instrument/${btc!.instrument_id}`)
    const status = page.getByRole('status').filter({ hasText: /bars|No stored market data/ })
    await expect(status).toBeVisible({ timeout: 15_000 })
    test.skip(
      /No stored market data/.test((await status.textContent()) ?? ''),
      'no bars backfilled',
    )
    await expect.poll(() => bars.length, { timeout: 10_000 }).toBeGreaterThan(0)

    const chart = page.getByRole('region', { name: /^BTC-USD candlestick chart/ })
    const box = (await chart.boundingBox())!
    const at = (fx: number, fy: number) => ({
      x: box.x + box.width * fx,
      y: box.y + box.height * fy,
    })
    const saved: number[] = []
    page.on('response', (response) => {
      if (response.url().includes('/api/v1/drawings') && response.request().method() === 'POST')
        saved.push(response.status())
    })

    // two clicks make a trend line; the status line says what each click does
    await page.getByRole('button', { name: 'Trend line' }).click()
    await expect(
      page.getByText(/Trend line: click the chart to place the first of 2 points/),
    ).toBeVisible()
    const first = at(0.25, 0.65)
    const second = at(0.7, 0.3)
    await page.mouse.click(first.x, first.y)
    await expect(
      page.getByText('Trend line: click to place point 2 of 2. Escape cancels.'),
    ).toBeVisible()
    await page.mouse.click(second.x, second.y)
    await expect.poll(() => saved.at(-1), { timeout: 10_000 }).toBe(201)
    await expect(page.getByText(/^Selected Trend line\./)).toBeVisible()

    // M7.9: dragging its second handle moves only that anchor and saves once, on release. Placing
    // added a status line AND the object-list summary above the chart, shifting it down: wait for
    // both to actually be on screen before re-measuring, or a slow (parallel-worker) run can still
    // catch the box mid-reflow and aim at the wrong spot.
    const patched: number[] = []
    page.on('response', (response) => {
      if (response.url().includes('/api/v1/drawings') && response.request().method() === 'PATCH')
        patched.push(response.status())
    })
    await expect(page.getByText('Drawings on this chart (1)')).toBeVisible({ timeout: 10_000 })
    // measure only once the chart has stopped moving (two identical reads in a row), so a slow run
    // that is still reflowing cannot make the drag aim at where the handle used to be
    let afterPlacing = (await chart.boundingBox())!
    for (let attempt = 0; attempt < 30; attempt++) {
      await page.waitForTimeout(100)
      const next = (await chart.boundingBox())!
      const still =
        next.x === afterPlacing.x &&
        next.y === afterPlacing.y &&
        next.width === afterPlacing.width &&
        next.height === afterPlacing.height
      afterPlacing = next
      if (still) break
    }
    const handle = {
      x: afterPlacing.x + afterPlacing.width * 0.7,
      y: afterPlacing.y + afterPlacing.height * 0.3,
    }
    await page.mouse.move(handle.x, handle.y)
    await page.mouse.down()
    await page.mouse.move(handle.x + 40, handle.y - 30, { steps: 8 })
    await page.mouse.up()
    await expect.poll(() => patched.at(-1), { timeout: 10_000 }).toBe(200)

    // M7.72-M7.73: Ctrl+Z reverts the drag (another PATCH, back to the pre-drag anchors), Ctrl+Shift+Z
    // re-applies it
    const draggedPoint2 = await page.getByText(/^Selected Trend line\./).textContent()
    await page.keyboard.press('Control+z')
    await expect.poll(() => patched.length, { timeout: 10_000 }).toBe(2)
    await expect(page.getByRole('button', { name: 'Redo' })).toBeEnabled()
    expect(await page.getByText(/^Selected Trend line\./).textContent()).not.toBe(draggedPoint2)
    await page.keyboard.press('Control+Shift+z')
    await expect.poll(() => patched.length, { timeout: 10_000 }).toBe(3)
    expect(await page.getByText(/^Selected Trend line\./).textContent()).toBe(draggedPoint2)

    // M7.43-M7.49: with the magnet on STRONG, dragging the same handle again must land the SAVED
    // anchor exactly on one of the real OHLC values of whatever bar the drop point is nearest to, not
    // merely near it — checked against the same bars the chart itself loaded, independently of the UI.
    const patchedBodies: {
      anchors: { time_ns: string; price: string | null; snap_source?: string }[]
    }[] = []
    page.on('response', (response) => {
      if (response.url().includes('/api/v1/drawings') && response.request().method() === 'PATCH') {
        void response
          .json()
          .then((body: (typeof patchedBodies)[number]) => patchedBodies.push(body))
          .catch(() => undefined)
      }
    })
    await page.getByRole('button', { name: 'Magnet: Off' }).click()
    await page.getByRole('button', { name: 'Magnet: Weak' }).click()
    await expect(page.getByRole('button', { name: 'Magnet: Strong' })).toBeVisible()
    // redo (above) left the dragged handle at (handle.x + 40, handle.y - 30); move it again from there
    const draggedHandle = { x: handle.x + 40, y: handle.y - 30 }
    await page.mouse.move(draggedHandle.x, draggedHandle.y)
    await page.mouse.down()
    await page.mouse.move(draggedHandle.x + 25, draggedHandle.y + 55, { steps: 8 })
    await page.mouse.up()
    await expect.poll(() => patched.length, { timeout: 10_000 }).toBe(4)
    await expect.poll(() => patchedBodies.length, { timeout: 10_000 }).toBeGreaterThan(0)
    const snappedAnchor = patchedBodies.at(-1)!.anchors[1]!
    const snappedBar = bars.find((b) => b.bar_start_ns === snappedAnchor.time_ns)
    expect(snappedBar, `no bar found for time_ns ${snappedAnchor.time_ns}`).toBeTruthy()
    expect([snappedBar!.open, snappedBar!.high, snappedBar!.low, snappedBar!.close]).toContain(
      snappedAnchor.price,
    )
    // M7.49: the saved anchor also records WHICH OHLC field it landed on, not just that the price
    // happens to match one of the four
    const FIELD_BY_SOURCE: Record<string, string> = {
      OHLC_OPEN: snappedBar!.open,
      OHLC_HIGH: snappedBar!.high,
      OHLC_LOW: snappedBar!.low,
      OHLC_CLOSE: snappedBar!.close,
    }
    expect(snappedAnchor.snap_source).toBeDefined()
    expect(FIELD_BY_SOURCE[snappedAnchor.snap_source!]).toBe(snappedAnchor.price)
    // back to OFF (one more step in the OFF -> WEAK -> STRONG -> OFF cycle), so the horizontal line
    // placed next is not also pulled onto a candle level
    await page.getByRole('button', { name: 'Magnet: Strong' }).click()
    await expect(page.getByRole('button', { name: 'Magnet: Off' })).toBeVisible()

    // M7.47: holding Ctrl inverts the magnet for ONE placement, without ever touching the persistent
    // OFF setting. Placed (not dragged): a handle's exact pixel position after an earlier SNAPPED drag
    // cannot be predicted from mouse coordinates alone — the chart redraws it at the snapped price, not
    // at the pointer's release point, found the hard way building this very check (see M07.md). A
    // single-click, TIME_AND_PRICE tool (a horizontal ray) so the saved anchor carries a real time_ns to
    // look its bar up by; deleted again right away so it does not disturb the counts every later
    // assertion in this test relies on.
    let ctrlDrawing: {
      drawing_id: string
      anchors: (typeof patchedBodies)[number]['anchors']
    } | null = null
    page.on('response', (response) => {
      if (response.url().includes('/api/v1/drawings') && response.request().method() === 'POST') {
        void response
          .json()
          .then((body: typeof ctrlDrawing) => (ctrlDrawing = body))
          .catch(() => undefined)
      }
    })
    await page.getByRole('button', { name: 'Horizontal ray' }).click()
    const ctrlPoint = at(0.5, 0.45)
    await page.keyboard.down('Control')
    await page.mouse.click(ctrlPoint.x, ctrlPoint.y)
    await page.keyboard.up('Control')
    await expect.poll(() => ctrlDrawing !== null, { timeout: 10_000 }).toBe(true)
    await expect(page.getByRole('button', { name: 'Magnet: Off' })).toBeVisible() // never stored
    const ctrlAnchor = ctrlDrawing!.anchors[0]!
    const ctrlBar = bars.find((b) => b.bar_start_ns === ctrlAnchor.time_ns)
    expect(ctrlBar, `no bar found for time_ns ${ctrlAnchor.time_ns}`).toBeTruthy()
    expect(ctrlAnchor.snap_source).toBeDefined()
    expect(
      {
        OHLC_OPEN: ctrlBar!.open,
        OHLC_HIGH: ctrlBar!.high,
        OHLC_LOW: ctrlBar!.low,
        OHLC_CLOSE: ctrlBar!.close,
      }[ctrlAnchor.snap_source!],
    ).toBe(ctrlAnchor.price)
    // delete it: it was only here to prove the Ctrl-invert, not a drawing the rest of this test expects.
    // Placing it (arming a different tool) replaced the trend line's own selection with the new ray,
    // auto-selected the moment it was created — deleting it then leaves NOTHING selected, so the trend
    // line is explicitly re-selected afterward, restoring the one invariant every later block relies on.
    // The object list's <details> starts (and must stay) closed between blocks — every later block opens
    // it itself with its own first click — so this one is closed again right after, undoing its own open.
    await expect(page.getByText('Drawings on this chart (2)')).toBeVisible({ timeout: 10_000 })
    await page.getByText('Drawings on this chart (2)').click() // open
    const ctrlList = page.getByRole('list', { name: 'Drawings on this chart' })
    await ctrlList
      .getByRole('listitem')
      .filter({ hasText: 'Horizontal ray' })
      .getByRole('button', { name: 'Delete' })
      .click()
    await expect(page.getByText('Drawings on this chart (1)')).toBeVisible()
    await ctrlList
      .getByRole('listitem')
      .filter({ hasText: 'Trend line' })
      .getByRole('button', { name: 'Select' })
      .click()
    await expect(page.getByText(/^Selected Trend line\./)).toBeVisible()
    await page.getByText('Drawings on this chart (1)').click() // close again

    // M7.103-M7.104: a real style edit (color + line width) is a real PATCH, tracked through the same
    // undo/redo history as every other edit (the drawing stays SELECTED throughout — no need to
    // re-select after either the save or the undo/redo, since the focus fix below keeps every keyboard
    // shortcut reachable the instant the form closes, with no intervening click).
    const patchesBeforeStyle = patched.length
    await page.getByText('Drawings on this chart (1)').click() // open
    await page.getByRole('button', { name: 'Style' }).click()
    await expect(page.getByRole('button', { name: 'Save style' })).toBeVisible()
    await page.getByRole('checkbox', { name: 'Custom color' }).check()
    await page.locator('input[name="color"]').fill('#ff0000')
    await page.getByRole('spinbutton', { name: 'Line width' }).fill('6')
    await page.getByRole('button', { name: 'Save style' }).click()
    await expect.poll(() => patched.length, { timeout: 10_000 }).toBe(patchesBeforeStyle + 1)
    await expect(page.getByRole('button', { name: 'Undo' })).toBeEnabled()
    // found live: without the focus fix, this Ctrl+Z (no intervening click) silently does nothing —
    // saving the style form removes its own focused "Save style" button from the DOM, and nothing else
    // claims focus, so the shortcut falls on deaf <body> instead of this component
    await page.keyboard.press('Control+z')
    await expect.poll(() => patched.length, { timeout: 10_000 }).toBe(patchesBeforeStyle + 2)
    await page.keyboard.press('Control+Shift+z')
    await expect.poll(() => patched.length, { timeout: 10_000 }).toBe(patchesBeforeStyle + 3)
    await page.getByText('Drawings on this chart (1)').click() // close again

    // M7.76-M7.77: Copy puts a real, JSON drawing for THIS instrument on the system clipboard; Duplicate
    // makes a genuine second server-side object (its own id, its own POST) — removed again right after,
    // so the counts every later assertion in this test relies on stay undisturbed.
    await page.getByRole('button', { name: 'Copy', exact: true }).click()
    const clipped = JSON.parse(await page.evaluate(() => navigator.clipboard.readText())) as {
      instrument_id: string
      drawing: { tool: string }
    }
    expect(clipped.instrument_id).toBe(btc!.instrument_id)
    expect(clipped.drawing.tool).toBe('TREND_LINE')
    await page.getByRole('button', { name: 'Duplicate' }).click()
    await expect.poll(() => saved.length, { timeout: 10_000 }).toBe(2)
    await expect(page.getByText('Drawings on this chart (2)')).toBeVisible({ timeout: 10_000 })
    await page.getByText('Drawings on this chart (2)').click()
    await page
      .getByRole('list', { name: 'Drawings on this chart' })
      .getByRole('button', { name: 'Delete' })
      .first()
      .click()
    await expect(page.getByText('Drawings on this chart (1)')).toBeVisible()

    // M7.50-M7.51, M7.78: hide (which also deselects), lock/unlock (and the notice a blocked Delete
    // leaves behind, which Unlock must clear — found live, see M07.md), and z-order, all against the
    // real server. Captured relative to the current PATCH count rather than a hard-coded number, so
    // this block stays correct regardless of how many PATCHes came before it.
    const row = page
      .getByRole('list', { name: 'Drawings on this chart' })
      .getByRole('listitem')
      .first()
    const patchesBefore = patched.length
    await row.getByRole('button', { name: 'Hide' }).click()
    await expect.poll(() => patched.length, { timeout: 10_000 }).toBe(patchesBefore + 1)
    await expect(page.getByText(/^Selected Trend line\./)).toHaveCount(0) // hiding it deselected it
    await row.getByRole('button', { name: 'Show' }).click()
    await expect.poll(() => patched.length, { timeout: 10_000 }).toBe(patchesBefore + 2)

    await row.getByRole('button', { name: 'Lock' }).click()
    await expect.poll(() => patched.length, { timeout: 10_000 }).toBe(patchesBefore + 3)
    await row.getByRole('button', { name: 'Delete' }).click()
    await expect(
      page.getByText('This drawing is locked. Unlock it to delete or change it.'),
    ).toBeVisible()
    await expect(page.getByText('Drawings on this chart (1)')).toBeVisible() // Delete was refused
    await row.getByRole('button', { name: 'Unlock' }).click()
    await expect.poll(() => patched.length, { timeout: 10_000 }).toBe(patchesBefore + 4)
    await expect(
      page.getByText('This drawing is locked. Unlock it to delete or change it.'),
    ).toHaveCount(0)

    // a single drawing has nowhere to move to: Forward sends nothing
    await row.getByRole('button', { name: 'Fwd' }).click()
    await new Promise((resolve) => setTimeout(resolve, 300))
    expect(patched.length).toBe(patchesBefore + 4)

    // one click makes a horizontal line
    await page.getByRole('button', { name: 'Horizontal line' }).click()
    const level = at(0.5, 0.5)
    await page.mouse.click(level.x, level.y)
    // 3, not 2: the trend line, the now-deleted duplicate, and this horizontal line — `saved` is every
    // POST this test has made, not the live count (the object list above already confirms that)
    await expect.poll(() => saved.length, { timeout: 10_000 }).toBe(3)

    // they are stored, not just drawn: a full reload brings both back
    await page.reload()
    await expect(page.getByRole('status').filter({ hasText: /bars/ })).toBeVisible({
      timeout: 15_000,
    })
    const summary = page.getByText('Drawings on this chart (2)')
    await expect(summary).toBeVisible({ timeout: 10_000 })
    await summary.click()
    await scan(page, 'drawing tools with the object list open')

    // M7.87: a second real page in the SAME signed-in context (another "tab"), left open and NEVER
    // reloaded for the rest of this test — a Delete in the first page must still reach it live, purely
    // through the `drawing.changed` WS event, not a page load.
    const page2 = await context.newPage()
    await page2.goto(`/app/instrument/${btc!.instrument_id}`)
    await expect(page2.getByRole('status').filter({ hasText: /bars/ })).toBeVisible({
      timeout: 15_000,
    })
    await expect(page2.getByText('Drawings on this chart (2)')).toBeVisible({ timeout: 10_000 })

    // the object list is the keyboard route to every drawing; remove both through it
    const list = page.getByRole('list', { name: 'Drawings on this chart' })
    await list.getByRole('button', { name: 'Delete' }).first().click()
    await expect(page.getByText('Drawings on this chart (1)')).toBeVisible()
    await expect(page2.getByText('Drawings on this chart (1)')).toBeVisible({ timeout: 10_000 })
    await page2.close()
    await list.getByRole('button', { name: 'Delete' }).first().click()
    await expect(page.getByText(/^Drawings on this chart \(/)).toHaveCount(0)
    await page.reload()
    await expect(page.getByRole('status').filter({ hasText: /bars/ })).toBeVisible({
      timeout: 15_000,
    })
    await expect(page.getByText(/^Drawings on this chart \(/)).toHaveCount(0) // gone for good
  })
})
