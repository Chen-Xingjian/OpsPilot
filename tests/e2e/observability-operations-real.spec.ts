import { test, expect } from './runtime'
import type { Page } from './runtime'

const origin = 'https://127.0.0.1:10043'
const marker = 'Why is my delivery delayed? '.repeat(3).trim()
interface Span {
  kind: string; name: string; status: string; error_code: string | null
  trace_id: string; request_id: string | null; run_id: string | null; release_id: string
  attributes: Record<string, unknown>
}
interface Snapshot {
  traces: Span[]
  alerts: { incidents: { kind: string; state: string; delivery_pending: boolean }[]; receipts: { notification: { state: string; rule: string; delivery_scope: string } }[] }
  costs: { model: Record<string, unknown>; infrastructure: { cost_usd: null }; total_cost_usd: null }
  release_id: string; external_model_calls: number; worker_executions: number
}
async function snapshot(page: Page): Promise<Snapshot> {
  return await (await page.request.get(`${origin}/__lab/snapshot`)).json() as Snapshot
}
async function post(page: Page, path: string) {
  return page.evaluate(async (url) => {
    const response = await fetch(url, { method: 'POST' })
    return { status: response.status, body: await response.json(), trace: response.headers.get('x-opspilot-trace-id'), request: response.headers.get('x-opspilot-request-id') }
  }, path)
}
async function answer(page: Page) {
  return page.evaluate(async (privateInput) => {
    const identity = await (await fetch('/api/me')).json()
    const query = new URLSearchParams({ q: privateInput, include_draft: 'true' })
    const response = await fetch(`/api/orders/syn-order-000101/answer?${query}`, { method: 'POST', headers: { 'x-csrf-token': identity.csrf_token } })
    const result = await response.json()
    return { status: response.status, draft: result.model_draft.status, template: result.template.text.length > 0, trace: response.headers.get('x-opspilot-trace-id'), request: response.headers.get('x-opspilot-request-id') }
  }, marker)
}

test('actual backend and model deadlines trigger local alerts, recover with fresh evidence, and correlate a separate durable worker', async ({ page }) => {
  await page.goto(`${origin}/auth`)
  await page.getByRole('link', { name: /Sign in|Start local rehearsal/, exact: true }).click()
  await expect(page.getByRole('heading', { name: 'You are signed in' })).toBeVisible()
  const failures = []
  for (let index = 0; index < 2; index += 1) {
    const result = await post(page, '/api/__lab/backend-timeout')
    expect(result.status).toBe(504)
    failures.push(result)
  }
  for (let index = 0; index < 2; index += 1) {
    const result = await answer(page)
    expect(result.status).toBe(200)
    expect(result.draft).toBe('timeout')
    expect(result.template).toBe(true)
    failures.push(result)
  }
  await expect.poll(async () => (await snapshot(page)).alerts.incidents.filter((item) => ['http', 'model'].includes(item.kind) && item.state === 'firing' && !item.delivery_pending).length).toBe(2)
  let data = await snapshot(page)
  for (const failure of failures) {
    expect(data.traces.some((span) => span.trace_id === failure.trace && span.request_id === failure.request && span.release_id === data.release_id)).toBe(true)
  }
  expect(data.traces.filter((span) => span.kind === 'model' && span.error_code === 'model_timeout').length).toBe(2)
  expect(data.alerts.receipts.some((item) => item.notification.rule === 'http_failures' && item.notification.delivery_scope === 'local_receiver_only')).toBe(true)
  expect(data.alerts.receipts.some((item) => item.notification.rule === 'model_failures')).toBe(true)

  await post(page, '/api/__lab/backend-recover')
  const recovered = await post(page, '/api/__lab/backend-timeout')
  expect(recovered.status).toBe(200)
  expect((await post(page, `/api/__lab/recover?kind=http&trace_id=${recovered.trace}`)).body.verified_recovery).toBe(true)
  await post(page, '/api/__lab/model-recover')
  const model = await answer(page)
  expect(model.draft).toBe('generated')
  expect((await post(page, `/api/__lab/recover?kind=model&trace_id=${model.trace}`)).body.verified_recovery).toBe(true)

  const run = await page.evaluate(async () => {
    const identity = await (await fetch('/api/me')).json()
    const query = new URLSearchParams({ order_id: 'syn-order-000101', q: 'Why is my delivery delayed?', request_key: 'n23-actual-worker' })
    const response = await fetch(`/api/agent/runs?${query}`, { method: 'POST', headers: { 'x-csrf-token': identity.csrf_token } })
    return { code: response.status, runId: (await response.json()).run_id, trace: response.headers.get('x-opspilot-trace-id') }
  })
  expect(run.code).toBe(202)
  expect(run.runId).toMatch(/^run-[a-f0-9]{32}$/)
  expect((await post(page, '/api/__lab/worker-once')).body.processed).toBe(true)
  const status = await (await page.request.get(`${origin}/api/agent/runs/${run.runId}`)).json()
  expect(status.status).toBe('waiting_confirmation')
  data = await snapshot(page)
  const enqueued = data.traces.find((span) => span.name === 'agent.enqueue' && span.run_id === run.runId)
  const executed = data.traces.find((span) => span.name === 'agent.run' && span.run_id === run.runId)
  expect(enqueued?.trace_id).toBe(run.trace)
  expect(executed).toBeDefined()
  expect(executed?.trace_id).not.toBe(run.trace)
  expect(executed?.release_id).toBe(data.release_id)
  expect(data.traces.some((span) => span.kind === 'tool' && span.run_id === run.runId)).toBe(true)
  expect(data.worker_executions).toBe(1)
  expect(data.alerts.incidents.filter((item) => ['http', 'model'].includes(item.kind)).every((item) => item.state === 'recovered')).toBe(true)
  expect(data.costs.model.provider_attempts_observed).toBe(0)
  expect(data.costs.model.rehearsal_attempts_observed).toBe(3)
  expect(data.costs.model.cost_usd).toBeNull()
  expect(data.costs.model.reported_input_tokens).toBeNull()
  expect(data.costs.infrastructure.cost_usd).toBeNull()
  expect(data.costs.total_cost_usd).toBeNull()
  expect(data.external_model_calls).toBe(0)
  expect(JSON.stringify(data)).not.toContain(marker)
  console.log('Actual local backend deadlines and synthetic model deadlines produced correlated records and local alert receipts; recovery required fresh successful operations. A separate worker shares the durable run ID, not a forged cross-process parent. Cloud/model costs remain null; no provider call or confirmed business action occurred.')
})
