import { defineConfig, devices } from '@playwright/test'

const output = process.env.OPSPILOT_N23_OUTPUT ?? `qa/n23-observability-browser-${Date.now()}`
if (!/^qa\/n23-observability-[a-zA-Z0-9_-]+$/.test(output)) throw new Error('Invalid owned rehearsal output')

export default defineConfig({
  testDir: '../tests/e2e',
  testMatch: 'observability*-real.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  outputDir: '../qa/n23-browser-results',
  reporter: [['list']],
  use: {
    ...devices['Desktop Chrome'],
    baseURL: 'https://127.0.0.1:10043',
    ignoreHTTPSErrors: true,
    trace: 'off',
    screenshot: 'off',
    video: 'off',
    serviceWorkers: 'block',
  },
  webServer: {
    command: `bash scripts/observability-lab.sh --skip-build --port 10043 --output ${output}`,
    cwd: '..',
    url: 'https://127.0.0.1:10043/api/health',
    ignoreHTTPSErrors: true,
    reuseExistingServer: false,
    gracefulShutdown: { signal: 'SIGTERM', timeout: 20_000 },
    stdout: 'pipe',
    timeout: 180_000,
  },
})
