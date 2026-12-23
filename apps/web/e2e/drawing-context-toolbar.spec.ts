import { expect, test, type Locator, type Page } from '@playwright/test'
import { FIXED_NOW, makeBars, mockChartApi, type ChartScenario } from './chart-fixtures'

const END_SECONDS = Math.floor(FIXED_NOW / 1000)
const scenario: ChartScenario = {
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

const anchor = async (toolbar: Locator): Promise<{ x: number; y: number }> =>
  toolbar.locator('..').evaluate((element) => ({
    x: Number((element as HTMLElement).dataset.anchorX),
    y: Number((element as HTMLElement).dataset.anchorY),
  }))

async function pan(page: Page, chart: Locator, deltaX: number): Promise<void> {
  // With wider system fonts the toolbars wrap and push the chart partly below the screen, where a
  // touch would hit nothing.
  await chart.evaluate((element) => element.scrollIntoView({ block: 'center' }))
  const box = await chart.boundingBox()
  if (box === null) throw new Error('chart has no browser layout box')
  const x = box.x + box.width * 0.6
  const y = box.y + box.height * 0.5
  const cdp = await page.context().newCDPSession(page)
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] })
  for (let step = 1; step <= 12; step += 1) {
    await cdp.send('Input.dispatchTouchEvent', {
      type: 'touchMove',
      touchPoints: [{ x: x + (deltaX * step) / 12, y }],
    })
    await page.waitForTimeout(16)
  }
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
}

async function touchTap(page: Page, x: number, y: number): Promise<void> {
  const cdp = await page.context().newCDPSession(page)
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] })
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
}

async function touchDrag(
  page: Page,
  from: { x: number; y: number },
  to: { x: number; y: number },
): Promise<void> {
  const cdp = await page.context().newCDPSession(page)
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [from] })
  for (let step = 1; step <= 12; step += 1) {
    await cdp.send('Input.dispatchTouchEvent', {
      type: 'touchMove',
      touchPoints: [
        {
          x: from.x + ((to.x - from.x) * step) / 12,
          y: from.y + ((to.y - from.y) * step) / 12,
        },
      ],
    })
    await page.waitForTimeout(16)
  }
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  await page.waitForTimeout(300)
}

async function pinch(page: Page, x: number, y: number): Promise<void> {
  const cdp = await page.context().newCDPSession(page)
  const touches = (gap: number) => [
    { x: x - gap / 2, y, id: 1 },
    { x: x + gap / 2, y, id: 2 },
  ]
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: touches(60) })
  for (let step = 1; step <= 12; step += 1) {
    await cdp.send('Input.dispatchTouchEvent', {
      type: 'touchMove',
      touchPoints: touches(60 + (60 * step) / 12),
    })
    await page.waitForTimeout(16)
  }
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
}

test.use({ viewport: { width: 1440, height: 900 } })

test('selected drawing toolbar follows pan, zoom and resize without stale coordinates', async ({
  page,
}) => {
  await mockChartApi(page, scenario)
  await page.emulateMedia({ reducedMotion: 'reduce' })
  const first = scenario.bars[220]!
  const second = scenario.bars[250]!
  await page.route('**/api/v1/drawings*', (route) =>
    route.fulfill({
      status: 200,
      json: {
        drawings: [
          {
            drawing_id: '22222222-2222-4222-8222-222222222222',
            instrument_id: scenario.instrumentId,
            drawing_type: 'TREND_LINE',
            scope: 'GLOBAL_SYMBOL',
            layout_id: null,
            chart_slot_id: null,
            pane_role: 'PRICE',
            anchors: [
              {
                time_ns: first.bar_start_ns,
                price: first.close,
                logical_bar_key: null,
                pane_role: 'PRICE',
              },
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
            created_at: '2026-03-09T19:00:00Z',
            updated_at: '2026-03-09T19:00:00Z',
          },
        ],
      },
    }),
  )

  await page.goto(`/app/instrument/${scenario.instrumentId}`)
  const chart = page.getByRole('region', { name: /^BTC-USD candlestick chart/ })
  await expect(chart.locator('canvas').first()).toBeVisible()
  await page.getByText('Drawings on this chart (1)').click()
  await page.getByRole('button', { name: 'Select', exact: true }).click()

  const toolbar = page.getByRole('toolbar', { name: 'Selected drawing actions' })
  await expect(toolbar).toBeVisible()
  const longestMotionMs = await toolbar.locator('*').evaluateAll((elements) => {
    const milliseconds = (value: string): number =>
      Math.max(
        ...value.split(',').map((part) => {
          const duration = part.trim()
          return duration.endsWith('ms')
            ? Number.parseFloat(duration)
            : Number.parseFloat(duration) * 1000
        }),
      )
    return Math.max(
      0,
      ...elements.flatMap((element) => {
        const style = getComputedStyle(element)
        return [milliseconds(style.animationDuration), milliseconds(style.transitionDuration)]
      }),
    )
  })
  expect(longestMotionMs).toBeLessThanOrEqual(0.01)

  const lastAction = toolbar.getByRole('button', { name: 'Deselect drawing' })
  await lastAction.focus()
  await page.keyboard.press('Tab')
  await expect
    .poll(() => toolbar.evaluate((element) => element.contains(document.activeElement)))
    .toBe(false)
  const initial = await anchor(toolbar)

  await pan(page, chart, -180)
  await expect
    .poll(async () => (await anchor(toolbar)).x, { message: 'toolbar follows chart pan' })
    .not.toBeCloseTo(initial.x, 0)
  const afterPan = await anchor(toolbar)

  await chart.focus()
  await page.keyboard.press('+')
  await expect
    .poll(async () => (await anchor(toolbar)).x, { message: 'toolbar follows chart zoom' })
    .not.toBeCloseTo(afterPan.x, 0)

  const widthBeforeResize = (await chart.boundingBox())!.width
  await page.setViewportSize({ width: 820, height: 900 })
  await expect.poll(async () => (await chart.boundingBox())!.width).toBeLessThan(widthBeforeResize)
  await expect(toolbar).toBeVisible()
  const afterResize = await anchor(toolbar)
  const resizedChart = (await chart.boundingBox())!
  expect(afterResize.x).toBeGreaterThanOrEqual(0)
  expect(afterResize.x).toBeLessThanOrEqual(resizedChart.width)
  expect(afterResize.y).toBeGreaterThanOrEqual(0)
  expect(afterResize.y).toBeLessThanOrEqual(resizedChart.height)

  // Work out which drag direction moves this drawing toward the left edge, then continue until the
  // selected geometry leaves the pane. This avoids encoding the chart library's drag convention.
  await pan(page, chart, -100)
  await expect.poll(async () => (await anchor(toolbar)).x).not.toBeCloseTo(afterResize.x, 0)
  const probe = await anchor(toolbar)
  const offscreenDirection = probe.x < afterResize.x ? -260 : 260
  for (let step = 0; step < 10 && (await toolbar.count()) > 0; step += 1) {
    await pan(page, chart, offscreenDirection)
    await page.waitForTimeout(50)
  }
  await expect(toolbar).toHaveCount(0)

  for (let step = 0; step < 10 && (await toolbar.count()) === 0; step += 1) {
    await pan(page, chart, -offscreenDirection)
    await page.waitForTimeout(50)
  }
  await expect(toolbar).toBeVisible()
  const returned = await anchor(toolbar)
  expect(returned.x).not.toBeCloseTo(afterResize.x, 0)

  await toolbar.getByRole('button', { name: 'Deselect drawing' }).click()
  await expect(toolbar).toHaveCount(0)
})

test('chart image export contains drawings and stamps attribution', async ({ page }) => {
  await page.addInitScript(() => {
    const originalFillText = CanvasRenderingContext2D.prototype.fillText
    CanvasRenderingContext2D.prototype.fillText = function (
      text: string,
      x: number,
      y: number,
      maxWidth?: number,
    ): void {
      if (text === 'TradingView') {
        const state = globalThis as unknown as { __drawingExportAttributions?: number }
        state.__drawingExportAttributions = (state.__drawingExportAttributions ?? 0) + 1
      }
      if (maxWidth === undefined) originalFillText.call(this, text, x, y)
      else originalFillText.call(this, text, x, y, maxWidth)
    }
    const originalToBlob = HTMLCanvasElement.prototype.toBlob
    HTMLCanvasElement.prototype.toBlob = function (callback, type, quality): void {
      const state = globalThis as unknown as { __drawingExports?: string[] }
      state.__drawingExports = [...(state.__drawingExports ?? []), this.toDataURL('image/png')]
      originalToBlob.call(this, callback, type, quality)
    }
  })
  await mockChartApi(page, scenario)
  const first = scenario.bars[220]!
  const second = scenario.bars[250]!
  let hidden = false
  const dto = () => ({
    drawing_id: '22222222-2222-4222-8222-222222222222',
    instrument_id: scenario.instrumentId,
    drawing_type: 'TREND_LINE',
    scope: 'GLOBAL_SYMBOL',
    layout_id: null,
    chart_slot_id: null,
    pane_role: 'PRICE',
    anchors: [
      {
        time_ns: first.bar_start_ns,
        price: first.close,
        logical_bar_key: null,
        pane_role: 'PRICE',
      },
      {
        time_ns: second.bar_start_ns,
        price: second.close,
        logical_bar_key: null,
        pane_role: 'PRICE',
      },
    ],
    geometry_options: {},
    style: { color: '#ff2f92', line_width: 4 },
    visibility: {},
    price_basis: 'RAW',
    text: null,
    locked: false,
    hidden,
    z_index: 0,
    version: hidden ? 2 : 1,
    created_at: '2026-03-09T19:00:00Z',
    updated_at: '2026-03-09T19:00:00Z',
  })
  await page.route('**/api/v1/drawings**', async (route) => {
    if (route.request().method() === 'PATCH') {
      hidden = (route.request().postDataJSON() as { hidden?: boolean }).hidden === true
      await route.fulfill({ status: 200, json: dto() })
      return
    }
    await route.fulfill({ status: 200, json: { drawings: [dto()] } })
  })

  await page.goto(`/app/instrument/${scenario.instrumentId}`)
  await expect(
    page
      .getByRole('region', { name: /^BTC-USD candlestick chart/ })
      .locator('canvas')
      .first(),
  ).toBeVisible()
  const before = await page.evaluate(
    () =>
      (globalThis as unknown as { __drawingExportAttributions?: number })
        .__drawingExportAttributions ?? 0,
  )
  const firstDownload = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Save image' }).click()
  await firstDownload
  const withDrawing = await page.evaluate(
    () => (globalThis as unknown as { __drawingExports?: string[] }).__drawingExports?.at(-1) ?? '',
  )

  await page.getByText('Drawings on this chart (1)').click()
  await page
    .getByRole('tree', { name: 'Drawings on this chart' })
    .getByRole('button', { name: 'Hide' })
    .click()
  await expect(
    page
      .getByRole('tree', { name: 'Drawings on this chart' })
      .getByRole('button', { name: 'Show' }),
  ).toBeVisible()
  await page.evaluate(
    () =>
      new Promise<void>((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
      ),
  )
  const secondDownload = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Save image' }).click()
  await secondDownload
  const withoutDrawing = await page.evaluate(
    () => (globalThis as unknown as { __drawingExports?: string[] }).__drawingExports?.at(-1) ?? '',
  )
  const after = await page.evaluate(
    () =>
      (globalThis as unknown as { __drawingExportAttributions?: number })
        .__drawingExportAttributions ?? 0,
  )

  expect(withDrawing).not.toBe('')
  expect(withoutDrawing).not.toBe('')
  expect(withDrawing).not.toBe(withoutDrawing)
  expect(after - before).toBe(2)
})

test.describe('touch ownership', () => {
  test.use({ hasTouch: true, isMobile: true })

  test('real touch places and drags a drawing, then an unowned pinch stays with the chart', async ({
    page,
  }) => {
    await mockChartApi(page, scenario)
    let stored: Record<string, unknown> | null = null
    let creates = 0
    let patches = 0
    await page.route('**/api/v1/drawings**', async (route) => {
      const request = route.request()
      const method = request.method()
      if (method === 'GET') {
        await route.fulfill({ status: 200, json: { drawings: stored === null ? [] : [stored] } })
        return
      }
      if (method === 'POST') {
        const body = request.postDataJSON() as Record<string, unknown>
        creates += 1
        stored = {
          ...body,
          drawing_id: '33333333-3333-4333-8333-333333333333',
          pane_role: 'PRICE',
          z_index: 0,
          version: 1,
          created_at: '2026-03-09T19:00:00Z',
          updated_at: '2026-03-09T19:00:00Z',
        }
        await route.fulfill({ status: 201, json: stored })
        return
      }
      if (method === 'PATCH' && stored !== null) {
        const changes = { ...(request.postDataJSON() as Record<string, unknown>) }
        delete changes.expected_version
        patches += 1
        stored = {
          ...stored,
          ...changes,
          version: Number(stored.version) + 1,
          updated_at: '2026-03-09T19:01:00Z',
        }
        await route.fulfill({ status: 200, json: stored })
        return
      }
      await route.fulfill({ status: 405, json: { detail: 'unexpected drawing request' } })
    })

    await page.goto(`/app/instrument/${scenario.instrumentId}`)
    const chart = page.getByRole('region', { name: /^BTC-USD candlestick chart/ })
    await expect(chart.locator('canvas').first()).toBeVisible()
    await page.getByRole('button', { name: 'Trend line' }).click()

    const initialBox = (await chart.boundingBox())!
    await touchTap(
      page,
      initialBox.x + initialBox.width * 0.34,
      initialBox.y + initialBox.height * 0.35,
    )
    await expect(page.getByText(/place point 2 of 2/)).toBeVisible()
    // Keep both anchors on the same logical bar. Both taps therefore receive the same horizontal
    // snap, making the selected midpoint's x-coordinate the exact x-coordinate of either handle.
    await touchTap(
      page,
      initialBox.x + initialBox.width * 0.34,
      initialBox.y + initialBox.height * 0.55,
    )
    await expect.poll(() => creates).toBe(1)
    await expect(page.getByText(/^Selected Trend line\./)).toBeVisible()

    // The new object-list summary changes the page above the chart, so remeasure before targeting
    // the second handle. Its x is the exact selected midpoint (both anchors share a logical bar);
    // derive its y from the exact midpoint and the first tap, whose price coordinate does not snap.
    // A real touch drag must produce exactly one PATCH on release.
    const selectedBox = (await chart.boundingBox())!
    const toolbar = page.getByRole('toolbar', { name: 'Selected drawing actions' })
    await expect(toolbar).toBeVisible()
    const midpoint = await anchor(toolbar)
    const firstLocal = {
      x: initialBox.width * 0.34,
      y: initialBox.height * 0.35,
    }
    const handle = {
      x: selectedBox.x + midpoint.x,
      y: selectedBox.y + midpoint.y * 2 - firstLocal.y,
    }
    await touchDrag(page, handle, { x: handle.x + 55, y: handle.y - 35 })
    await expect.poll(() => patches).toBe(1)

    const beforePinch = await anchor(toolbar)
    const beforePinchPixels = await chart
      .locator('canvas')
      .first()
      .evaluate((canvas) => (canvas as HTMLCanvasElement).toDataURL().slice(-400))
    const pinchBox = (await chart.boundingBox())!
    await pinch(page, pinchBox.x + pinchBox.width * 0.6, pinchBox.y + pinchBox.height * 0.5)
    await expect
      .poll(() =>
        chart
          .locator('canvas')
          .first()
          .evaluate((canvas) => (canvas as HTMLCanvasElement).toDataURL().slice(-400)),
      )
      .not.toBe(beforePinchPixels)
    await expect
      .poll(async () => (await anchor(toolbar)).x, { message: 'unowned pinch zooms the chart' })
      .not.toBeCloseTo(beforePinch.x, 0)
    expect(patches).toBe(1)
  })
})
