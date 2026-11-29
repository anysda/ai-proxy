import { defineConfig } from '@playwright/test'
import { ORIGIN, PASSWORD, PORT } from './tests/e2e/constants'

export default defineConfig({
  testDir: './tests/e2e',
  outputDir: 'test-results',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 30_000,
  expect: { timeout: 7_000 },
  reporter: [['list']],
  // Clipboard grants differ by engine; the copy action itself is tested everywhere.
  projects: [
    { name: 'chromium', use: { browserName: 'chromium' } },
    { name: 'firefox', use: { browserName: 'firefox', permissions: [] } },
    { name: 'webkit', use: { browserName: 'webkit', permissions: ['clipboard-read'] } }
  ],
  use: {
    baseURL: ORIGIN,
    viewport: { width: 1280, height: 800 },
    permissions: ['clipboard-read', 'clipboard-write'],
    trace: 'off',
    screenshot: 'off'
  },
  webServer: {
    command: 'node tests/stub/server.mjs',
    url: `${ORIGIN}/api/session`,
    reuseExistingServer: false,
    timeout: 240_000,
    env: { PORT: String(PORT), STUB_PASSWORD: PASSWORD }
  }
})
