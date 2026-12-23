import { execSync } from 'node:child_process'
import { mkdirSync, writeFileSync } from 'node:fs'
import { cpus, platform, release, totalmem } from 'node:os'
import { expect, test, type Page, type WebSocketRoute } from '@playwright/test'
import { FIXED_NOW, makeBars, mockChartApi, type ChartScenario } from './chart-fixtures'

// M7.108/M7.129: production-only, opt-in drawing benchmarks. Run serially on documented hardware:
//   bun run build
//   bun run preview -- --host 127.0.0.1 --port 4173 --strictPort
//   DRAWING_BENCH=1 BENCH_BASE_URL=http://127.0.0.1:4173 \
//     bun run test:e2e -- drawing-benchmark.spec.ts --project=chromium --workers=1
// Results are written to test-results/drawing-benchmark.json. A miss is investigated, never hidden
// by moving a source-defined target.
test.skip(
  !process.env.DRAWING_BENCH,
  'set DRAWING_BENCH=1 and BENCH_BASE_URL to the production preview',
)
test.use({
  baseURL: process.env.BENCH_BASE_URL ?? 'http://127.0.0.1:4173',
  viewport: { width: 1440, height: 900 },
})
test.describe.configure({ mode: 'serial' })

const ID = '11111111-1111-4111-8111-111111111111'
const END_SECONDS = Math.floor(FIXED_NOW / 1000)
const bars = makeBars({ count: 300, timeframeSeconds: 900, endSeconds: END_SECONDS, start: 85_000 })
const scenario: ChartScenario = {
  instrumentId: ID,
  symbol: 'BTC-USD',
  name: 'Bitcoin / USD',
  instrumentType: 'CRYPTO_SPOT_PAIR',
  venue: null,
  source: { provider_id: 'coinbase_exchange', feed_id: '', quality: 'EXCHANGE_PUBLIC' },
  freshness: { freshness: 'LIVE', age_seconds: 1, reason: 'benchmark fixture' },
  timeframeSeconds: 900,
  bars,
}

const TOOLS = [
  'TREND_LINE',
  'RAY',
  'HORIZONTAL_LINE',
  'VERTICAL_LINE',
  'RECTANGLE',
  'ARROW',
  'TEXT',
  'PRICE_RANGE',
  'DATE_RANGE',
  'FIB_RETRACEMENT',
  'FIB_EXTENSION',
] as const

type DrawingType = (typeof TOOLS)[number]
type Dto = Record<string, unknown>

const timeAt = (index: number): string => bars[210 + (index % 80)]!.bar_start_ns
const point = (index: number, price: string) => ({
  time_ns: timeAt(index),
  price,
  logical_bar_key: null,
  pane_role: 'PRICE',
})
const priceOnly = (price: string) => ({
  time_ns: null,
  price,
  logical_bar_key: null,
  pane_role: 'PRICE',
})
const timeOnly = (index: number) => ({
  time_ns: timeAt(index),
  price: null,
  logical_bar_key: null,
  pane_role: 'PRICE',
})

function anchors(type: DrawingType, index: number): Record<string, unknown>[] {
  const base = 83_500 + (index % 24) * 100
  const p0 = base.toFixed(2)
  const p1 = (base + 700).toFixed(2)
  if (type === 'HORIZONTAL_LINE') return [priceOnly(p0)]
  if (type === 'VERTICAL_LINE') return [timeOnly(index)]
  if (type === 'TEXT') return [point(index, p0)]
  if (type === 'FIB_EXTENSION') {
    return [point(index, p0), point(index + 5, p1), point(index + 10, (base + 300).toFixed(2))]
  }
  return [point(index, p0), point(index + 6, p1)]
}

const levels24 = Array.from({ length: 24 }, (_, index) => ({
  ratio: (index / 10).toFixed(1),
  visible: true,
  color_token: 'fib-default',
  line_width: 1,
  line_style: 'solid',
  label: null,
}))

function drawing(index: number, type: DrawingType): Dto {
  return {
    drawing_id: `71000000-0000-4000-8000-${String(index + 1).padStart(12, '0')}`,
    instrument_id: ID,
    drawing_type: type,
    scope: 'GLOBAL_SYMBOL',
    layout_id: null,
    chart_slot_id: null,
    pane_role: 'PRICE',
    anchors: anchors(type, index),
    geometry_options:
      type === 'FIB_RETRACEMENT' || type === 'FIB_EXTENSION' ? { levels: levels24 } : {},
    style: {},
    visibility: {},
    price_basis: 'RAW',
    text: type === 'TEXT' ? `Label ${index}` : null,
    locked: false,
    hidden: false,
    z_index: index,
    version: 1,
    created_at: '2026-12-05T00:00:00Z',
    updated_at: '2026-12-05T00:00:00Z',
  }
}

function fixtures(count: number, mode: 'lines' | 'mixed' | 'fib' = 'mixed'): Dto[] {
  return Array.from({ length: count }, (_, index) =>
    drawing(
      index,
      mode === 'lines'
        ? 'HORIZONTAL_LINE'
        : mode === 'fib'
          ? index % 2 === 0
            ? 'FIB_RETRACEMENT'
            : 'FIB_EXTENSION'
          : TOOLS[index % TOOLS.length]!,
    ),
  )
}

interface BenchState {
  setDrawings(drawings: Dto[]): void
  oneGets(): number
  patches(): number
}

async function prepare(
  page: Page,
  initial: Dto[],
  onSystemSocket?: (socket: WebSocketRoute) => void,
): Promise<BenchState> {
  await page.addInitScript((expected) => {
    ;(globalThis as Record<string, unknown>).__TP_CHART_PERF__ = true
    const state = {
      expected,
      responseAt: null as number | null,
      readyAt: null as number | null,
      frames: [] as number[],
      framesDone: false,
      slow: [] as number[],
    }
    ;(globalThis as unknown as { __drawingBench: typeof state }).__drawingBench = state
    const original = window.fetch.bind(window)
    window.fetch = async (...args) => {
      const response = await original(...args)
      const input = args[0]
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      const path = new URL(url, location.href).pathname
      // Only the first collection response belongs to the initial-load measurement. A later
      // background refetch must not move the start past `readyAt` and manufacture a negative time.
      if (path === '/api/v1/drawings' && state.responseAt === null) {
        state.responseAt = performance.now()
      }
      return response
    }
    const observe = (): void => {
      if (document.documentElement === null) {
        setTimeout(observe, 0)
        return
      }
      new MutationObserver(() => {
        if (
          state.readyAt === null &&
          document.body?.innerText.includes(`Drawings on this chart (${expected})`)
        ) {
          requestAnimationFrame(() =>
            requestAnimationFrame(() => (state.readyAt = performance.now())),
          )
        }
      }).observe(document.documentElement, { childList: true, subtree: true, characterData: true })
    }
    observe()
    try {
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) state.slow.push(entry.duration)
      }).observe({ type: 'longtask', buffered: true })
    } catch {
      // Chromium provides long-task entries; a browser without them still runs the timed workloads.
    }
  }, initial.length)

  await mockChartApi(page, scenario, { fixedClock: false, onSystemSocket })
  let current = initial
  let oneGets = 0
  let patches = 0
  await page.route('**/api/v1/drawings**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const method = request.method()
    if (method === 'GET' && url.pathname === '/api/v1/drawings') {
      await route.fulfill({ status: 200, json: { drawings: current } })
      return
    }
    if (method === 'GET') {
      oneGets += 1
      const id = url.pathname.split('/').at(-1)
      const found = current.find((item) => item.drawing_id === id)
      await route.fulfill(
        found === undefined
          ? { status: 404, json: { detail: 'not found' } }
          : { status: 200, json: found },
      )
      return
    }
    if (method === 'POST') {
      const body = request.postDataJSON() as Record<string, unknown>
      const created = {
        ...body,
        drawing_id: '71000000-0000-4000-8000-999999999999',
        pane_role: 'PRICE',
        z_index: current.length,
        version: 1,
        created_at: '2026-12-05T00:00:00Z',
        updated_at: '2026-12-05T00:00:00Z',
      }
      current = [...current, created]
      await route.fulfill({ status: 201, json: created })
      return
    }
    if (method === 'PATCH') {
      patches += 1
      const id = url.pathname.split('/').at(-1)
      const body = request.postDataJSON() as Record<string, unknown>
      current = current.map((item) =>
        item.drawing_id === id
          ? {
              ...item,
              ...body,
              version: Number(item.version) + 1,
              updated_at: new Date().toISOString(),
            }
          : item,
      )
      await route.fulfill({ status: 200, json: current.find((item) => item.drawing_id === id) })
      return
    }
    await route.fulfill({ status: 405, json: { detail: 'unexpected drawing benchmark request' } })
  })
  return {
    setDrawings: (next) => {
      current = next
    },
    oneGets: () => oneGets,
    patches: () => patches,
  }
}

async function open(page: Page, count: number): Promise<void> {
  await page.goto(`/app/instrument/${ID}`)
  await expect(
    page
      .getByRole('region', { name: /candlestick chart/ })
      .locator('canvas')
      .first(),
  ).toBeVisible()
  if (count > 0) {
    await expect(page.getByText(`Drawings on this chart (${count})`, { exact: true })).toBeVisible({
      timeout: 30_000,
    })
  }
  await page.evaluate(
    () =>
      new Promise<void>((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
      ),
  )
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
  return { count: sorted.length, p50: at(0.5), p95: at(0.95), max: sorted.at(-1) ?? NaN }
}

const measures = (page: Page, name: string): Promise<number[]> =>
  page.evaluate(
    (value) => performance.getEntriesByName(`tp-chart:${value}`).map((entry) => entry.duration),
    name,
  )

async function clearMeasures(page: Page): Promise<void> {
  await page.evaluate(() => {
    performance.clearMeasures('tp-chart:drawing-frame')
    performance.clearMeasures('tp-chart:drawing-hit')
    ;(globalThis as unknown as { __drawingBench: { slow: number[] } }).__drawingBench.slow = []
  })
}

async function startFrames(page: Page, durationMs: number): Promise<void> {
  await page.evaluate((duration) => {
    const state = (
      globalThis as unknown as {
        __drawingBench: { frames: number[]; framesDone: boolean }
      }
    ).__drawingBench
    state.frames = []
    state.framesDone = false
    const end = performance.now() + duration
    const tick = (now: number): void => {
      state.frames.push(now)
      if (now < end) requestAnimationFrame(tick)
      else state.framesDone = true
    }
    requestAnimationFrame(tick)
  }, durationMs)
}

async function frameRate(page: Page): Promise<number> {
  await page.waitForFunction(
    () =>
      (globalThis as unknown as { __drawingBench: { framesDone: boolean } }).__drawingBench
        .framesDone,
  )
  return page.evaluate(() => {
    const frames = (globalThis as unknown as { __drawingBench: { frames: number[] } })
      .__drawingBench.frames
    if (frames.length < 2) return 0
    return ((frames.length - 1) * 1000) / (frames.at(-1)! - frames[0]!)
  })
}

async function pan(page: Page, moves = 60): Promise<void> {
  const chart = page.getByRole('region', { name: /candlestick chart/ })
  const box = (await chart.boundingBox())!
  const start = { x: box.x + box.width * 0.7, y: box.y + box.height * 0.45 }
  const cdp = await page.context().newCDPSession(page)
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [start] })
  for (let step = 1; step <= moves; step += 1) {
    await cdp.send('Input.dispatchTouchEvent', {
      type: 'touchMove',
      touchPoints: [{ x: start.x - (280 * step) / moves, y: start.y }],
    })
    await page.waitForTimeout(16)
  }
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  await cdp.detach()
}

async function heapBytes(page: Page): Promise<number> {
  const cdp = await page.context().newCDPSession(page)
  await cdp.send('HeapProfiler.collectGarbage')
  const usage = (await cdp.send('Runtime.getHeapUsage')) as { usedSize: number }
  await cdp.detach()
  return usage.usedSize
}

const results: Record<string, unknown> = {}

test.afterAll(() => {
  mkdirSync('test-results', { recursive: true })
  writeFileSync('test-results/drawing-benchmark.json', JSON.stringify(results, null, 2))
  console.log(JSON.stringify(results, null, 2))
})

test('benchmark metadata proves a production build and records the machine', async ({
  page,
  browser,
}) => {
  await page.goto('/login')
  const screen = await page.evaluate(() => ({
    devicePixelRatio,
    screen: `${window.screen.width}x${window.screen.height}`,
    isProduction: document.querySelector('script[src*="@vite/client"]') === null,
  }))
  let commit = 'unknown'
  try {
    commit = execSync('git rev-parse --short HEAD', { cwd: '..' }).toString().trim()
    if (execSync('git status --porcelain', { cwd: '..' }).toString().trim() !== '') {
      commit += '+uncommitted changes'
    }
  } catch {
    // The artifact remains honest when run outside a checkout.
  }
  results.metadata = {
    cpu: `${cpus()[0]?.model ?? 'unknown'} x${cpus().length}`,
    ramGiB: Math.round(totalmem() / 2 ** 30),
    os: `${platform()} ${release()}`,
    browser: `${browser.browserType().name()} ${browser.version()}`,
    ...screen,
    buildCommit: commit,
    baseURL: process.env.BENCH_BASE_URL ?? 'http://127.0.0.1:4173',
    recordedAt: new Date().toISOString(),
  }
  expect(screen.isProduction, 'drawing benchmarks must use the production bundle').toBe(true)
})

test('155: 100 visible simple drawings pan at least 55 FPS', async ({ page }) => {
  await prepare(page, fixtures(100, 'lines'))
  await open(page, 100)
  await clearMeasures(page)
  await startFrames(page, 1_200)
  await pan(page)
  const fps = await frameRate(page)
  const frame = stats(await measures(page, 'drawing-frame'))
  results['pan-100-lines'] = { fps: Math.round(fps * 10) / 10, projectionMs: frame }
  expect(fps).toBeGreaterThanOrEqual(55)
})

test('156: 500 mixed drawings stay responsive and select in under 50 ms', async ({ page }) => {
  await prepare(page, fixtures(500))
  await open(page, 500)
  const selectionMs = await page.evaluate(
    () =>
      new Promise<number>((resolve, reject) => {
        const button = document.querySelector<HTMLButtonElement>(
          'ul[aria-label="Drawings on this chart"] button',
        )
        if (button === null) return reject(new Error('no drawing Select button'))
        const start = performance.now()
        const observer = new MutationObserver(() => {
          if (document.body.innerText.includes('Selected ')) {
            observer.disconnect()
            resolve(performance.now() - start)
          }
        })
        observer.observe(document.body, { childList: true, subtree: true, characterData: true })
        button.click()
      }),
  )
  results['mixed-500-selection'] = { drawings: 500, selectionMs: Math.round(selectionMs * 10) / 10 }
  expect(selectionMs).toBeLessThan(50)
})

test('157: 1000 persisted drawings load and filter in under 250 ms excluding network', async ({
  page,
}) => {
  await prepare(page, fixtures(1_000, 'lines'))
  await open(page, 1_000)
  await page.waitForFunction(() => {
    const state = (globalThis as unknown as { __drawingBench: { readyAt: number | null } })
      .__drawingBench
    return state.readyAt !== null
  })
  const loadMs = await page.evaluate(() => {
    const state = (
      globalThis as unknown as {
        __drawingBench: { responseAt: number | null; readyAt: number | null }
      }
    ).__drawingBench
    return state.readyAt! - state.responseAt!
  })
  results['load-filter-1000'] = { drawings: 1_000, afterResponseMs: Math.round(loadMs * 10) / 10 }
  expect(loadMs).toBeLessThan(250)
})

test('158: twenty 24-level Fibonacci objects keep projection under 16 ms', async ({ page }) => {
  await prepare(page, fixtures(20, 'fib'))
  await open(page, 20)
  await clearMeasures(page)
  await pan(page, 30)
  const frame = stats(await measures(page, 'drawing-frame'))
  results['fib-24-levels-x20'] = { projectionMs: frame }
  expect(frame.count).toBeGreaterThan(0)
  expect(frame.p95).toBeLessThan(16)
})

test('159: hit testing 500 mixed drawings stays under 8 ms', async ({ page }) => {
  await prepare(page, fixtures(500))
  await open(page, 500)
  await clearMeasures(page)
  const box = (await page.getByRole('region', { name: /candlestick chart/ }).boundingBox())!
  await page.mouse.click(box.x + 8, box.y + 8)
  await expect.poll(async () => (await measures(page, 'drawing-hit')).length).toBeGreaterThan(0)
  const hit = stats(await measures(page, 'drawing-hit'))
  results['hit-test-500'] = { hitMs: hit }
  expect(hit.p95).toBeLessThan(8)
})

test('160: selected-object drag sustains 55 FPS with typical projection under 16 ms', async ({
  page,
}) => {
  const state = await prepare(page, [])
  await open(page, 0)
  const chart = page.getByRole('region', { name: /candlestick chart/ })
  const initialBox = (await chart.boundingBox())!
  await page.getByRole('button', { name: 'Trend line' }).click()
  await page.mouse.click(
    initialBox.x + initialBox.width * 0.35,
    initialBox.y + initialBox.height * 0.35,
  )
  await page.mouse.click(
    initialBox.x + initialBox.width * 0.35,
    initialBox.y + initialBox.height * 0.55,
  )
  const toolbar = page.getByRole('toolbar', { name: 'Selected drawing actions' })
  await expect(toolbar).toBeVisible()
  const anchor = await toolbar.locator('..').evaluate((element) => ({
    x: Number((element as HTMLElement).dataset.anchorX),
    y: Number((element as HTMLElement).dataset.anchorY),
  }))
  await page.addStyleTag({
    content: '[aria-label="Selected drawing actions"]{visibility:hidden!important}',
  })
  const box = (await chart.boundingBox())!
  const start = {
    x: box.x + anchor.x,
    y: box.y + anchor.y * 2 - initialBox.height * 0.35,
  }
  await clearMeasures(page)
  await startFrames(page, 1_200)
  await page.mouse.move(start.x, start.y)
  await page.mouse.down()
  for (let step = 1; step <= 60; step += 1) {
    await page.mouse.move(start.x + step, start.y - step * 0.3)
    await page.waitForTimeout(16)
  }
  await page.mouse.up()
  await expect.poll(() => state.patches()).toBe(1)
  const fps = await frameRate(page)
  const frame = stats(await measures(page, 'drawing-frame'))
  results['drag-selected-60-frames'] = { fps: Math.round(fps * 10) / 10, projectionMs: frame }
  expect(fps).toBeGreaterThanOrEqual(55)
  expect(frame.p95).toBeLessThan(16)
})

test('161: the 1000-row object tree opens without a UI lockup', async ({ page }) => {
  await prepare(page, fixtures(1_000, 'lines'))
  await open(page, 1_000)
  const openedMs = await page.evaluate(
    () =>
      new Promise<number>((resolve, reject) => {
        const details = document.querySelector<HTMLDetailsElement>('details')
        if (details === null) return reject(new Error('drawing details missing'))
        const start = performance.now()
        details.open = true
        requestAnimationFrame(() => requestAnimationFrame(() => resolve(performance.now() - start)))
      }),
  )
  const rows = await page
    .getByRole('tree', { name: 'Drawings on this chart' })
    .getByRole('treeitem')
    .count()
  results['object-tree-1000'] = { rows, openToPaintMs: Math.round(openedMs * 10) / 10 }
  expect(rows).toBe(1_000)
  expect(openedMs).toBeLessThan(250)
})

test('162: a 100-object cross-tab update burst completes without a long freeze', async ({
  page,
}) => {
  let socket: WebSocketRoute | null = null
  const data = fixtures(100, 'lines')
  const state = await prepare(page, data, (connected) => {
    socket = connected
  })
  await open(page, 100)
  await expect.poll(() => (socket === null ? 0 : 1)).toBe(1)
  await clearMeasures(page)
  const started = Date.now()
  for (const [index, item] of data.entries()) {
    socket!.send(
      JSON.stringify({
        version: 1,
        type: 'drawing.changed',
        event_id: `burst-${index}`,
        occurred_at: '2026-12-05T00:00:00Z',
        payload: {
          drawing_id: item.drawing_id,
          instrument_id: ID,
          version: 2,
          operation: 'UPDATE',
        },
      }),
    )
  }
  await expect.poll(() => state.oneGets(), { timeout: 10_000 }).toBe(100)
  await page.evaluate(
    () =>
      new Promise<void>((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
      ),
  )
  const elapsed = Date.now() - started
  const slow = await page.evaluate(
    () => (globalThis as unknown as { __drawingBench: { slow: number[] } }).__drawingBench.slow,
  )
  results['cross-tab-burst-100'] = { elapsedMs: elapsed, longestTaskMs: Math.max(0, ...slow) }
  expect(elapsed).toBeLessThan(2_000)
  expect(Math.max(0, ...slow)).toBeLessThan(250)
})

test('163: adding and removing 1000 drawings leaves no retained drawing-sized heap', async ({
  page,
}) => {
  let socket: WebSocketRoute | null = null
  const state = await prepare(page, [], (connected) => {
    socket = connected
  })
  await open(page, 0)
  await expect.poll(() => (socket === null ? 0 : 1)).toBe(1)
  const baseline = await heapBytes(page)
  state.setDrawings(fixtures(1_000, 'lines'))
  socket!.send(
    JSON.stringify({
      version: 1,
      type: 'system.resync',
      event_id: 'add',
      occurred_at: '2026-12-05T00:00:00Z',
      payload: {},
    }),
  )
  await expect(page.getByText('Drawings on this chart (1000)', { exact: true })).toBeVisible({
    timeout: 30_000,
  })
  state.setDrawings([])
  socket!.send(
    JSON.stringify({
      version: 1,
      type: 'system.resync',
      event_id: 'remove',
      occurred_at: '2026-12-05T00:00:01Z',
      payload: {},
    }),
  )
  await expect(page.getByText(/^Drawings on this chart \(/)).toHaveCount(0, { timeout: 30_000 })
  await page.waitForTimeout(500)
  const after = await heapBytes(page)
  results['add-remove-1000'] = {
    heapBeforeMiB: Math.round(baseline / 2 ** 20),
    heapAfterMiB: Math.round(after / 2 ** 20),
    growthMiB: Math.round((after - baseline) / 2 ** 20),
  }
  expect(after - baseline).toBeLessThan(40 * 2 ** 20)
})
