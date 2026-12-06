import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: '../tests/e2e',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 30_000,
  expect: { timeout: 8_000 },
  outputDir: '../qa/n11-browser-results',
  reporter: [['list']],
  use: {
    ...devices['Desktop Chrome'],
    baseURL: 'https://127.0.0.1:8443',
    ignoreHTTPSErrors: true,
    trace: 'off',
    screenshot: 'off',
    video: 'off',
    serviceWorkers: 'block',
  },
  webServer: [
    {
      command: 'bash scripts/workbench-lab.sh --skip-build --port 8443 --actor service',
      cwd: '..',
      url: 'https://127.0.0.1:8443/api/health',
      ignoreHTTPSErrors: true,
      reuseExistingServer: false,
      gracefulShutdown: { signal: 'SIGTERM', timeout: 15_000 },
      stdout: 'pipe',
      timeout: 120_000,
    },
    {
      command: 'bash scripts/workbench-lab.sh --skip-build --port 8444 --actor analyst',
      cwd: '..',
      url: 'https://127.0.0.1:8444/api/health',
      ignoreHTTPSErrors: true,
      reuseExistingServer: false,
      gracefulShutdown: { signal: 'SIGTERM', timeout: 15_000 },
      stdout: 'pipe',
      timeout: 120_000,
    },
  ],
})
