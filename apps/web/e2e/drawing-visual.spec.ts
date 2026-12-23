import { expect, test, type Page } from '@playwright/test'
import { FIXED_NOW, makeBars, mockChartApi, type ChartScenario } from './chart-fixtures'

// M7.128: a deterministic all-tools fixture, captured across theme, DPR and responsive layout.
// Geometry unit tests remain canonical; these opt-in baselines catch composition and paint changes.
// Generate deliberately with:
//   VISUAL=1 bun run test:e2e -- drawing-visual.spec.ts --project=chromium --update-snapshots
// Review every image before keeping it. CI must never update snapshots automatically.
test.skip(!process.env.VISUAL, 'set VISUAL=1 to run drawing screenshot comparisons')

const SHOT = { animations: 'disabled', caret: 'hide', maxDiffPixelRatio: 0.004 } as const
const END_SECONDS = Math.floor(FIXED_NOW / 1000)
const INSTRUMENT_ID = '11111111-1111-4111-8111-111111111111'

const scenario: ChartScenario = {
  instrumentId: INSTRUMENT_ID,
  symbol: 'BTC-USD',
  name: 'Bitcoin / USD',
  instrumentType: 'CRYPTO_SPOT_PAIR',
  venue: null,
  source: { provider_id: 'coinbase_exchange', feed_id: '', quality: 'EXCHANGE_PUBLIC' },
  freshness: { freshness: 'LIVE', age_seconds: 2, reason: 'recent event on a healthy connection' },
  timeframeSeconds: 900,
  bars: makeBars({ count: 300, timeframeSeconds: 900, endSeconds: END_SECONDS, start: 85_000 }),
}

type Anchor = {
  time_ns: string | null
  price: string | null
  logical_bar_key: null
  pane_role: 'PRICE'
}

const point = (bar: number, price: string): Anchor => ({
  time_ns: scenario.bars[bar]!.bar_start_ns,
  price,
  logical_bar_key: null,
  pane_role: 'PRICE',
})

const price = (value: string): Anchor => ({
  time_ns: null,
  price: value,
  logical_bar_key: null,
  pane_role: 'PRICE',
})

const time = (bar: number): Anchor => ({
  time_ns: scenario.bars[bar]!.bar_start_ns,
  price: null,
  logical_bar_key: null,
  pane_role: 'PRICE',
})

const definitions = [
  { type: 'TREND_LINE', anchors: [point(266, '83800'), point(277, '85200')], text: 'Support' },
  { type: 'RAY', anchors: [point(262, '84400'), point(270, '84900')] },
  { type: 'HORIZONTAL_LINE', anchors: [price('85600')], text: 'Resistance' },
  { type: 'VERTICAL_LINE', anchors: [time(274)] },
  { type: 'RECTANGLE', anchors: [point(260, '86200'), point(290, '83400')], text: 'Zone' },
  { type: 'ARROW', anchors: [point(272, '83600'), point(284, '84600')], text: 'Breakout' },
  { type: 'TEXT', anchors: [point(288, '86000')], text: 'Visual fixture' },
  { type: 'PRICE_RANGE', anchors: [point(264, '83500'), point(264, '85000')] },
  { type: 'DATE_RANGE', anchors: [point(263, '84200'), point(292, '84200')] },
  { type: 'FIB_RETRACEMENT', anchors: [point(267, '86100'), point(283, '83300')] },
  {
    type: 'FIB_EXTENSION',
    anchors: [point(270, '84000'), point(279, '85800'), point(294, '84800')],
  },
] as const

const drawings = definitions.map((definition, index) => ({
  drawing_id: `70000000-0000-4000-8000-${String(index + 1).padStart(12, '0')}`,
  instrument_id: INSTRUMENT_ID,
  drawing_type: definition.type,
  scope: 'GLOBAL_SYMBOL',
  layout_id: null,
  chart_slot_id: null,
  pane_role: 'PRICE',
  anchors: definition.anchors,
  geometry_options: {},
  style: {},
  visibility: {},
  price_basis: 'RAW',
  text: 'text' in definition ? definition.text : null,
  locked: false,
  hidden: false,
  z_index: index,
  version: 1,
  created_at: '2026-12-05T00:00:00Z',
  updated_at: '2026-12-05T00:00:00Z',
}))

const panel = (page: Page) =>
  page.getByRole('region', { name: /candlestick chart/ }).locator('xpath=ancestor::section[1]')

async function openFixture(page: Page, theme: 'dark' | 'light'): Promise<void> {
  await page.addInitScript((chosen) => {
    localStorage.setItem('tp.ui.preferences.v1', JSON.stringify({ version: 1, theme: chosen }))
  }, theme)
  await mockChartApi(page, scenario)
  await page.route('**/api/v1/drawings*', (route) =>
    route.fulfill({ status: 200, json: { drawings } }),
  )
  await page.goto(`/app/instrument/${INSTRUMENT_ID}`)
  const chart = page.getByRole('region', { name: /candlestick chart/ })
  await expect(chart.locator('canvas').first()).toBeVisible()
  await page.evaluate(() => document.fonts.ready)

  const folded = page.getByText('Chart options')
  if (await folded.isVisible()) await folded.click()
  await page.getByRole('button', { name: 'Reset view' }).click()
  if (await folded.isVisible()) await folded.click()

  const objectList = page.getByText(`Drawings on this chart (${drawings.length})`, { exact: true })
  await objectList.click()
  await page
    .getByRole('tree', { name: 'Drawings on this chart' })
    .getByRole('button', {
      name: 'Select',
      exact: true,
    })
    .nth(4)
    .click()
  await objectList.click()
  await expect(page.getByRole('toolbar', { name: 'Selected drawing actions' })).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
  await page.mouse.move(0, 0)
  await page.waitForTimeout(500)
}

const frames = [
  { name: 'desktop-1x', viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 1 },
  { name: 'desktop-2x', viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 2 },
  { name: 'narrow-1x', viewport: { width: 540, height: 900 }, deviceScaleFactor: 1 },
  { name: 'narrow-2x', viewport: { width: 540, height: 900 }, deviceScaleFactor: 2 },
] as const

for (const frame of frames) {
  test.describe(`drawing fixture ${frame.name}`, () => {
    test.use({ viewport: frame.viewport, deviceScaleFactor: frame.deviceScaleFactor })

    for (const theme of ['dark', 'light'] as const) {
      test(`${theme} theme`, async ({ page }) => {
        await openFixture(page, theme)
        await expect(panel(page)).toHaveScreenshot(`drawings-${frame.name}-${theme}.png`, SHOT)
      })
    }
  })
}
