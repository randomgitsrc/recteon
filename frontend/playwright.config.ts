import { defineConfig, devices } from '@playwright/test'

const BASE_URL = process.env.BASE_URL || 'http://127.0.0.1:8888'
const CDP_ENDPOINT = process.env.CDP_ENDPOINT || undefined
const CHROMIUM_EXECUTABLE_PATH = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || undefined

export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 1,
  workers: process.env.CI ? 1 : undefined,
  reporter: [['list'], ['html', { open: 'never' }]],
  timeout: 60000,
  use: {
    // E2E always targets an isolated debug/ephemeral backend injected via BASE_URL
    // (never Vite dev server :5173 which proxies /api to production :8080).
    baseURL: BASE_URL,
    headless: true,
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
    actionTimeout: 30000,
    navigationTimeout: 30000,
    launchOptions: CHROMIUM_EXECUTABLE_PATH
      ? { executablePath: CHROMIUM_EXECUTABLE_PATH }
      : undefined,
  },
  projects: [
    {
      name: 'chromium',
      use: {
        ...devices['Desktop Chrome'],
        cdpEndpoint: CDP_ENDPOINT,
      },
    },
    {
      name: 'Mobile Chrome',
      use: {
        ...devices['Pixel 5'],
        cdpEndpoint: CDP_ENDPOINT,
        actionTimeout: 45000,
        navigationTimeout: 45000,
      },
      retries: process.env.CI ? 3 : 2,
    },
  ],
  // Backend lifecycle is managed by scripts/run-e2e-tests.sh (both locally and in CI)
  // using an isolated temporary data directory and a clean port.
})
