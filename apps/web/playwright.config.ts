import { defineConfig, devices } from '@playwright/test'

// M1.26.1: "At least Chromium in CI/local mandatory" — Firefox/WebKit
// optional locally, not configured here to keep the zero-budget CI
// runtime small (M1.28.1).
export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  reporter: 'html',
  use: {
    baseURL: 'http://127.0.0.1:5173',
    trace: 'on-first-retry',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
    // M5.238 "cross-browser critical tests": with CROSS_BROWSER=1 the other two engines run only the tests
    // that put the real chart canvas on screen (a seeded instrument opens with its canvas; stored bars
    // draw real candles with their named source). Opt-in so the default run needs only Chromium; install
    // the engines with `pnpm exec playwright install firefox webkit`.
    ...(process.env.CROSS_BROWSER === '1'
      ? [
          {
            name: 'firefox',
            use: { ...devices['Desktop Firefox'] },
            testMatch: /instruments\.spec\.ts/,
            grep: /search finds a seeded instrument|backfilled crypto instrument draws real candles/,
          },
          {
            name: 'webkit',
            use: { ...devices['Desktop Safari'] },
            testMatch: /instruments\.spec\.ts/,
            grep: /search finds a seeded instrument|backfilled crypto instrument draws real candles/,
          },
        ]
      : []),
  ],
  webServer: {
    command: 'pnpm dev',
    url: 'http://127.0.0.1:5173',
    reuseExistingServer: !process.env.CI,
  },
})
