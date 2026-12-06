import { defineConfig, devices } from '@playwright/test'

// Separate owned ports preserve any workbench the owner already has open.
export default defineConfig({
  testDir: '../tests/e2e',
  testMatch: 'answers-real.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 40_000,
  expect: { timeout: 8_000 },
  outputDir: '../qa/n14-browser-results',
  reporter: [['list']],
  use: {
    ...devices['Desktop Chrome'],
    baseURL: 'https://127.0.0.1:9543',
    ignoreHTTPSErrors: true,
    trace: 'off',
    screenshot: 'off',
    video: 'off',
    serviceWorkers: 'block',
  },
  webServer: [
    { command: 'bash scripts/workbench-lab.sh --skip-build --port 9543 --actor service', cwd: '..', url: 'https://127.0.0.1:9543/api/health', ignoreHTTPSErrors: true, reuseExistingServer: false, gracefulShutdown: { signal: 'SIGTERM', timeout: 15_000 }, stdout: 'pipe', timeout: 120_000 },
    { command: 'bash scripts/workbench-lab.sh --skip-build --port 9544 --actor analyst', cwd: '..', url: 'https://127.0.0.1:9544/api/health', ignoreHTTPSErrors: true, reuseExistingServer: false, gracefulShutdown: { signal: 'SIGTERM', timeout: 15_000 }, stdout: 'pipe', timeout: 120_000 },
  ],
})
