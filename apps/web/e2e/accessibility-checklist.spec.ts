import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

// M2.61: the "manual" accessibility checklist, with every part a browser can check made automatic. What a
// browser cannot decide (what a screen reader says aloud, whether a person finds a state obvious without
// colour) stays with the owner (docs/evidence/OWNER-ACTIONS.md row 6). Items already proven by
// shell.spec.ts are named in docs/evidence/M02-gate.md, not repeated here.
const email = process.env.E2E_OWNER_EMAIL
const password = process.env.E2E_OWNER_PASSWORD

test.skip(!email || !password, 'needs a running backend and E2E_OWNER_EMAIL/E2E_OWNER_PASSWORD')

async function signIn(page: Page): Promise<void> {
  await page.goto('/login')
  await page.getByLabel('Username').fill(email!)
  await page.getByLabel('Password', { exact: true }).fill(password!)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app/)
}

/** Press Tab until `done` says the focused element is the one wanted; the failure lists where focus went. */
async function tabUntil(page: Page, done: () => Promise<boolean>, limit = 40): Promise<void> {
  const visited: string[] = []
  for (let i = 0; i < limit; i += 1) {
    await page.keyboard.press('Tab')
    if (await done()) return
    visited.push(
      await page.evaluate(() => {
        const el = document.activeElement
        return `${el?.tagName.toLowerCase()}[${el?.getAttribute('aria-label') ?? el?.textContent?.trim().slice(0, 20)}]`
      }),
    )
  }
  throw new Error(`focus never reached the target in ${limit} Tab presses: ${visited.join(' > ')}`)
}

const focusedLabel = (page: Page) =>
  page.evaluate(() => {
    const el = document.activeElement as HTMLInputElement | null
    return el?.labels?.[0]?.textContent?.trim() ?? el?.getAttribute('aria-label') ?? ''
  })

test('keyboard-only login: Tab to each field, type, Enter', async ({ page }) => {
  await page.goto('/login')
  await tabUntil(page, async () => (await focusedLabel(page)) === 'Username')
  await page.keyboard.type(email!)
  await page.keyboard.press('Tab')
  expect(await focusedLabel(page)).toBe('Password')
  await page.keyboard.type(password!)
  await page.keyboard.press('Enter') // submits the form from the password field
  await expect(page).toHaveURL(/\/app/)
})

test('keyboard-only primary navigation reaches a route with Enter', async ({ page }) => {
  await signIn(page)
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())
  const before = page.url()
  await tabUntil(page, () =>
    page.evaluate(() => {
      const el = document.activeElement
      return (
        el?.tagName === 'A' &&
        el.closest('nav[aria-label="Primary"]') !== null &&
        !el.getAttribute('aria-current')
      )
    }),
  )
  await page.keyboard.press('Enter')
  await expect(page).not.toHaveURL(before)
})

test.describe('mobile', () => {
  test.use({ viewport: { width: 390, height: 844 } })

  test('the drawer opens from the keyboard, traps Tab and Shift+Tab, and Escape returns focus', async ({
    page,
  }) => {
    await signIn(page)
    const opener = page.getByRole('button', { name: 'Show watchlists' })
    await opener.focus()
    await page.keyboard.press('Enter')
    const drawer = page.getByRole('dialog', { name: 'Watchlists' })
    await expect(drawer).toBeVisible()

    const insideDrawer = () =>
      page.evaluate(() => document.activeElement?.closest('[role="dialog"]') !== null)
    for (let i = 0; i < 12; i += 1) {
      await page.keyboard.press('Tab')
      expect(await insideDrawer(), `Tab ${i + 1} left the drawer`).toBe(true)
    }
    for (let i = 0; i < 12; i += 1) {
      await page.keyboard.press('Shift+Tab')
      expect(await insideDrawer(), `Shift+Tab ${i + 1} left the drawer`).toBe(true)
    }
    await page.keyboard.press('Escape')
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await expect(opener).toBeFocused()
  })
})

test('the profile menu is operable by keyboard: Enter opens, arrows move, Escape returns focus', async ({
  page,
}) => {
  await signIn(page)
  const trigger = page.getByRole('button', { name: 'Open profile menu' })
  await trigger.focus()
  await page.keyboard.press('Enter')
  const items = page.getByRole('menuitem')
  await expect(items).toHaveCount(3)
  await expect(items.first()).toBeFocused()
  await page.keyboard.press('ArrowDown')
  await expect(items.nth(1)).toBeFocused()
  await page.keyboard.press('ArrowDown')
  await expect(items.nth(2)).toBeFocused()
  await page.keyboard.press('ArrowUp')
  await expect(items.nth(1)).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(items).toHaveCount(0)
  await expect(trigger).toBeFocused()
})

for (const [zoom, width, height] of [
  ['200%', 640, 450],
  ['400% (the reflow width, WCAG 1.4.10)', 320, 256],
] as const) {
  test(`${zoom} zoom keeps the core functions and never scrolls sideways`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await signIn(page)
    for (const path of ['/app', '/app/news', '/app/settings']) {
      await page.goto(path)
      await expect(page.getByRole('main')).toBeVisible()
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      )
      expect(overflow, `${path} at ${zoom} scrolls sideways`).toBeLessThanOrEqual(0)
    }
    // search and the way to the watchlists are still reachable
    await page.goto('/app')
    await expect(
      page
        .getByRole('combobox', { name: 'Global search' })
        .or(page.getByRole('button', { name: 'Search', exact: true })),
    ).toBeVisible()
    await expect(page.getByRole('button', { name: 'Show watchlists' })).toBeVisible()
  })
}

test('visible focus survives forced colours (Windows high contrast)', async ({ page }) => {
  await page.emulateMedia({ forcedColors: 'active' })
  await page.goto('/login')
  await expect(page.getByLabel('Username')).toBeVisible() // the form has rendered
  const seen: string[] = []
  for (let i = 0; i < 6; i += 1) {
    await page.keyboard.press('Tab')
    const outline = await page.evaluate(() => {
      const el = document.activeElement as HTMLElement | null
      if (!el || el === document.body) return null
      const style = getComputedStyle(el)
      return {
        what: `${el.tagName.toLowerCase()}[${el.getAttribute('aria-label') ?? el.textContent?.trim().slice(0, 16) ?? ''}]`,
        visible: style.outlineStyle !== 'none' && Number.parseFloat(style.outlineWidth) > 0,
      }
    })
    if (outline) seen.push(outline.visible ? '' : outline.what)
  }
  expect(seen.length).toBeGreaterThan(2)
  expect(seen.filter(Boolean), 'focused controls with no outline under forced colours').toEqual([])
})

test('every button and link on the main routes has a spoken name', async ({ page }) => {
  await signIn(page)
  const unnamed: string[] = []
  for (const path of ['/app', '/app/news', '/app/settings', '/app/settings/data-sources']) {
    await page.goto(path)
    await expect(page.getByRole('main')).toBeVisible()
    const snapshot = await page.locator('body').ariaSnapshot()
    for (const line of snapshot.split('\n')) {
      if (
        /^\s*- (button|link|menuitem|tab|checkbox|combobox|textbox)(\s+\[[^\]]*\])*:?$/.test(line)
      ) {
        unnamed.push(`${path}: ${line.trim()}`)
      }
    }
  }
  expect(unnamed).toEqual([])
})

test('the sign-in page names its password input for password managers and lets a paste through', async ({
  page,
}) => {
  await page.goto('/login')
  const field = page.getByLabel('Password', { exact: true })
  await expect(field).toHaveAttribute('type', 'password')
  await expect(field).toHaveAttribute('autocomplete', 'current-password')
  await field.focus()
  const outcome = await page.evaluate(() => {
    const input = document.activeElement as HTMLInputElement
    const data = new DataTransfer()
    data.setData('text/plain', 'pasted-secret')
    const event = new ClipboardEvent('paste', {
      clipboardData: data,
      bubbles: true,
      cancelable: true,
    })
    input.dispatchEvent(event)
    return { prevented: event.defaultPrevented, onpaste: input.onpaste === null }
  })
  expect(outcome.prevented, 'the page cancelled the paste').toBe(false)
  expect(outcome.onpaste).toBe(true)
})

test('colour is not the only carrier: axe finds no link-in-text-block or colour-only failures', async ({
  page,
}) => {
  await signIn(page)
  for (const path of ['/app', '/app/news', '/app/settings/data-sources']) {
    await page.goto(path)
    await expect(page.getByRole('main')).toBeVisible()
    const results = await new AxeBuilder({ page })
      .withRules(['link-in-text-block', 'color-contrast'])
      .analyze()
    expect(results.violations.map((v) => `${path}: ${v.id}`)).toEqual([])
  }
})
