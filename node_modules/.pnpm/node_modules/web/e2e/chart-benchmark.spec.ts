import { cpus, platform, release, totalmem } from 'node:os'
import { execSync } from 'node:child_process'
import { mkdirSync, writeFileSync } from 'node:fs'
import { expect, test, type Page, type WebSocketRoute } from '@playwright/test'
import { FIXED_NOW, makeBars, mockChartApi, type ChartScenario } from './chart-fixtures'

// M5.240 (05-B12): the chart's performance protocol, in the PRODUCTION build, against the real
// library, with synthetic data (no backend, no provider). Opt-in: `BENCH=1`.
//
//   pnpm build && pnpm exec vite preview --host 127.0.0.1 --port 4173 --strictPort
//   BENCH=1 BENCH_BASE_URL=http://127.0.0.1:4173 pnpm exec playwright test e2e/chart-benchmark.spec.ts \
//     --project=chromium --workers=1
//
// The numbers go to `test-results/chart-benchmark.json` with the machine they came from. The
// thresholds are M5.185's project-local targets (hardware dependent: a miss is investigated per
// M5.242, never "fixed" by moving the number).
test.skip(
  !process.env.BENCH,
  'set BENCH=1 and BENCH_BASE_URL to the production preview to benchmark',
)
test.use({
  baseURL: process.env.BENCH_BASE_URL ?? 'http://127.0.0.1:4173',
  viewport: { width: 1440, height: 900 },
})
test.describe.configure({ mode: 'serial' })

const END = Math.floor(FIXED_NOW / 1000)
const ID = '11111111-1111-4111-8111-111111111111'

function scenario(count: number, older = 0): ChartScenario {
  const bars = makeBars({ count, timeframeSeconds: 60, endSeconds: END, start: 85_000 })
  return {
    instrumentId: ID,
    symbol: 'BTC-USD',
    name: 'Bitcoin / USD',
    instrumentType: 'CRYPTO_SPOT_PAIR',
    venue: null,
    source: { provider_id: 'coinbase_exchange', feed_id: '', quality: 'EXCHANGE_PUBLIC' },
    freshness: {
      freshness: 'LIVE',
      age_seconds: 1,
      reason: 'recent event on a healthy connection',
    },
    timeframeSeconds: 60,
    bars,
    ...(older > 0
      ? {
          olderBars: makeBars({
            count: older,
            timeframeSeconds: 60,
            endSeconds: END - count * 60,
            start: 84_000,
          }),
        }
      : {}),
  }
}

interface Stats {
  count: number
  p50: number
  p95: number
  max: number
}

function stats(values: number[]): Stats {
  const sorted = [...values].sort((a, b) => a - b)
  const at = (q: number): number =>
    sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))] ?? NaN
  return {
    count: sorted.length,
    p50: at(0.5),
    p95: at(0.95),
    max: sorted[sorted.length - 1] ?? NaN,
  }
}

const measures = (page: Page, name: string): Promise<number[]> =>
  page.evaluate(
    (n) => performance.getEntriesByName(`tp-chart:${n}`).map((entry) => entry.duration),
    name,
  )

async function heapBytes(page: Page): Promise<number> {
  const cdp = await page.context().newCDPSession(page)
  await cdp.send('HeapProfiler.collectGarbage')
  const usage = (await cdp.send('Runtime.getHeapUsage')) as { usedSize: number }
  await cdp.detach()
  return usage.usedSize
}

async function prepare(page: Page, data: ChartScenario, onSocket?: (s: WebSocketRoute) => void) {
  await page.addInitScript(() => {
    ;(globalThis as Record<string, unknown>).__TP_CHART_PERF__ = true
    // when the chart reports its bars, in this page's own clock (mount-to-ready)
    const w = globalThis as unknown as { __ready: number | null; __slow: number[] }
    w.__ready = null
    w.__slow = []
    new MutationObserver(() => {
      if (w.__ready === null && /\d bars · source/.test(document.body?.innerText ?? '')) {
        requestAnimationFrame(() =>
          requestAnimationFrame(() => {
            w.__ready ??= performance.now()
          }),
        )
      }
    }).observe(document, { childList: true, subtree: true, characterData: true })
    try {
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) w.__slow.push(entry.duration)
      }).observe({ type: 'longtask', buffered: true })
    } catch {
      // long-task entries are a Chromium feature
    }
  })
  await mockChartApi(page, data, {
    fixedClock: false,
    ...(onSocket === undefined ? {} : { onMarketSocket: onSocket }),
  })
}

async function login(page: Page): Promise<void> {
  await page.goto(`/app/instrument/${ID}?tf=1m`)
  await expect(page.getByRole('region', { name: /candlestick chart/ })).toBeVisible()
}

const results: Record<string, unknown> = {}

test.afterAll(() => {
  mkdirSync('test-results', { recursive: true })
  writeFileSync('test-results/chart-benchmark.json', JSON.stringify(results, null, 2))
  console.log(JSON.stringify(results, null, 2))
})

test('metadata of the machine and the build', async ({ page, browser }) => {
  await page.goto('/login')
  const screen = await page.evaluate(() => ({
    devicePixelRatio: window.devicePixelRatio,
    screen: `${screen.width}x${screen.height}`,
    isProduction: !document.querySelector('script[src*="@vite/client"]'),
  }))
  let commit = 'unknown'
  try {
    commit = execSync('git rev-parse --short HEAD', { cwd: '..' }).toString().trim()
    const dirty = execSync('git status --porcelain', { cwd: '..' }).toString().trim() !== ''
    if (dirty) commit += '+uncommitted changes'
  } catch {
    // not a git checkout: the metadata says so
  }
  const lwc = (await import('../package.json', { with: { type: 'json' } })).default.dependencies[
    'lightweight-charts'
  ]
  results.metadata = {
    cpu: `${cpus()[0]?.model ?? 'unknown'} x${cpus().length}`,
    ramGiB: Math.round(totalmem() / 2 ** 30),
    os: `${platform()} ${release()}`,
    browser: `${browser.browserType().name()} ${browser.version()}`,
    ...screen,
    buildCommit: commit,
    lightweightCharts: lwc,
    baseURL: process.env.BENCH_BASE_URL ?? 'http://127.0.0.1:4173',
    recordedAt: new Date().toISOString(),
  }
  expect(screen.isProduction, 'the benchmark must run against the production build').toBe(true)
})

for (const [count, label, readyTarget, setDataTarget] of [
  [2_000, '2k', 150, 150],
  [10_000, '10k', 500, 500],
  [20_000, '20k', Infinity, Infinity], // no target is set for 20k: it is measured and recorded
] as const) {
  test(`initial load of ${label} candles`, async ({ page }) => {
    await prepare(page, scenario(count))
    const before = await (async () => {
      await page.goto('/login')
      return heapBytes(page)
    })()
    await login(page)
    await expect(page.getByRole('status').filter({ hasText: /\d bars · source/ })).toBeVisible({
      timeout: 30_000,
    })
    await page.waitForFunction(
      () => (globalThis as unknown as { __ready: number | null }).__ready !== null,
    )
    const ready = await page.evaluate(() => (globalThis as unknown as { __ready: number }).__ready)
    const convert = (await measures(page, 'convert')).concat(await measures(page, 'convert-volume'))
    const setData = await measures(page, 'setData')
    const after = await heapBytes(page)
    results[`initial-${label}`] = {
      candles: count,
      mountToChartReadyMs: Math.round(ready),
      convertMs: Math.round(convert.reduce((a, b) => a + b, 0) * 10) / 10,
      setDataMs: Math.round(Math.max(...setData) * 10) / 10,
      heapBeforeMiB: Math.round(before / 2 ** 20),
      heapAfterMiB: Math.round(after / 2 ** 20),
    }
    expect(Math.max(...setData) + convert.reduce((a, b) => a + b, 0)).toBeLessThan(setDataTarget)
    expect(ready).toBeLessThan(readyTarget === Infinity ? Infinity : readyTarget + 3_000)
  })
}

test('prepending 1,000 older bars', async ({ page }) => {
  await prepare(page, scenario(2_000, 1_000))
  await login(page)
  await expect(page.getByRole('status').filter({ hasText: /\d bars · source/ })).toBeVisible()
  const chart = page.getByRole('region', { name: /candlestick chart/ })
  // the keyboard takes the view to the first bar held, as a long drag to the left would
  await chart.focus()
  await page.keyboard.press('Home')
  await expect.poll(async () => (await measures(page, 'prepend-merge')).length).toBeGreaterThan(0)
  const merge = await measures(page, 'prepend-merge')
  const set = await measures(page, 'prepend-setData')
  results['prepend-1000'] = {
    prependedBars: 1_000,
    mergeMs: Math.round(merge[0]! * 10) / 10,
    setDataAfterPrependMs: Math.round(set[0]! * 10) / 10,
  }
  expect(merge[0]! + set[0]!).toBeLessThan(250)
})

for (const [perSecond, label] of [
  [1, '1 update per second'],
  [10, '10 updates per second'],
] as const) {
  test(`live updates, ${label}`, async ({ page }) => {
    const seconds = 8
    let sent = 0
    const data = scenario(10_000)
    const last = data.bars[data.bars.length - 1]!
    await prepare(page, data, (socket) => {
      socket.onMessage((message) => {
        const frame = JSON.parse(String(message)) as { type?: string; request_id?: string }
        if (frame.type !== 'subscribe') return
        socket.send(
          JSON.stringify({
            type: 'subscription_ack',
            request_id: frame.request_id,
            accepted: [
              {
                instrument_id: ID,
                channels: ['bar_1m'],
                provider_id: 'coinbase_exchange',
                feed_id: '',
                quality: 'EXCHANGE_PUBLIC',
              },
            ],
            rejected: [],
          }),
        )
        let revision = 1
        const startNs = BigInt(last.bar_start_ns)
        const timer = setInterval(() => {
          sent += 1
          const newBar = sent % (perSecond * 4) === 0 // a new minute every few seconds, revisions between
          if (newBar) revision = 1
          else revision += 1
          const index = Math.floor(sent / (perSecond * 4)) + 1
          const barStart = startNs + BigInt(index) * 60_000_000_000n
          const price = (85_000 + (sent % 50)).toFixed(2)
          socket.send(
            JSON.stringify({
              type: 'bar',
              instrument_id: ID,
              provider_id: 'coinbase_exchange',
              feed_id: '',
              quality: 'EXCHANGE_PUBLIC',
              event_time_ns: barStart.toString(),
              payload: {
                timeframe_seconds: 60,
                bar_start_ns: barStart.toString(),
                open: price,
                high: (Number(price) + 5).toFixed(2),
                low: (Number(price) - 5).toFixed(2),
                close: (Number(price) + 1).toFixed(2),
                volume: '12',
                revision,
                settlement_state: 'PROVISIONAL',
                session_kind: 'CONTINUOUS_24_7',
              },
            }),
          )
        }, 1000 / perSecond)
        socket.onClose(() => clearInterval(timer))
        setTimeout(() => clearInterval(timer), seconds * 1000)
      })
    })
    await login(page)
    await expect(page.getByRole('status').filter({ hasText: /\d bars · source/ })).toBeVisible()
    await page.waitForTimeout(seconds * 1000 + 500)
    const updates = await measures(page, 'update')
    const slow = await page.evaluate(() => (globalThis as unknown as { __slow: number[] }).__slow)
    results[`live-${perSecond}-per-second`] = {
      barsHeld: 10_000,
      sent,
      applied: updates.length,
      updateMs: stats(updates),
      longTasksOver50ms: slow.filter((d) => d > 50).length,
    }
    expect(updates.length).toBeGreaterThan(0)
    expect(stats(updates).p95).toBeLessThan(16)
  })
}

test('the crosshair, application work per move', async ({ page }) => {
  await prepare(page, scenario(10_000))
  await login(page)
  await expect(page.getByRole('status').filter({ hasText: /\d bars · source/ })).toBeVisible()
  const box = (await page.getByRole('region', { name: /candlestick chart/ }).boundingBox())!
  for (let move = 0; move < 400; move += 1) {
    await page.mouse.move(
      box.x + 40 + ((move * 7) % (box.width - 140)),
      box.y + 40 + ((move * 3) % (box.height - 100)),
    )
  }
  const work = await measures(page, 'crosshair')
  results['crosshair-10k'] = { moves: 400, callbackMs: stats(work) }
  expect(work.length).toBeGreaterThan(100)
  expect(stats(work).p95).toBeLessThan(8)
})

test('opening and closing the watchlist sidebar ten times leaves no long freeze', async ({
  page,
}) => {
  await prepare(page, scenario(10_000))
  await login(page)
  await expect(page.getByRole('status').filter({ hasText: /\d bars · source/ })).toBeVisible()
  const open = page.getByRole('button', { name: 'Show watchlists' })
  for (let round = 0; round < 10; round += 1) {
    await open.click()
    await page.waitForTimeout(250)
    await page
      .getByRole('button', { name: /Hide watchlists|Close/ })
      .first()
      .click()
    await page.waitForTimeout(250)
  }
  const slow = await page.evaluate(() => (globalThis as unknown as { __slow: number[] }).__slow)
  results['sidebar-resize-10x'] = {
    longTasksOver50ms: slow.filter((d) => d > 50).length,
    longestTaskMs: Math.round(Math.max(0, ...slow)),
  }
  expect(Math.max(0, ...slow)).toBeLessThan(250)
})

test('fifty mounts and unmounts of the chart leave no growth behind', async ({ page }) => {
  await prepare(page, scenario(2_000))
  await login(page)
  await expect(page.getByRole('status').filter({ hasText: /\d bars · source/ })).toBeVisible()
  const link = page.getByRole('link', { name: 'Trading Research home' })
  const baseline = await heapBytes(page)
  for (let cycle = 0; cycle < 50; cycle += 1) {
    await link.click()
    await expect(page).toHaveURL(/\/app$/)
    await page.goBack()
    await expect(page.getByRole('region', { name: /candlestick chart/ })).toBeVisible()
  }
  await page.waitForTimeout(500)
  const after = await heapBytes(page)
  results['mount-unmount-50'] = {
    heapBeforeMiB: Math.round(baseline / 2 ** 20),
    heapAfterMiB: Math.round(after / 2 ** 20),
    growthMiB: Math.round((after - baseline) / 2 ** 20),
  }
  // fifty charts' worth of canvases would be hundreds of MiB; a few MiB is the app's own caches
  expect(after - baseline).toBeLessThan(40 * 2 ** 20)
})
