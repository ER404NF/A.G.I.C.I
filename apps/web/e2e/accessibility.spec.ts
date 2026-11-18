import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

// M2.60: automated axe scans of every M2 route in both themes and at desktop
// and mobile widths — zero serious/critical violations required. Automated
// checks do NOT replace the manual keyboard checklist (docs/M2-a11y-checklist.md).
const email = process.env.E2E_OWNER_EMAIL
const password = process.env.E2E_OWNER_PASSWORD

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']

async function scan(page: Page, label: string): Promise<void> {
  const results = await new AxeBuilder({ page }).withTags(TAGS).analyze()
  const blocking = results.violations.filter(
    (v) => v.impact === 'serious' || v.impact === 'critical',
  )
  const summary = blocking.map((v) => ({
    id: v.id,
    impact: v.impact,
    help: v.help,
    nodes: v.nodes.slice(0, 3).map((n) => n.target.join(' ')),
  }))
  expect(summary, `${label}: serious/critical axe violations`).toEqual([])
}

async function setTheme(page: Page, theme: 'dark' | 'light'): Promise<void> {
  await page.evaluate((value) => document.documentElement.setAttribute('data-theme', value), theme)
}

test.describe('login (public)', () => {
  for (const [name, viewport] of [
    ['desktop', { width: 1440, height: 900 }],
    ['mobile', { width: 390, height: 844 }],
  ] as const) {
    for (const theme of ['dark', 'light'] as const) {
      test(`login ${name} ${theme}`, async ({ page }) => {
        await page.setViewportSize(viewport)
        await page.goto('/login')
        await page.getByRole('heading', { name: 'Sign in' }).waitFor()
        await setTheme(page, theme)
        await scan(page, `login ${name} ${theme}`)
      })
    }
  }

  test('login with an error message shown', async ({ page }) => {
    test.skip(!email, 'needs a backend for the failed-login response')
    await page.goto('/login')
    await page.getByLabel('Username').fill('nobody@example.com')
    await page.getByLabel('Password', { exact: true }).fill('wrong-password-123')
    await page.getByRole('button', { name: 'Sign in' }).click()
    await expect(page.getByRole('alert')).toContainText('incorrect')
    await scan(page, 'login error')
  })
})

test.describe('application routes (authenticated)', () => {
  test.skip(!email || !password, 'needs a running backend and E2E_OWNER_EMAIL/E2E_OWNER_PASSWORD')

  const ROUTES = [
    '/app',
    '/app/news',
    '/app/settings',
    '/app/settings/appearance',
    '/app/settings/data-sources',
    '/app/instrument/AAPL',
  ]

  for (const [name, viewport] of [
    ['desktop', { width: 1440, height: 900 }],
    ['mobile', { width: 390, height: 844 }],
  ] as const) {
    for (const theme of ['dark', 'light'] as const) {
      test(`every route, ${name}, ${theme}`, async ({ page }) => {
        await page.setViewportSize(viewport)
        await page.goto('/login')
        await page.getByLabel('Username').fill(email!)
        await page.getByLabel('Password', { exact: true }).fill(password!)
        await page.getByRole('button', { name: 'Sign in' }).click()
        await expect(page).toHaveURL(/\/app/)

        for (const path of ROUTES) {
          await page.goto(path)
          await page.getByRole('main').waitFor()
          await page.getByRole('heading', { level: 1 }).first().waitFor()
          await setTheme(page, theme)
          // let the data-sources / capability queries settle before scanning
          await page.waitForLoadState('networkidle')
          await scan(page, `${path} ${name} ${theme}`)
        }
      })
    }
  }

  test('overlays: sidebar (docked and drawer), AI dialog, profile menu, compact search', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/login')
    await page.getByLabel('Username').fill(email!)
    await page.getByLabel('Password', { exact: true }).fill(password!)
    await page.getByRole('button', { name: 'Sign in' }).click()
    await expect(page).toHaveURL(/\/app/)

    await page.getByRole('button', { name: 'Show watchlists' }).click()
    await page.getByRole('complementary', { name: 'Watchlists' }).waitFor()
    await scan(page, 'docked sidebar open')
    await page.getByRole('button', { name: 'Hide watchlists' }).click()

    await page.getByRole('button', { name: 'Open profile menu' }).click()
    await page.getByRole('menuitem', { name: 'Settings' }).waitFor()
    await scan(page, 'profile menu open')
    await page.keyboard.press('Escape')

    await page.getByRole('button', { name: 'Ask the research AI' }).click()
    await page.getByRole('complementary', { name: 'AI Research' }).waitFor()
    await scan(page, 'AI panel open (docked)')
    await page.keyboard.press('Escape')

    await page.setViewportSize({ width: 390, height: 844 })
    await page.getByRole('button', { name: 'Ask the research AI' }).click()
    await page.getByRole('dialog', { name: 'AI Research' }).waitFor()
    await scan(page, 'AI dialog open (compact)')
    await page.keyboard.press('Escape')

    await page.getByRole('button', { name: 'Show watchlists' }).click()
    await page.getByRole('dialog', { name: 'Watchlists' }).waitFor()
    await scan(page, 'mobile drawer open')
    await page.keyboard.press('Escape')

    await page.getByRole('button', { name: 'Search', exact: true }).click()
    await page.getByRole('dialog', { name: 'Search markets' }).waitFor()
    await scan(page, 'compact search open')
  })
})
