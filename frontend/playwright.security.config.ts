import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: '../tests/e2e',
  testMatch: 'security-real.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 45_000,
  expect: { timeout: 10_000 },
  outputDir: '../qa/n19-browser-results',
  reporter: [['list']],
  use: {
    ...devices['Desktop Chrome'],
    baseURL: 'https://127.0.0.1:9943',
    ignoreHTTPSErrors: true,
    trace: 'off',
    screenshot: 'off',
    video: 'off',
    serviceWorkers: 'block',
  },
  webServer: [9943, 9944].map((port) => ({
    command: `bash scripts/workbench-lab.sh --skip-build --port ${port} --actor service ${port === 9943 ? '--worker --analytics' : ''}`,
    cwd: '..',
    url: `https://127.0.0.1:${port}/api/health`,
    ignoreHTTPSErrors: true,
    reuseExistingServer: false,
    gracefulShutdown: { signal: 'SIGTERM', timeout: 15_000 },
    stdout: 'pipe' as const,
    timeout: 120_000,
  })),
})
