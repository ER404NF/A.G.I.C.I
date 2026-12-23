import { expect, test, type Page } from '@playwright/test'

// M5 chart journeys in a real browser, against the REAL library and the real API with the seeded e2e
// database (scripts/e2e_seed.py plus a backfilled BTC-USD, as for instruments.spec.ts). They cover what
// jsdom cannot: the canvas following its container, the browser's own history, focus order, and touch.
const email = process.env.E2E_OWNER_EMAIL
const password = process.env.E2E_OWNER_PASSWORD
test.skip(!email || !password, 'needs a running backend and E2E_OWNER_EMAIL/E2E_OWNER_PASSWORD')

test.use({ viewport: { width: 1440, height: 900 } })

async function signIn(page: Page): Promise<void> {
  await page.goto('/login')
  await page.getByLabel('Username').fill(email!)
  await page.getByLabel('Password', { exact: true }).fill(password!)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app/)
  await expect(page.getByRole('main')).toBeVisible()
}

async function instrumentId(page: Page, symbol: string): Promise<string | null> {
  const found = await page.request.get(`/api/v1/instruments/search?q=${symbol}`)
  const items = ((await found.json()) as { items?: { instrument_id: string; symbol: string }[] })
    .items
  return items?.find((item) => item.symbol === symbol)?.instrument_id ?? null
}

// Opens the BTC-USD chart and waits for its bars; skips when no bars are stored.
async function openBtc(page: Page): Promise<string> {
  const id = await instrumentId(page, 'BTC-USD')
  test.skip(id === null, 'no BTC-USD instrument: import the Coinbase products first')
  await page.goto(`/app/instrument/${id}`)
  const status = page.getByRole('status').filter({ hasText: /\d bars|No stored market data/ })
  await expect(status).toBeVisible({ timeout: 15_000 })
  test.skip(/There is no price data/.test((await status.textContent()) ?? ''), 'no bars backfilled')
  return id!
}

const region = (page: Page) => page.getByRole('region', { name: /^BTC-USD candlestick chart/ })

// the chart the library draws, as CSS pixels: its root element, which holds the canvases and both axes
async function canvasWidth(page: Page): Promise<number> {
  return page.evaluate(() => {
    const root = document.querySelector('[role="region"][aria-label*="candlestick"] > div')
    return root === null ? -1 : root.getBoundingClientRect().width
  })
}

const announcements = (page: Page) => page.locator('div[role="status"][aria-live="polite"]').first()

test.describe('keyboard (05-B8)', () => {
  test('arrow keys read bars aloud, plus and minus zoom, and Tab leaves the chart', async ({
    page,
  }) => {
    await signIn(page)
    await openBtc(page)
    const chart = region(page)
    await chart.focus()
    await expect(chart).toBeFocused()
    // the focus ring is drawn
    const outline = await chart.evaluate((el) => getComputedStyle(el).outlineStyle)
    expect(outline).not.toBe('none')

    await page.keyboard.press('ArrowLeft')
    await expect(announcements(page)).toContainText(/open .*close .*volume/)
    await page.keyboard.press('Home')
    await expect(announcements(page)).toContainText(/open /)
    await page.keyboard.press('End')
    await page.keyboard.press('+')
    await expect(announcements(page)).toHaveText('Zoomed in')
    await page.keyboard.press('-')
    await expect(announcements(page)).toHaveText('Zoomed out')

    // Tab is never taken: focus moves on. The only other stop inside the chart is the library's own
    // attribution link (its licence asks for it); one more Tab leaves the chart altogether.
    await page.keyboard.press('Tab')
    await expect(chart).not.toBeFocused()
    const stop = () =>
      chart.evaluate((el) => {
        const a = document.activeElement
        if (a === null || !el.contains(a)) return 'outside'
        return a.tagName === 'A' ? 'attribution link' : `trapped on ${a.tagName}`
      })
    if ((await stop()) !== 'outside') {
      expect(await stop()).toBe('attribution link')
      await page.keyboard.press('Tab')
    }
    expect(await stop()).toBe('outside')
    // and Shift+Tab walks back to the region (through the attribution link where an engine stops on it)
    for (let step = 0; step < 3; step += 1) {
      if (await chart.evaluate((el) => document.activeElement === el)) break
      await page.keyboard.press('Shift+Tab')
    }
    await expect(chart).toBeFocused()
  })
})

test.describe('layout (05-B13)', () => {
  test('the canvas follows its container when the window is resized, and the observer is released', async ({
    page,
  }) => {
    await page.addInitScript(() => {
      const observed = new Set<Element>()
      const Native = window.ResizeObserver
      ;(window as unknown as { __observed: Set<Element> }).__observed = observed
      window.ResizeObserver = class extends Native {
        private readonly mine = new Set<Element>()
        override observe(target: Element, options?: ResizeObserverOptions): void {
          this.mine.add(target)
          observed.add(target)
          super.observe(target, options)
        }
        override unobserve(target: Element): void {
          this.mine.delete(target)
          observed.delete(target)
          super.unobserve(target)
        }
        override disconnect(): void {
          for (const target of this.mine) observed.delete(target)
          this.mine.clear()
          super.disconnect()
        }
      }
    })
    await signIn(page)
    await openBtc(page)
    // what the chart watches: the observed elements that are its own container (or inside it)
    const watchedByChart = () =>
      page.evaluate(() => {
        const observed = (window as unknown as { __observed: Set<Element> }).__observed
        const chart = document.querySelector('[role="region"][aria-label*="candlestick"]')
        return chart === null ? -1 : [...observed].filter((el) => chart.contains(el)).length
      })
    expect(await watchedByChart()).toBeGreaterThan(0)
    // remember those very elements, to look for them again after the page is left
    await page.evaluate(() => {
      const w = window as unknown as { __observed: Set<Element>; __mine: Element[] }
      const chart = document.querySelector('[role="region"][aria-label*="candlestick"]')!
      w.__mine = [...w.__observed].filter((el) => chart.contains(el))
    })

    const widths: number[] = []
    for (const width of [1440, 1200, 1024, 900]) {
      await page.setViewportSize({ width, height: 900 })
      const container = await region(page).evaluate((el) => el.getBoundingClientRect().width)
      await expect
        .poll(() => canvasWidth(page), { timeout: 5_000 })
        .toBeLessThanOrEqual(container + 1)
      await expect.poll(() => canvasWidth(page), { timeout: 5_000 }).toBeGreaterThan(container - 8)
      widths.push(container)
    }
    expect(widths[0]).toBeGreaterThan(widths[3]!) // the container really did change

    // leaving the page releases every observer the chart created (no leak across mounts)
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.getByRole('link', { name: 'News' }).first().click()
    await expect(page).toHaveURL(/\/app\/news/)
    await expect
      .poll(
        () =>
          page.evaluate(() => {
            const w = window as unknown as { __observed: Set<Element>; __mine: Element[] }
            return w.__mine.filter((el) => w.__observed.has(el)).length
          }),
        { timeout: 5_000 },
      )
      .toBe(0)
  })

  test('opening and closing the watchlist drawer resizes the chart and restores it', async ({
    page,
  }) => {
    await signIn(page)
    await openBtc(page)
    const before = await canvasWidth(page)
    await page.getByRole('button', { name: 'Show watchlists' }).click()
    await expect(page.getByRole('complementary').or(page.getByRole('dialog')).first()).toBeVisible()
    await expect.poll(() => canvasWidth(page), { timeout: 5_000 }).toBeLessThanOrEqual(before)
    const open = await canvasWidth(page)
    const container = await region(page).evaluate((el) => el.getBoundingClientRect().width)
    expect(open).toBeLessThanOrEqual(container + 1)
    await page
      .getByRole('button', { name: /Hide watchlists|Close/ })
      .first()
      .click()
    await expect
      .poll(() => canvasWidth(page), { timeout: 5_000 })
      .toBeGreaterThanOrEqual(before - 2)
  })

  test('the 1024 breakpoint switches the shell layout and the chart still fills its container', async ({
    page,
  }) => {
    await signIn(page)
    await openBtc(page)
    for (const width of [1100, 1024, 1023, 800]) {
      await page.setViewportSize({ width, height: 900 })
      const container = await region(page).evaluate((el) => el.getBoundingClientRect().width)
      await expect
        .poll(() => canvasWidth(page), { timeout: 5_000 })
        .toBeLessThanOrEqual(container + 1)
      await expect.poll(() => canvasWidth(page), { timeout: 5_000 }).toBeGreaterThan(container - 8)
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      )
      expect(overflow).toBeLessThanOrEqual(0) // no horizontal page scroll at any width
    }
  })

  test('turning a phone sideways and back resizes the canvas both times', async ({ page }) => {
    await signIn(page)
    await openBtc(page)
    await page.setViewportSize({ width: 390, height: 844 })
    const portrait = await canvasWidth(page)
    await expect.poll(() => canvasWidth(page)).toBeLessThanOrEqual(390)
    await page.setViewportSize({ width: 844, height: 390 })
    await expect.poll(() => canvasWidth(page)).toBeGreaterThan(portrait + 100)
    await page.setViewportSize({ width: 390, height: 844 })
    await expect.poll(() => canvasWidth(page)).toBeLessThanOrEqual(390)
  })
})

test.describe('history (05-B17)', () => {
  test('browser Back returns to the previous instrument and its chart', async ({ page }) => {
    await signIn(page)
    const acme = await instrumentId(page, 'ACME')
    test.skip(acme === null, 'seed data missing: run scripts/e2e_seed.py against the E2E db')
    await openBtc(page)
    await page.goto(`/app/instrument/${acme}`)
    await expect(page.getByRole('heading', { name: 'ACME', level: 1 })).toBeVisible()
    await page.goBack()
    await expect(page.getByRole('heading', { name: 'BTC-USD', level: 1 })).toBeVisible()
    await expect(region(page)).toBeVisible()
    await expect(page.getByRole('region', { name: /candlestick chart/ })).toHaveCount(1)
    await page.goForward()
    await expect(page.getByRole('heading', { name: 'ACME', level: 1 })).toBeVisible()
  })

  test('chart choices in the address survive a reload and Back', async ({ page }) => {
    await signIn(page)
    const id = await openBtc(page)
    await page
      .getByRole('group', { name: /^Timeframe for BTC-USD/ })
      .getByRole('button', { name: '5m', exact: true })
      .click()
    await page.getByRole('button', { name: 'Log' }).click()
    await expect(page).toHaveURL(/tf=5m/)
    await expect(page).toHaveURL(/scale=log/)
    await page.reload()
    await expect(
      page
        .getByRole('group', { name: /^Timeframe for BTC-USD/ })
        .getByRole('button', { name: '5m', exact: true }),
    ).toHaveAttribute('aria-pressed', 'true')
    await expect(page.getByRole('button', { name: 'Log' })).toHaveAttribute('aria-pressed', 'true')
    // the address replaced itself while choosing: one Back leaves the instrument, not the choice
    await page.goBack()
    await expect(page).not.toHaveURL(new RegExp(`/instrument/${id}`))
  })

  test('an instrument that is not active still loads its history, and asks for no live stream', async ({
    page,
  }) => {
    await signIn(page)
    const id = await instrumentId(page, 'BTC-USD')
    test.skip(id === null, 'no BTC-USD instrument')
    await page.route(`**/api/v1/instruments/${id}`, async (route) => {
      const response = await route.fetch()
      const body = (await response.json()) as Record<string, unknown>
      await route.fulfill({ response, json: { ...body, status: 'DELISTED' } })
    })
    const sent: string[] = []
    page.on('websocket', (socket) => {
      if (socket.url().includes('/ws/market-data'))
        socket.on('framesent', (f) => sent.push(String(f.payload)))
    })
    await page.goto(`/app/instrument/${id}`)
    const status = page.getByRole('status').filter({ hasText: /\d bars|No stored market data/ })
    await expect(status).toBeVisible({ timeout: 15_000 })
    test.skip(
      /There is no price data/.test((await status.textContent()) ?? ''),
      'no bars backfilled',
    )
    await expect(page.getByText('Not active · delisted')).toBeVisible()
    await expect(
      page.getByText('Live updates are off: this instrument is not active.'),
    ).toBeVisible()
    await expect(region(page).locator('canvas').first()).toBeVisible()
    await page.waitForTimeout(1_000)
    expect(sent.filter((frame) => frame.includes(id!))).toEqual([]) // nothing subscribed for it
  })
})

// M5.92-M5.93 (05-B10): a phone-sized touch screen. Gestures are sent with the browser's own input
// protocol (Chromium only), so the page sees what a finger would do.
test.describe('touch (05-B10)', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })

  const pixels = (page: Page) =>
    page.evaluate(() => {
      const canvas = document.querySelector<HTMLCanvasElement>(
        '[role="region"][aria-label*="candlestick"] canvas',
      )
      return canvas === null ? '' : canvas.toDataURL().slice(-400)
    })

  // how far the page has scrolled: the shell scrolls inside its own container, not the window
  const scrolled = (page: Page) =>
    page.evaluate(() => {
      let node: Element | null = document.querySelector(
        '[role="region"][aria-label*="candlestick"]',
      )
      while (node !== null) {
        const style = getComputedStyle(node)
        if (/(auto|scroll)/.test(style.overflowY) && node.scrollHeight > node.clientHeight) {
          return node.scrollTop
        }
        node = node.parentElement
      }
      return window.scrollY
    })

  // A finger, sent through the browser's own touch input: down, a run of small moves, up. (The
  // protocol's scroll-gesture shortcut does not scroll the shell's inner container, so the touches
  // are sent one by one, as a hand would.)
  async function swipe(page: Page, x: number, y: number, dx: number, dy: number): Promise<void> {
    const cdp = await page.context().newCDPSession(page)
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] })
    for (let step = 1; step <= 12; step += 1) {
      const touchPoints = [{ x: x + (dx * step) / 12, y: y + (dy * step) / 12 }]
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints })
      await page.waitForTimeout(16)
    }
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    await page.waitForTimeout(300)
  }

  // two fingers moving apart (or together) around a point
  async function pinch(page: Page, x: number, y: number, from: number, to: number): Promise<void> {
    const cdp = await page.context().newCDPSession(page)
    const at = (gap: number) => [
      { x: x - gap / 2, y, id: 1 },
      { x: x + gap / 2, y, id: 2 },
    ]
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: at(from) })
    for (let step = 1; step <= 12; step += 1) {
      await cdp.send('Input.dispatchTouchEvent', {
        type: 'touchMove',
        touchPoints: at(from + ((to - from) * step) / 12),
      })
      await page.waitForTimeout(16)
    }
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    await page.waitForTimeout(300)
  }

  test('the chart fits the screen and its options stay reachable', async ({
    page,
    browserName,
  }) => {
    test.skip(browserName !== 'chromium', 'touch gestures are sent through the Chromium protocol')
    await signIn(page)
    await openBtc(page)
    const box = (await region(page).boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(390)
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    )
    expect(overflow).toBeLessThanOrEqual(0)
    await page.getByText('Chart options').click()
    await page.getByRole('button', { name: 'Log', exact: true }).click()
    await expect(page.getByRole('button', { name: 'Log', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    // every control the phone shows can be touched with a thumb
    for (const name of ['Reset view', 'Volume']) {
      const target = (await page.getByRole('button', { name }).boundingBox())!
      expect(target.height).toBeGreaterThanOrEqual(24)
    }
  })

  test('a vertical drag on the chart scrolls the page; a sideways drag pans; a pinch zooms', async ({
    page,
    browserName,
  }) => {
    test.skip(browserName !== 'chromium', 'touch gestures are sent through the Chromium protocol')
    await signIn(page)
    await openBtc(page)
    await region(page).scrollIntoViewIfNeeded()
    const box = (await region(page).boundingBox())!
    const x = Math.round(box.x + box.width / 2)
    const y = Math.round(Math.min(box.y + box.height / 2, 700))

    // a vertical drag that starts on the chart scrolls the page, in both directions
    const start = await scrolled(page)
    await swipe(page, x, y, 0, 200)
    const up = await scrolled(page)
    expect(up).toBeLessThan(start)
    await region(page).scrollIntoViewIfNeeded()
    const down0 = await scrolled(page)
    await swipe(page, x, y, 0, -200)
    expect(await scrolled(page)).toBeGreaterThan(down0)

    // a sideways drag pans the chart (and does not scroll the page)
    await region(page).scrollIntoViewIfNeeded()
    const pageAt = await scrolled(page)
    const still = await pixels(page)
    await swipe(page, x, y, 150, 0)
    await expect.poll(() => pixels(page)).not.toBe(still)
    expect(await scrolled(page)).toBe(pageAt)

    // two fingers moving apart zoom it
    const panned = await pixels(page)
    await pinch(page, x, y, 60, 220)
    await expect.poll(() => pixels(page)).not.toBe(panned)
  })

  test('a long press tracks the bar under the finger', async ({ page, browserName }) => {
    test.skip(browserName !== 'chromium', 'touch gestures are sent through the Chromium protocol')
    await signIn(page)
    await openBtc(page)
    await region(page).scrollIntoViewIfNeeded()
    const box = (await region(page).boundingBox())!
    const x = Math.round(box.x + box.width / 2)
    const y = Math.round(Math.min(box.y + box.height / 2, 700))
    const cdp = await page.context().newCDPSession(page)
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] })
    await page.waitForTimeout(800)
    await cdp.send('Input.dispatchTouchEvent', {
      type: 'touchMove',
      touchPoints: [{ x: x + 20, y }],
    })
    await expect(page.getByRole('group', { name: 'Price values' })).toContainText(/^Bar /)
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  })
})
