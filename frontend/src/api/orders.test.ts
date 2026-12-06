import { beforeEach, describe, expect, it, vi } from 'vitest'
import { EXAMPLE_ORDER_ID, fetchOrder } from './orders'
import type { OrderResponse } from './orders'
import { sampleOrderResponse } from '../test-fixtures/orders'

function changedOrder(body: OrderResponse, change: Record<string, unknown>): unknown {
  const order = { ...body.order, ...change }
  return { ...body, order, evidence: [{ ...body.evidence[0], facts: { ...order } }] }
}

describe('order API boundary', () => {
  const mockFetch = vi.fn<typeof fetch>()

  beforeEach(() => {
    mockFetch.mockReset()
    vi.stubGlobal('fetch', mockFetch)
  })

  it('accepts matching facts and citations with no client authority fields or credentials', async () => {
    const response = sampleOrderResponse()
    mockFetch.mockResolvedValue(Response.json(response))
    const signal = new AbortController().signal
    await expect(fetchOrder(EXAMPLE_ORDER_ID, signal)).resolves.toEqual(response)
    expect(mockFetch).toHaveBeenCalledExactlyOnceWith('/api/orders/syn-order-000035', {
      headers: { Accept: 'application/json' }, signal, cache: 'no-store', credentials: 'omit',
    })
  })

  it.each(['', '../syn-order-000035', 'syn-order-000035?org_id=syn-org-b', 'syn-order-１２３４５６'])('rejects invalid input before fetching: %s', async (id) => {
    await expect(fetchOrder(id, new AbortController().signal)).rejects.toMatchObject({ kind: 'invalid' })
    expect(mockFetch).not.toHaveBeenCalled()
  })

  it.each([
    [400, 'invalid'], [403, 'access'], [404, 'unavailable'], [503, 'answer'], [500, 'network'],
  ])('maps HTTP %s to a safe local error', async (status, kind) => {
    mockFetch.mockResolvedValue(Response.json({ message: 'unsafe internal details' }, { status: Number(status) }))
    await expect(fetchOrder(EXAMPLE_ORDER_ID, new AbortController().signal)).rejects.toMatchObject({ kind })
  })

  const mutations: [string, (body: OrderResponse) => unknown][] = [
    ['unknown envelope field', (body) => ({ ...body, org_id: 'syn-org-b' })],
    ['missing envelope', () => ({})],
    ['real model', (body) => ({ ...body, model: 'live' })],
    ['wrong identity mode', (body) => ({ ...body, identity_mode: 'production' })],
    ['non-synthetic data', (body) => ({ ...body, synthetic: false })],
    ['wrong scope', (body) => ({ ...body, scope: 'production' })],
    ['wrong cutoff', (body) => ({ ...body, as_of: '2026-11-01T00:00:00Z' })],
    ['wrong dataset', (body) => ({ ...body, dataset_version: 'another-dataset' })],
    ['invalid request ID', (body) => ({ ...body, request_id: 'client-request' })],
    ['different requested record', (body) => changedOrder(body, { order_id: 'syn-order-000001' })],
    ['additional facts field', (body) => changedOrder(body, { owner_actor_id: 'syn-actor-a-01' })],
    ['array status', (body) => changedOrder(body, { status: ['pending'] })],
    ['numeric amount', (body) => changedOrder(body, { amount: 1303.07 })],
    ['excessive amount', (body) => changedOrder(body, { amount: '100000.00' })],
    ['currency mismatch', (body) => changedOrder(body, { currency: 'SGD' })],
    ['invalid calendar timestamp', (body) => changedOrder(body, { created_at: '2026-09-31T01:35:16Z' })],
    ['creation outside window', (body) => changedOrder(body, { created_at: '2026-08-31T01:35:16Z' })],
    ['promise before creation', (body) => changedOrder(body, { promised_at: body.order.created_at })],
    ['promise beyond seven days', (body) => changedOrder(body, { promised_at: '2026-09-22T01:35:16Z' })],
    ['missing terminal timestamp', (body) => changedOrder(body, { status: 'delivered' })],
    ['unexpected terminal timestamp', (body) => changedOrder(body, { delivered_at: body.order.promised_at })],
    ['no evidence', (body) => ({ ...body, evidence: [] })],
    ['duplicate evidence', (body) => ({ ...body, evidence: [body.evidence[0], body.evidence[0]] })],
    ['different evidence facts', (body) => ({ ...body, evidence: [{ ...body.evidence[0], facts: { ...body.order, amount: '0.00' } }] })],
    ['different evidence record', (body) => ({ ...body, evidence: [{ ...body.evidence[0], record_id: 'syn-order-000001' }] })],
    ['different evidence ID', (body) => ({ ...body, evidence: [{ ...body.evidence[0], evidence_id: 'unrelated' }] })],
    ['policy evidence claim', (body) => ({ ...body, evidence: [{ ...body.evidence[0], source: 'policy' }] })],
    ['invalid source hash', (body) => ({ ...body, evidence: [{ ...body.evidence[0], source_sha256: 'sha256:short' }] })],
    ['different evidence cutoff', (body) => ({ ...body, evidence: [{ ...body.evidence[0], as_of: '2026-10-02T00:00:00Z' }] })],
    ['different evidence dataset', (body) => ({ ...body, evidence: [{ ...body.evidence[0], dataset_version: 'unknown' }] })],
    ['missing citation', (body) => ({ ...body, answer: { ...body.answer, evidence_ids: [] } })],
    ['unbound citation', (body) => ({ ...body, answer: { ...body.answer, evidence_ids: ['order:syn-order-000001'] } })],
    ['blank answer', (body) => ({ ...body, answer: { ...body.answer, text: '   ' } })],
    ['unbounded answer', (body) => ({ ...body, answer: { ...body.answer, text: 'x'.repeat(4097) } })],
  ]

  it.each(mutations)('rejects a successful-looking response with %s', async (_label, mutate) => {
    mockFetch.mockResolvedValue(Response.json(mutate(sampleOrderResponse())))
    await expect(fetchOrder(EXAMPLE_ORDER_ID, new AbortController().signal)).rejects.toMatchObject({ kind: 'malformed' })
  })

  it('rejects an HTML fallback', async () => {
    mockFetch.mockResolvedValue(new Response('<html>Frontend fallback</html>'))
    await expect(fetchOrder(EXAMPLE_ORDER_ID, new AbortController().signal)).rejects.toMatchObject({ kind: 'malformed' })
  })

  it('requires 200 rather than treating another 2xx as the agreed contract', async () => {
    mockFetch.mockResolvedValue(Response.json(sampleOrderResponse(), { status: 201 }))
    await expect(fetchOrder(EXAMPLE_ORDER_ID, new AbortController().signal)).rejects.toMatchObject({ kind: 'malformed' })
  })
})
