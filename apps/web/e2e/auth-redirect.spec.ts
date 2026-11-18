import { expect, test } from '@playwright/test'

// M1.26.1 E2E scenario 1: "unauthenticated `/app` redirects to
// `/login`." Genuinely runnable today — this is pure client-side
// routing, no backend/session required. The other 8 required E2E
// scenarios all need a real login/session service (M1.8.1, blocked
// on Docker/PostgreSQL) and stay unbuilt until it exists.
test('unauthenticated visitor to /app is redirected to /login', async ({ page }) => {
  await page.goto('/app')
  await expect(page).toHaveURL(/\/login\?returnTo=%2Fapp$/)
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible()
})
