import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: '../tests/e2e', testMatch: 'tickets-real.spec.ts', fullyParallel: false,
  workers: 1, retries: 0, timeout: 45_000, expect: { timeout: 10_000 },
  outputDir: '../qa/n16-browser-results', reporter: [['list']],
  use: { ...devices['Desktop Chrome'], baseURL: 'https://127.0.0.1:9643', ignoreHTTPSErrors: true, trace: 'off', screenshot: 'off', video: 'off', serviceWorkers: 'block' },
  webServer: [{ command: 'bash scripts/workbench-lab.sh --skip-build --worker --port 9643 --actor service', cwd: '..', url: 'https://127.0.0.1:9643/api/health', ignoreHTTPSErrors: true, reuseExistingServer: false, gracefulShutdown: { signal: 'SIGTERM', timeout: 15_000 }, stdout: 'pipe', timeout: 120_000 }],
})
