import { test, expect } from './runtime'
import type { Page } from './runtime'

const origin = 'https://127.0.0.1:10043'
const privateMarker = 'synthetic browser-only private input ' + 'x'.repeat(20)
interface Span {
  kind: string
  name: string
  request_id: string | null
  trace_id: string
  release_id: string
  attributes: Record<string, unknown>
}
interface Snapshot { traces: Span[]; alerts: unknown; costs: unknown; rehearsal: boolean; external_model_calls: number }

async function signIn(page: Page) {
  await page.goto(`${origin}/auth`)
  await page.getByRole('link', { name: /Sign in|Start local rehearsal/, exact: true }).click()
  await expect(page.getByRole('heading', { name: 'You are signed in' })).toBeVisible()
}
async function freshReceipt(page: Page) {
  const pending = page.waitForResponse((response) => response.url() === `${origin}/api/me` && response.status() === 200)
  await page.goto(`${origin}/auth`)
  const response = await pending
  await expect(page.getByRole('heading', { name: 'You are signed in' })).toBeVisible()
  const headers = response.headers()
  expect(headers['x-opspilot-telemetry-receipt']).toMatch(/^[a-f0-9]{64}$/)
  return {
    requestId: headers['x-opspilot-request-id']!, traceId: headers['x-opspilot-trace-id']!,
    releaseId: headers['x-opspilot-release-id']!,
  }
}
async function snapshot(page: Page): Promise<Snapshot> {
  const result = await page.request.get(`${origin}/__lab/snapshot`)
  expect(result.status()).toBe(200)
  return await result.json() as Snapshot
}
function telemetryUrl(value: string, event: string): boolean {
  const url = new URL(value)
  return url.origin === origin && url.pathname === '/api/telemetry/browser' && url.searchParams.get('event') === event
}

// This throws in the real browser, not a synthetic ErrorEvent or mocked intake.
async function realException(page: Page) {
  const pending = page.waitForResponse((response) => telemetryUrl(response.url(), 'browser_exception'))
  await page.evaluate((marker) => { window.setTimeout(() => { throw new Error(marker) }, 0) }, privateMarker)
  const response = await pending
  expect(response.status()).toBe(202)
  const request = response.request(), url = new URL(request.url())
  expect(request.method()).toBe('POST')
  expect(request.postData()).toBeNull()
  expect([...url.searchParams.keys()]).toEqual(['event', 'receipt'])
  expect(url.searchParams.get('receipt')).toMatch(/^[a-f0-9]{64}$/)
  expect(url.href).not.toContain(privateMarker)
}

test('actual browser exceptions correlate through one-use receipts without exporting private error text', async ({ page }) => {
  await signIn(page)
  const contexts = []
  for (let index = 0; index < 2; index += 1) {
    contexts.push(await freshReceipt(page))
    await realException(page)
  }
  const data = await snapshot(page)
  expect(data.rehearsal).toBe(true)
  expect(data.external_model_calls).toBe(0)
  for (const context of contexts) {
    const span = data.traces.find((item) => item.kind === 'browser' && item.name === 'browser.exception' && item.request_id === context.requestId)
    expect(span).toBeDefined()
    expect(span?.trace_id).not.toBe(context.traceId)
    expect(span?.release_id).toBe(context.releaseId)
    expect(span?.attributes.association).toBe('recent_request')
    expect(span?.attributes.linked_trace_id).toBe(context.traceId)
    expect(data.traces.some((item) => item.kind === 'http' && item.trace_id === context.traceId)).toBe(true)
  }
  expect(JSON.stringify(data)).not.toContain(privateMarker)
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0])
  console.log('Real browser exception intake: fixed enum + one-use receipt, linked request/trace/release, no private exception text or browser storage. Rehearsal only; global error association is recent-request context, not causality.')
})

test('actual unhandled rejection is classified and telemetry delivery failure does not break the workbench', async ({ page }) => {
  await signIn(page)
  const context = await freshReceipt(page)
  const rejected = page.waitForResponse((response) => telemetryUrl(response.url(), 'unhandled_rejection'))
  await page.evaluate((marker) => { void Promise.reject(new Error(marker)) }, privateMarker)
  expect((await rejected).status()).toBe(202)
  const data = await snapshot(page)
  expect(data.traces.some((item) => item.name === 'browser.unhandled_rejection' && item.request_id === context.requestId)).toBe(true)
  expect(JSON.stringify(data)).not.toContain(privateMarker)

  await freshReceipt(page)
  let deniedDeliveries = 0
  await page.route('**/api/telemetry/browser?*', async (route) => { deniedDeliveries += 1; await route.abort('failed') })
  await page.evaluate((marker) => { window.setTimeout(() => { throw new Error(marker) }, 0) }, privateMarker)
  await expect.poll(() => deniedDeliveries).toBe(1)
  await page.goto(`${origin}/workbench`)
  await expect(page.getByText('Your session is active', { exact: true })).toBeVisible()
  await page.getByRole('textbox', { name: 'Order ID', exact: true }).fill('syn-order-000101')
  await page.getByRole('textbox', { name: 'Policy question', exact: true }).fill('delivery delay promised_at follow-up hours escalation')
  await page.getByRole('button', { name: 'Find evidence', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Order evidence ready', exact: true })).toBeVisible()
  expect(deniedDeliveries).toBe(1)
  await page.unroute('**/api/telemetry/browser?*')
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0])
  console.log('Real promise rejection recorded as fixed code; a locally aborted diagnostic delivery neither retried nor blocked authenticated evidence lookup. No external error platform or production alert delivery is claimed.')
})
