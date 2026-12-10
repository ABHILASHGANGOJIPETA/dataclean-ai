import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: './e2e',
  workers: 1,
  timeout: 120000,
  use: {
    ...devices['Desktop Chrome'],
    channel: 'chrome',
    baseURL: process.env.DATACLEAN_BROWSER_URL ?? 'http://127.0.0.1:18731',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
})
