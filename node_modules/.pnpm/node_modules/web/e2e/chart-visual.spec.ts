import { expect, test, type Page } from '@playwright/test'
import { FIXED_NOW, makeBars, mockChartApi, type ChartScenario } from './chart-fixtures'

// M5.239 items 167-176 (05-B11): chart visual baselines. Deterministic by construction: every API
// answer is mocked (no backend, no provider), the bars come from a seeded generator, the clock is
// fixed, sockets stay silent and animations are off. Opt-in (`VISUAL=1`) and stored per platform like
// the other baselines; generate with `VISUAL=1 pnpm exec playwright test e2e/chart-visual.spec.ts
// --update-snapshots` and look at the images before keeping them. Never update them automatically in CI.
test.skip(!process.env.VISUAL, 'set VISUAL=1 to run screenshot comparisons')

const SHOT = { animations: 'disabled', caret: 'hide', maxDiffPixelRatio: 0.004 } as const
const END_SECONDS = Math.floor(FIXED_NOW / 1000)

const BTC: ChartScenario = {
  instrumentId: '11111111-1111-4111-8111-111111111111',
  symbol: 'BTC-USD',
  name: 'Bitcoin / USD',
  instrumentType: 'CRYPTO_SPOT_PAIR',
  venue: null,
  source: { provider_id: 'coinbase_exchange', feed_id: '', quality: 'EXCHANGE_PUBLIC' },
  freshness: { freshness: 'LIVE', age_seconds: 2, reason: 'recent event on a healthy connection' },
  timeframeSeconds: 900,
  bars: makeBars({ count: 300, timeframeSeconds: 900, endSeconds: END_SECONDS, start: 85_000 }),
}

async function open(page: Page, scenario: ChartScenario, query = ''): Promise<void> {
  await mockChartApi(page, scenario)
  await page.goto(`/app/instrument/${scenario.instrumentId}${query}`)
  await expect(page.getByRole('region', { name: /chart|line chart/ })).toBeVisible()
  await expect(page.getByRole('region', { name: /chart/ }).locator('canvas').first()).toBeVisible()
  await page.waitForLoadState('networkidle')
  await page.evaluate(() => document.fonts.ready)
  // The first frame of a chart (the latest ~120 bars) is placed from the width the library measured, which
  // can differ by a pixel between runs, and a candle that moves by a fraction of a pixel changes the
  // antialiasing of every candle. The baselines are for how the chart LOOKS, so the view is reset to the
  // library's fixed bar spacing first; the framing itself is tested in the controller tests.
  // on a phone the options are folded: open them to reach the button, then fold them again
  const folded = page.getByText('Chart options')
  if (await folded.isVisible()) await folded.click()
  await page.getByRole('button', { name: 'Reset view' }).click()
  if (await folded.isVisible()) await folded.click()
  await page.waitForTimeout(500)
}

// the chart and what sits around it (toolbar, badges, legend), not the whole page chrome
const panel = (page: Page) =>
  page.getByRole('region', { name: /chart/ }).locator('xpath=ancestor::section[1]')

test.use({ viewport: { width: 1440, height: 900 }, colorScheme: 'dark' })

test.describe('chart baselines', () => {
  test('dark theme, live source', async ({ page }) => {
    await open(page, BTC)
    await expect(panel(page)).toHaveScreenshot('chart-dark.png', SHOT)
  })

  test('light theme', async ({ page }) => {
    await page.addInitScript(() =>
      localStorage.setItem('tp.ui.preferences.v1', JSON.stringify({ version: 1, theme: 'light' })),
    )
    await open(page, BTC)
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
    await expect(panel(page)).toHaveScreenshot('chart-light.png', SHOT)
  })

  test('the crosshair on one bar, with its values in the legend', async ({ page }) => {
    await open(page, BTC)
    const box = (await page.getByRole('region', { name: /chart/ }).boundingBox())!
    await page.mouse.move(box.x + box.width * 0.55, box.y + box.height * 0.4, { steps: 4 })
    await expect(page.getByRole('group', { name: 'Price values' })).toContainText(/^Bar /)
    await expect(panel(page)).toHaveScreenshot('chart-crosshair.png', SHOT)
  })

  test('a gap in the data is said, and the bars either side are left as they are', async ({
    page,
  }) => {
    const start = BigInt(END_SECONDS - 300 * 900 + 120 * 900) * 1_000_000_000n
    const gappy: ChartScenario = {
      ...BTC,
      bars: makeBars({
        count: 300,
        timeframeSeconds: 900,
        endSeconds: END_SECONDS,
        start: 85_000,
        skip: (index) => index >= 120 && index < 130,
      }),
      gaps: [
        {
          start_ns: start.toString(),
          end_ns: (start + 10n * 900n * 1_000_000_000n).toString(),
          reason: 'WS_DISCONNECT',
          status: 'OPEN',
        },
      ],
    }
    await open(page, gappy)
    await expect(page.getByText('Data gap: 1 missing interval')).toBeVisible()
    await expect(panel(page)).toHaveScreenshot('chart-gap.png', SHOT)
  })

  test('the source is offline: the history stays and the badge says OFFLINE', async ({ page }) => {
    await open(page, {
      ...BTC,
      freshness: { freshness: 'OFFLINE', age_seconds: 3600, reason: 'connection DISCONNECTED' },
    })
    await expect(page.getByText(/^OFFLINE/)).toBeVisible()
    await expect(panel(page)).toHaveScreenshot('chart-offline.png', SHOT)
  })

  test('delayed, unofficial Borsa Istanbul data is never dressed as live', async ({ page }) => {
    await open(page, {
      ...BTC,
      instrumentId: '22222222-2222-4222-8222-222222222222',
      symbol: 'THYAO',
      name: 'Turkish Airlines',
      instrumentType: 'EQUITY_COMMON',
      venue: { mic: 'XIST', name: 'Borsa Istanbul', country_code: 'TR' },
      source: { provider_id: 'yahoo_yfinance', feed_id: '', quality: 'UNOFFICIAL_PERSONAL' },
      freshness: { freshness: 'DELAYED', age_seconds: 900, reason: 'source is delayed by nature' },
      intradayHistoryDays: 60,
      bars: makeBars({
        count: 300,
        timeframeSeconds: 900,
        endSeconds: END_SECONDS,
        start: 300,
        sessionKind: 'REGULAR',
      }),
    })
    await expect(
      page.getByRole('listitem').filter({ hasText: /delayed\/unofficial/ }),
    ).toBeVisible()
    await expect(page.getByText(/^DELAYED/)).toBeVisible()
    await expect(panel(page)).toHaveScreenshot('chart-delayed-bist.png', SHOT)
  })

  test('a reference series is a line with no volume, no session and no live badge', async ({
    page,
  }) => {
    const observations = Array.from({ length: 120 }, (_, i) => {
      const day = new Date(Date.UTC(2025, 10, 1 + i))
      return {
        date: day.toISOString().slice(0, 10),
        value: (1.1 + Math.sin(i / 9) * 0.04 + i * 0.0003).toFixed(4),
      }
    })
    await open(page, {
      ...BTC,
      instrumentId: '33333333-3333-4333-8333-333333333333',
      symbol: 'EUR/USD',
      name: 'Euro / USD (ECB reference rate)',
      instrumentType: 'FX_REFERENCE_PAIR',
      freshness: {
        freshness: 'REFERENCE_DAILY',
        age_seconds: 3600,
        reason: 'official daily reference',
      },
      bars: [],
      referenceSeries: { key: 'EUR_USD', observations },
    })
    await expect(
      page.getByRole('region', { name: 'EUR/USD reference rate line chart' }),
    ).toBeVisible()
    await expect(page.getByRole('button', { name: 'Volume' })).toHaveCount(0)
    await expect(panel(page)).toHaveScreenshot('chart-reference-line.png', SHOT)
  })

  test('with the watchlist sidebar open the chart gives it room and keeps its attribution', async ({
    page,
  }) => {
    await open(page, BTC)
    await page.getByRole('button', { name: 'Show watchlists' }).click()
    await expect(page.getByRole('complementary', { name: 'Watchlists' })).toBeVisible()
    await page.waitForTimeout(400)
    await expect(page.getByRole('main')).toHaveScreenshot('chart-sidebar-open.png', SHOT)
  })

  test('the library attribution is on the chart in every baseline', async ({ page }) => {
    await open(page, BTC)
    const link = page.getByRole('region', { name: /chart/ }).getByRole('link')
    await expect(link).toHaveAttribute('href', /tradingview\.com/)
    await expect(link).toBeVisible()
  })
})

test.describe('chart baselines on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 } })

  test('the chart and its folded options fit a phone', async ({ page }) => {
    await open(page, BTC)
    await expect(page.getByText('Chart options')).toBeVisible()
    await expect(panel(page)).toHaveScreenshot('chart-phone.png', SHOT)
  })
})
