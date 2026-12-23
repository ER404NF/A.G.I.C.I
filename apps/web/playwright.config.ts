import { defineConfig, devices } from '@playwright/test'

// M1.26.1: "At least Chromium in CI/local mandatory" — Firefox/WebKit
// optional locally, not configured here to keep the zero-budget CI
// runtime small (M1.28.1).
// The critical chart tests of M5.183: the canvas on screen, the keyboard, the canvas following its
// container, and the browser's own Back. (Touch gestures are sent through the Chromium protocol and skip
// themselves in the other engines.)
const CRITICAL_CHART_TESTS =
  /search finds a seeded instrument|backfilled crypto instrument draws real candles|arrow keys read bars aloud|canvas follows its container|browser Back returns to the previous instrument/

// E2E_BASE_URL points the suite at a server you already run, for example one with its own test database.
const BASE_URL = process.env.E2E_BASE_URL ?? 'http://127.0.0.1:5173'

export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  reporter: 'html',
  use: {
    baseURL: BASE_URL,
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
            testMatch: /(instruments|chart)\.spec\.ts/,
            grep: CRITICAL_CHART_TESTS,
          },
          {
            name: 'webkit',
            use: { ...devices['Desktop Safari'] },
            testMatch: /(instruments|chart)\.spec\.ts/,
            grep: CRITICAL_CHART_TESTS,
          },
        ]
      : []),
  ],
  webServer: {
    command: 'pnpm dev',
    url: BASE_URL,
    reuseExistingServer: !process.env.CI || process.env.E2E_BASE_URL !== undefined,
  },
})
