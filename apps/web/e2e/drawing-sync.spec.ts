import { expect, test, type Page, type WebSocketRoute } from '@playwright/test'
import { FIXED_NOW, makeBars, mockChartApi, type ChartScenario } from './chart-fixtures'

const ID = '11111111-1111-4111-8111-111111111111'
const END_SECONDS = Math.floor(FIXED_NOW / 1000)
const scenario: ChartScenario = {
  instrumentId: ID,
  symbol: 'BTC-USD',
  name: 'Bitcoin / USD',
  instrumentType: 'CRYPTO_SPOT_PAIR',
  venue: null,
  source: { provider_id: 'coinbase_exchange', feed_id: '', quality: 'EXCHANGE_PUBLIC' },
  freshness: { freshness: 'LIVE', age_seconds: 1, reason: 'two-tab sync fixture' },
  timeframeSeconds: 900,
  bars: makeBars({ count: 300, timeframeSeconds: 900, endSeconds: END_SECONDS, start: 85_000 }),
}

const first = scenario.bars[220]!
const second = scenario.bars[250]!
let stored: Record<string, unknown> = {
  drawing_id: '22222222-2222-4222-8222-222222222222',
  instrument_id: ID,
  drawing_type: 'TREND_LINE',
  scope: 'GLOBAL_SYMBOL',
  layout_id: null,
  chart_slot_id: null,
  pane_role: 'PRICE',
  anchors: [
    { time_ns: first.bar_start_ns, price: first.close, logical_bar_key: null, pane_role: 'PRICE' },
    {
      time_ns: second.bar_start_ns,
      price: second.close,
      logical_bar_key: null,
      pane_role: 'PRICE',
    },
  ],
  geometry_options: {},
  style: {},
  visibility: {},
  price_basis: 'RAW',
  text: null,
  locked: false,
  hidden: false,
  z_index: 0,
  version: 1,
  created_at: '2026-12-05T00:00:00Z',
  updated_at: '2026-12-05T00:00:00Z',
}

function envelope(type: string, eventId: string, payload: Record<string, unknown> = {}): string {
  return JSON.stringify({
    version: 1,
    type,
    event_id: eventId,
    occurred_at: '2026-12-05T00:00:00Z',
    payload,
  })
}

test('a drawing update crosses two real tabs and reconnect resync refetches the list', async ({
  page,
}) => {
  stored = { ...stored, hidden: false, version: 1 }
  const other = await page.context().newPage()
  const sockets = new Map<Page, WebSocketRoute[]>([
    [page, []],
    [other, []],
  ])
  const listGets = new Map<Page, number>([
    [page, 0],
    [other, 0],
  ])
  const oneGets = new Map<Page, number>([
    [page, 0],
    [other, 0],
  ])

  const prepare = async (tab: Page): Promise<void> => {
    await mockChartApi(tab, scenario, {
      onSystemSocket: (socket) => sockets.get(tab)!.push(socket),
    })
    await tab.route('**/api/v1/drawings**', async (route) => {
      const request = route.request()
      const url = new URL(request.url())
      if (request.method() === 'GET' && url.pathname === '/api/v1/drawings') {
        listGets.set(tab, listGets.get(tab)! + 1)
        await route.fulfill({ status: 200, json: { drawings: [stored] } })
        return
      }
      if (request.method() === 'GET') {
        oneGets.set(tab, oneGets.get(tab)! + 1)
        await route.fulfill({ status: 200, json: stored })
        return
      }
      if (request.method() === 'PATCH') {
        const body = request.postDataJSON() as Record<string, unknown>
        stored = {
          ...stored,
          ...body,
          version: Number(stored.version) + 1,
          updated_at: '2026-12-05T00:00:01Z',
        }
        await route.fulfill({ status: 200, json: stored })
        const message = envelope('drawing.changed', 'tab-update', {
          drawing_id: stored.drawing_id,
          instrument_id: ID,
          version: stored.version,
          operation: 'UPDATE',
        })
        for (const routes of sockets.values()) routes.at(-1)?.send(message)
        return
      }
      await route.fulfill({ status: 405, json: { detail: 'unexpected drawing sync request' } })
    })
  }

  await Promise.all([prepare(page), prepare(other)])
  await Promise.all([page.goto(`/app/instrument/${ID}`), other.goto(`/app/instrument/${ID}`)])
  // The dev build runs React StrictMode, so its intentional mount/cleanup/remount can leave one
  // already-closed route in this observation array. The last route is the tab's live shared socket.
  await expect.poll(() => sockets.get(page)!.length).toBeGreaterThan(0)
  await expect.poll(() => sockets.get(other)!.length).toBeGreaterThan(0)

  for (const tab of [page, other]) {
    await expect(tab.getByText('Drawings on this chart (1)')).toBeVisible()
    await tab.getByText('Drawings on this chart (1)').click()
    await expect(tab.getByRole('tree', { name: 'Drawings on this chart' })).toBeVisible()
  }

  await page
    .getByRole('tree', { name: 'Drawings on this chart' })
    .getByRole('button', { name: 'Hide' })
    .click()
  await expect(
    other
      .getByRole('tree', { name: 'Drawings on this chart' })
      .getByRole('button', { name: 'Show' }),
  ).toBeVisible()
  expect(oneGets.get(other)).toBeGreaterThan(0)

  const beforeReconnectLists = listGets.get(other)!
  const beforeReconnectSockets = sockets.get(other)!.length
  sockets.get(other)!.at(-1)!.close()
  await expect
    .poll(() => sockets.get(other)!.length, { timeout: 5_000 })
    .toBeGreaterThan(beforeReconnectSockets)
  sockets.get(other)!.at(-1)!.send(envelope('system.resync', 'after-reconnect'))
  await expect.poll(() => listGets.get(other)!).toBeGreaterThan(beforeReconnectLists)
})
