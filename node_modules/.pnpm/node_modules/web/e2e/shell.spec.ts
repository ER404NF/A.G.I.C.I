import { expect, test, type Page } from '@playwright/test'

// M2.66-M2.68 browser scenarios for the application shell, against the real
// API through Vite's proxy. Like auth-flow.spec.ts they need an owner
// (E2E_OWNER_EMAIL / E2E_OWNER_PASSWORD) and self-skip without one.
const email = process.env.E2E_OWNER_EMAIL
const password = process.env.E2E_OWNER_PASSWORD

test.skip(!email || !password, 'needs a running backend and E2E_OWNER_EMAIL/E2E_OWNER_PASSWORD')

async function signIn(page: Page, path = '/login'): Promise<void> {
  await page.goto(path)
  await page.getByLabel('Username').fill(email!)
  await page.getByLabel('Password', { exact: true }).fill(password!)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app/)
}

const launchers = (page: Page) => page.locator('[data-ai-launcher]')

test.describe('desktop', () => {
  test.use({ viewport: { width: 1440, height: 900 } })

  test('landmarks, header order and a single AI launcher on Home', async ({ page }) => {
    await signIn(page)
    await expect(page.getByRole('banner')).toBeVisible()
    await expect(page.getByRole('navigation', { name: 'Primary' })).toBeVisible()
    await expect(page.getByRole('main')).toHaveCount(1)
    await expect(page.getByRole('combobox', { name: 'Global search' })).toBeVisible()
    await expect(launchers(page)).toHaveCount(1)
    await expect(page).toHaveTitle(/^Workspace — /)
  })

  test('search combobox lists every market for a symbol and opens the chosen instrument', async ({
    page,
  }) => {
    // The search API is stubbed at the browser boundary so the dev database is not polluted
    // with invented instruments; the real endpoint is covered by the backend integration tests.
    const item = (id: string, name: string, mic: string, status: string) => ({
      instrument_id: id,
      symbol: 'DUP',
      name,
      instrument_type: 'EQUITY_COMMON',
      primary_market: { mic, country_code: 'US' },
      status,
      provider_count: 0,
      test_instrument: false,
      match: { kind: 'SYMBOL_EXACT' },
    })
    await page.route('**/api/v1/instruments/search*', (route) =>
      route.fulfill({
        json: {
          items: [
            item('00000000-0000-0000-0000-000000000001', 'Dup NYSE', 'XNYS', 'ACTIVE'),
            item('00000000-0000-0000-0000-000000000002', 'Dup Nasdaq', 'XNAS', 'DELISTED'),
          ],
          master_as_of: null,
          next_cursor: null,
        },
      }),
    )
    await signIn(page)
    const box = page.getByRole('combobox', { name: 'Global search' })
    await box.fill('dup')
    const options = page.getByRole('option')
    await expect(options).toHaveCount(2)
    await expect(options.nth(0)).toContainText('XNYS')
    await expect(options.nth(1)).toContainText('Delisted')
    await expect(box).toHaveAttribute('aria-expanded', 'true')

    await page.keyboard.press('ArrowDown')
    await page.keyboard.press('Enter')
    await expect(page).toHaveURL(/\/app\/instrument\/00000000-0000-0000-0000-000000000002$/)
    await expect(page.getByRole('option')).toHaveCount(0)
  })

  test('sidebar opens docked, changes the main width, moves the AI launcher and survives navigation', async ({
    page,
  }) => {
    await signIn(page)
    const main = page.getByRole('main')
    await expect(main).toBeVisible() // boundingBox() does not wait for the shell to render
    // main can be re-mounted once while the shell settles, so poll until it has a box
    let widthClosed = 0
    await expect
      .poll(async () => (widthClosed = (await main.boundingBox())?.width ?? 0))
      .toBeGreaterThan(0)

    await page.getByRole('button', { name: 'Show watchlists' }).click()
    const aside = page.getByRole('complementary', { name: 'Watchlists' })
    await expect(aside).toBeVisible()
    await expect(page.getByRole('dialog')).toHaveCount(0) // docked, not modal
    await expect
      .poll(async () => (await main.boundingBox())?.width ?? widthClosed)
      .toBeLessThan(widthClosed - 300)
    await expect(launchers(page)).toHaveCount(1)
    await expect(aside.getByRole('button', { name: 'AI Research' })).toBeVisible()

    // Route changes inside /app keep the sidebar (and the launcher) as they were.
    await page.getByRole('link', { name: 'News' }).click()
    await expect(page).toHaveURL(/\/app\/news$/)
    await expect(aside).toBeVisible()
    await expect(launchers(page)).toHaveCount(1)

    // Back/Forward behave naturally.
    await page.goBack()
    await expect(page).toHaveURL(/\/app$/)
    await page.goForward()
    await expect(page).toHaveURL(/\/app\/news$/)

    await page.getByRole('button', { name: 'Hide watchlists' }).click()
    await expect(aside).toHaveCount(0)
    await expect(launchers(page)).toHaveCount(1)
    await expect(page.getByRole('button', { name: 'Ask the research AI' })).toBeVisible()
  })

  test('the desktop sidebar state survives a reload', async ({ page }) => {
    await signIn(page)
    await page.getByRole('button', { name: 'Show watchlists' }).click()
    await expect(page.getByRole('complementary', { name: 'Watchlists' })).toBeVisible()
    await page.reload()
    await expect(page.getByRole('complementary', { name: 'Watchlists' })).toBeVisible()
    await page.getByRole('button', { name: 'Hide watchlists' }).click() // leave the default state
  })

  test('the AI panel is docked beside the page, truthful, Escape closes it and focus returns', async ({
    page,
  }) => {
    await signIn(page)
    await page.getByRole('button', { name: 'Ask the research AI' }).click()
    const panel = page.getByRole('complementary', { name: 'AI Research' })
    await expect(panel).toContainText('AI research is not connected yet.')
    await expect(page.getByRole('dialog')).toHaveCount(0) // docked, not a modal
    await expect(page.getByRole('main')).toBeVisible() // the page stays usable
    await expect(panel.getByRole('heading', { name: 'AI Research' })).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(panel).toHaveCount(0)
    await expect(page.locator('[data-ai-launcher]')).toBeFocused()
  })

  test('the docked AI panel does not cover the page, and can be resized from the keyboard', async ({
    page,
  }) => {
    await signIn(page)
    await page.getByRole('button', { name: 'Ask the research AI' }).click()
    const panel = page.getByRole('complementary', { name: 'AI Research' })
    const main = page.getByRole('main')
    const before = await main.boundingBox()
    const panelBox = await panel.boundingBox()
    expect(before && panelBox && before.x + before.width <= panelBox.x + 1).toBe(true)
    const handle = panel.getByRole('separator', { name: 'Resize the AI panel' })
    await handle.focus()
    const widthBefore = panelBox?.width ?? 0
    await page.keyboard.press('Shift+ArrowLeft')
    await expect(handle).toHaveAttribute('aria-valuenow', String(Math.round(widthBefore) + 64))
    const wider = await panel.boundingBox()
    const mainAfter = await main.boundingBox()
    expect(Math.round(wider?.width ?? 0)).toBe(Math.round(widthBefore) + 64)
    expect((mainAfter?.width ?? 0) < (before?.width ?? 0)).toBe(true) // the page gave the room
    await page.reload()
    await page.getByRole('button', { name: 'Ask the research AI' }).click()
    const reopened = await page.getByRole('complementary', { name: 'AI Research' }).boundingBox()
    expect(Math.round(reopened?.width ?? 0)).toBe(Math.round(widthBefore) + 64) // it remembered
    await page.getByRole('complementary', { name: 'AI Research' }).getByRole('separator').focus()
    await page.keyboard.press('Home') // leave the default behind for the next test
    await page.keyboard.press('Escape')
    await page.evaluate(() => window.localStorage.removeItem('tp.ui.preferences.v1'))
  })

  test('Ctrl+K focuses the search and the profile menu offers the right items', async ({
    page,
  }) => {
    await signIn(page)
    const search = page.getByRole('combobox', { name: 'Global search' })
    // the shortcut listener exists only once the shell has rendered; pressing the keys
    // right after the URL changes raced the route loader under parallel load
    await expect(search).toBeVisible()
    await page.keyboard.press('Control+k')
    await expect(search).toBeFocused()

    await page.getByRole('button', { name: 'Open profile menu' }).click()
    await expect(page.getByRole('menuitem')).toHaveText(['Settings', 'Data sources', 'Sign out'])
    await page.keyboard.press('Escape')
  })

  test('Settings and Data sources render real registry data without secrets', async ({ page }) => {
    await signIn(page)
    await page.getByRole('button', { name: 'Open profile menu' }).click()
    await page.getByRole('menuitem', { name: 'Data sources' }).click()
    await expect(page).toHaveURL(/\/app\/settings\/data-sources$/)
    await expect(page.getByRole('heading', { name: 'Data sources', level: 1 })).toBeVisible()
    await expect(page.getByText('SEC EDGAR', { exact: false }).first()).toBeVisible()
    await expect(page.getByText('AI research')).toBeVisible()
    const text = await page.locator('main').innerText()
    expect(text).not.toMatch(/https?:\/\/|API_KEY|SECRET|env/i)
    await expect(page.getByRole('navigation', { name: 'Settings' })).toBeVisible()
  })

  test('appearance changes apply immediately and persist across reload', async ({ page }) => {
    await signIn(page, '/login?returnTo=%2Fapp%2Fsettings%2Fappearance')
    await page.getByRole('radio', { name: 'Light' }).check()
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
    await page.reload()
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
    await page.getByRole('radio', { name: 'Dark' }).check() // restore the default
  })

  test('no horizontal page scroll on the required routes', async ({ page }) => {
    await signIn(page)
    for (const path of ['/app', '/app/news', '/app/settings', '/app/settings/data-sources']) {
      await page.goto(path)
      await page.getByRole('main').waitFor()
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      )
      expect(overflow, `${path} overflows horizontally`).toBeLessThanOrEqual(0)
    }
  })
})

test.describe('mobile', () => {
  test.use({ viewport: { width: 390, height: 844 } })

  test('the sidebar is a modal drawer and AI opens after closing it', async ({ page }) => {
    await signIn(page)
    await expect(page.getByRole('complementary')).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Search', exact: true })).toBeVisible() // compact trigger

    await page.getByRole('button', { name: 'Show watchlists' }).click()
    const drawer = page.getByRole('dialog', { name: 'Watchlists' })
    await expect(drawer).toBeVisible()
    await expect(launchers(page)).toHaveCount(1)

    await drawer.getByRole('button', { name: 'AI Research' }).click()
    await expect(page.getByRole('dialog', { name: 'AI Research' })).toBeVisible() // modal when compact
    await expect(page.getByRole('dialog')).toHaveCount(1) // never two modals
    await page.keyboard.press('Escape')
    await expect(page.getByRole('dialog')).toHaveCount(0)
  })

  test('Escape closes the drawer and returns focus to its trigger', async ({ page }) => {
    await signIn(page)
    await page.getByRole('button', { name: 'Show watchlists' }).click()
    await expect(page.getByRole('dialog', { name: 'Watchlists' })).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Show watchlists' })).toBeFocused()
  })

  test('the compact search surface opens focused and Escape returns focus', async ({ page }) => {
    await signIn(page)
    const trigger = page.getByRole('button', { name: 'Search', exact: true })
    await trigger.click()
    await expect(page.getByRole('combobox', { name: 'Search markets' }).last()).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(trigger).toBeFocused()
  })

  test('no horizontal page scroll on mobile', async ({ page }) => {
    await signIn(page)
    for (const path of ['/app', '/app/news', '/app/settings', '/app/settings/data-sources']) {
      await page.goto(path)
      await page.getByRole('main').waitFor()
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      )
      expect(overflow, `${path} overflows horizontally on mobile`).toBeLessThanOrEqual(0)
    }
  })
})

test.describe('policy checks measured in the browser', () => {
  test('primary controls meet the 40x40 CSS px product target (M2.46)', async ({ page }) => {
    await signIn(page)
    await page.getByRole('main').waitFor()
    const undersized = await page.evaluate(() => {
      const out: string[] = []
      // Buttons and form controls; inline text links in prose are exempt (WCAG 2.5.8).
      const selector = 'header button, header a, header input, main button, main input'
      for (const el of document.querySelectorAll<HTMLElement>(selector)) {
        const box = el.getBoundingClientRect()
        if (box.width === 0 || box.height === 0) continue // not rendered
        if (el.matches('.tp-skip-link')) continue // visible only while focused
        if (box.height < 39.5 || box.width < 39.5) {
          out.push(
            `${el.tagName} ${el.getAttribute('aria-label') ?? el.textContent?.trim() ?? ''} ${Math.round(box.width)}x${Math.round(box.height)}`,
          )
        }
      }
      return out
    })
    expect(undersized).toEqual([])
  })

  test('prefers-reduced-motion removes non-essential motion (M2.44)', async ({ page }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await signIn(page)
    const durations = await page.evaluate(() =>
      [...document.querySelectorAll('button, a')].map(
        (el) => getComputedStyle(el).transitionDuration,
      ),
    )
    expect(durations.length).toBeGreaterThan(0)
    for (const d of durations) {
      // each comma-separated duration is effectively zero
      for (const part of d.split(',')) expect(parseFloat(part)).toBeLessThan(0.001)
    }
  })

  test('focused content is never hidden behind the sticky header (M2.108)', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 500 })
    await signIn(page, '/login?returnTo=%2Fapp%2Fsettings%2Fdata-sources')
    await page.getByRole('heading', { name: 'Data sources', level: 1 }).waitFor()

    // Structure: the header is NOT overlaid on <main>; <main> is the scroll owner and
    // starts at or below the header's bottom edge, so scrolled content never slides under it.
    const geometry = await page.evaluate(() => {
      const header = document.querySelector('header')!.getBoundingClientRect()
      const main = document.querySelector('main')!
      return {
        headerBottom: header.bottom,
        mainTop: main.getBoundingClientRect().top,
        mainScrolls: getComputedStyle(main).overflowY,
        docScrolls: document.documentElement.scrollHeight > document.documentElement.clientHeight,
      }
    })
    expect(geometry.mainTop).toBeGreaterThanOrEqual(geometry.headerBottom - 1)
    expect(geometry.mainScrolls).toBe('auto')
    expect(geometry.docScrolls, 'no competing page-level scrollbar').toBe(false)

    // Behaviour: tabbing through the page, anything focused inside <main> is below the header.
    for (let i = 0; i < 15; i++) {
      await page.keyboard.press('Tab')
      const top = await page.evaluate(() => {
        const el = document.activeElement
        return el && el.closest('main') ? el.getBoundingClientRect().top : null
      })
      if (top !== null) expect(top).toBeGreaterThanOrEqual(geometry.headerBottom - 1)
    }
  })
})
