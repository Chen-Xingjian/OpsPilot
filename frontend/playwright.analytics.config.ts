import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: '../tests/e2e', testMatch: 'analytics-real.spec.ts', fullyParallel: false,
  workers: 1, retries: 0, timeout: 45_000, expect: { timeout: 10_000 },
  outputDir: '../qa/n17-browser-results', reporter: [['list']],
  use: { ...devices['Desktop Chrome'], baseURL: 'https://127.0.0.1:9743', ignoreHTTPSErrors: true, trace: 'off', screenshot: 'off', video: 'off', serviceWorkers: 'block' },
  webServer: [9743, 9744].map((port) => ({ command: `bash scripts/analytics-lab.sh --skip-build --port ${port} --actor ${port === 9743 ? 'analyst' : 'service'}`, cwd: '..', url: `https://127.0.0.1:${port}/api/health`, ignoreHTTPSErrors: true, reuseExistingServer: false, gracefulShutdown: { signal: 'SIGTERM', timeout: 15_000 }, stdout: 'pipe' as const, timeout: 120_000 })),
})
