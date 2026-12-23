import { expect, test, type Page } from '@playwright/test'

// M1.26.1 E2E scenarios 2-9 against a REAL running backend (API + worker +
// PostgreSQL) reached through Vite's `/api/v1` proxy. They need an owner
// account, so they only run when E2E_OWNER_EMAIL / E2E_OWNER_PASSWORD are
// set (integration.yml sets them; locally export them with the API and
// worker running). Scenario 1 (unauthenticated redirect) needs no backend
// and lives in auth-redirect.spec.ts.
//
// The backend must run with the development cookie configuration
// (SESSION_COOKIE_NAME=trading_session_dev, SESSION_COOKIE_SECURE=false)
// because the suite talks plain HTTP (M1.8.5's development exception).
const email = process.env.E2E_OWNER_EMAIL
const password = process.env.E2E_OWNER_PASSWORD
const sessionCookie = process.env.E2E_SESSION_COOKIE ?? 'trading_session_dev'

test.skip(!email || !password, 'needs a running backend and E2E_OWNER_EMAIL/E2E_OWNER_PASSWORD')

async function signOut(page: Page): Promise<void> {
  await page.getByRole('button', { name: 'Open profile menu' }).click()
  await page.getByRole('menuitem', { name: 'Sign out' }).click()
}

// Asked from inside the page, so the browser's own cookie rules apply. `page.request` is Playwright's
// separate HTTP client: it never sends a Secure cookie over plain http, so with the production cookie
// configuration it would answer 401 for a perfectly good session (and 'refused' would pass for nothing).
async function meFromBrowser(page: Page): Promise<{ status: number; email?: string }> {
  return page.evaluate(async () => {
    const response = await fetch('/api/v1/auth/me', { credentials: 'same-origin' })
    const body = response.ok ? ((await response.json()) as { email?: string }) : {}
    return { status: response.status, email: body.email }
  })
}

async function signIn(page: Page): Promise<void> {
  await page.goto('/login')
  await page.getByLabel('Username').fill(email!)
  await page.getByLabel('Password', { exact: true }).fill(password!)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app$/)
}

test('2: an invalid login shows a generic failure and stays on /login', async ({ page }) => {
  await page.goto('/login')
  await page.getByLabel('Username').fill(email!)
  await page.getByLabel('Password', { exact: true }).fill('definitely-not-the-password')
  await page.getByRole('button', { name: 'Sign in' }).click()

  await expect(page.getByRole('alert')).toHaveText('The username or password is incorrect.')
  await expect(page).toHaveURL(/\/login(\?.*)?$/)
})

test('3: a valid owner login reaches /app', async ({ page }) => {
  await signIn(page)
  await expect(
    page.getByRole('heading', { name: /^(Search markets|Your workspace)$/, level: 1 }),
  ).toBeVisible()
})

test('4: /api/v1/auth/me works through the UI session, including after a reload', async ({
  page,
}) => {
  await signIn(page)

  const me = await meFromBrowser(page)
  expect(me.status).toBe(200)
  expect(me.email).toBe(email)

  await page.reload()
  await expect(page).toHaveURL(/\/app$/)
  await expect(
    page.getByRole('heading', { name: /^(Search markets|Your workspace)$/, level: 1 }),
  ).toBeVisible()
})

test('5: the session cookie is HttpOnly + SameSite=Strict and invisible to page JavaScript', async ({
  page,
  context,
}) => {
  await signIn(page)

  const visibleToScript = await page.evaluate(() => document.cookie)
  expect(visibleToScript).not.toContain(sessionCookie)
  expect(visibleToScript).toContain('trading_csrf=') // the CSRF value is meant to be readable

  const cookies = await context.cookies()
  const session = cookies.find((c) => c.name === sessionCookie)
  expect(session).toBeDefined()
  expect(session?.httpOnly).toBe(true)
  expect(session?.sameSite).toBe('Strict')
  expect(session?.path).toBe('/')

  if (sessionCookie.startsWith('__Host-')) {
    // The production configuration (M1.8.5): a browser only keeps a __Host- cookie that is Secure,
    // host-only and Path=/. Run with E2E_SESSION_COOKIE=__Host-trading_session against an API started
    // with SESSION_COOKIE_NAME=__Host-trading_session and SESSION_COOKIE_SECURE=true.
    expect(session?.secure).toBe(true)
    expect(session?.domain).not.toMatch(/^\./)
  }
})

test('6-7: submitting the self-test job shows it succeeded (worker round trip)', async ({
  page,
}) => {
  await signIn(page)
  await page.goto('/dev/system')

  await page.getByRole('button', { name: 'Run self-test job' }).click()

  await expect(page.getByTestId('job-status')).toHaveText('Job status: succeeded', {
    timeout: 20_000,
  })
  await expect(page.getByTestId('job-result')).toContainText('"echo": "hello-worker"')
})

test('8: logout invalidates the session', async ({ page }) => {
  await signIn(page)
  const staleCookie = (await page.context().cookies()).find((c) => c.name === sessionCookie)!

  await signOut(page)
  await expect(page).toHaveURL(/\/login(\?.*)?$/)

  expect((await meFromBrowser(page)).status).toBe(401)

  // Replaying the old cookie must not work either: the row is revoked server-side.
  await page.context().addCookies([staleCookie])
  expect((await meFromBrowser(page)).status).toBe(401)
})

test('9: back navigation after logout cannot regain authenticated access', async ({ page }) => {
  await signIn(page)
  await signOut(page)
  await expect(page).toHaveURL(/\/login(\?.*)?$/)

  await page.goBack()
  // Whatever page the history lands on, /app is guarded and the API refuses.
  await page.goto('/app')
  await expect(page).toHaveURL(/\/login(\?.*)?$/)
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible()
  expect((await meFromBrowser(page)).status).toBe(401)
})

test('WebSocket: the authenticated system channel says hello with a protocol version', async ({
  page,
}) => {
  await signIn(page)
  await page.goto('/dev/system')

  await expect(page.getByTestId('ws-hello')).toContainText('Connected — protocol v1', {
    timeout: 10_000,
  })
})

test('login returns to the originally requested protected route (M2.9)', async ({ page }) => {
  await page.goto('/app/news')
  await expect(page).toHaveURL(/\/login\?returnTo=%2Fapp%2Fnews$/)
  await page.getByLabel('Username').fill(email!)
  await page.getByLabel('Password', { exact: true }).fill(password!)
  await page.getByRole('button', { name: 'Sign in' }).click()

  await expect(page).toHaveURL(/\/app\/news$/)
  await expect(page.getByRole('heading', { name: 'News', exact: true })).toBeVisible()
  await expect(page).toHaveTitle(/^News — /)
})

test('an unsafe returnTo is ignored: login lands on /app', async ({ page, baseURL }) => {
  await page.goto('/login?returnTo=https%3A%2F%2Fevil.example')
  await page.getByLabel('Username').fill(email!)
  await page.getByLabel('Password', { exact: true }).fill(password!)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(new URL('/app', baseURL).href)
})
