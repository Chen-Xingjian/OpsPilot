import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchEvidence } from './api'
import { sampleEvidence, viewer } from './test-fixtures'
import type { EvidenceResponse } from './api'

describe('authenticated evidence contract', () => {
  const mockFetch = vi.fn<typeof fetch>()
  const call = (id = 'syn-order-000035', query = 'delivery delay') => fetchEvidence(id, query, viewer, new AbortController().signal)
  beforeEach(() => { mockFetch.mockReset(); vi.stubGlobal('fetch', mockFetch) })

  it('requests atomic evidence with a session and no browser identity or region parameters', async () => {
    mockFetch.mockResolvedValue(Response.json(sampleEvidence()))
    await expect(call()).resolves.toEqual(sampleEvidence())
    expect(mockFetch).toHaveBeenCalledExactlyOnceWith('/api/orders/syn-order-000035/evidence?q=delivery+delay&limit=5', expect.objectContaining({
      credentials: 'same-origin', cache: 'no-store', redirect: 'error', headers: { Accept: 'application/json' },
    }))
  })
  it.each([['../secret', 'delay'], ['order?role=admin', 'delay'], ['', 'delay'], ['o'.repeat(65), 'delay'], ['order', ''], ['order', 'q'.repeat(2001)]])('rejects malformed input before the request', async (id, query) => {
    await expect(call(id, query)).rejects.toMatchObject({ kind: 'invalid' })
    expect(mockFetch).not.toHaveBeenCalled()
  })
  it.each([[401, 'signedout'], [403, 'forbidden'], [404, 'unknown'], [422, 'invalid'], [503, 'unavailable'], [500, 'network']])('maps HTTP %i without parsing backend-sensitive errors', async (status, kind) => {
    mockFetch.mockResolvedValue(new Response('private backend details', { status: Number(status) }))
    await expect(call()).rejects.toMatchObject({ kind })
  })
  const mutations: [string, (value: EvidenceResponse) => unknown][] = [
    ['extra envelope fields', (v) => ({ ...v, internal: 'secret' })],
    ['wrong order', (v) => ({ ...v, order: { ...v.order, id: 'another-order' } })],
    ['wrong currency', (v) => ({ ...v, order: { ...v.order, currency: 'MYR' } })],
    ['invalid order date', (v) => ({ ...v, order: { ...v.order, created_at: '2026-09-31T00:00:00Z' } })],
    ['invalid terminal state', (v) => ({ ...v, order: { ...v.order, status: 'delivered' } })],
    ['generated answer flag', (v) => ({ ...v, generation_status: 'generated' })],
    ['unknown retrieval mode', (v) => ({ ...v, mode: 'semantic' })],
    ['too many passages', (v) => ({ ...v, passages: Array.from({ length: 6 }, () => v.passages[0]) })],
    ['duplicate passages', (v) => ({ ...v, passages: [v.passages[0], v.passages[0]] })],
    ['wrong region', (v) => ({ ...v, passages: [{ ...v.passages[0], region: 'MY' }] })],
    ['overlong content', (v) => ({ ...v, passages: [{ ...v.passages[0], content: 'x'.repeat(8001) }] })],
    ['missing source hash', (v) => ({ ...v, passages: [{ ...v.passages[0], source_sha256: '' }] })],
    ['prefixed passage hash', (v) => ({ ...v, passages: [{ ...v.passages[0], content_sha256: `sha256:${'a'.repeat(64)}` }] })],
    ['reversed line bounds', (v) => ({ ...v, passages: [{ ...v.passages[0], source_start_line: 100 }] })],
    ['non-integer version', (v) => ({ ...v, passages: [{ ...v.passages[0], version: 1.5 }] })],
    ['expired policy', (v) => ({ ...v, passages: [{ ...v.passages[0], valid_to: v.passages[0]?.observed_at }] })],
    ['future policy', (v) => ({ ...v, passages: [{ ...v.passages[0], valid_from: '2027-01-01T00:00:00Z' }] })],
    ['unknown model', (v) => ({ ...v, passages: [{ ...v.passages[0], embedding_model: 'other-model' }] })],
  ]
  it.each(mutations)('rejects %s instead of showing partial evidence', async (_name, mutate) => {
    mockFetch.mockResolvedValue(Response.json(mutate(sampleEvidence())))
    await expect(call()).rejects.toMatchObject({ kind: 'malformed' })
  })
  it.each(['user_id', 'org_id', 'role'] as const)('detects changed viewer %s from the atomic response', async (field) => {
    const body = sampleEvidence()
    mockFetch.mockResolvedValue(Response.json({ ...body, identity: { ...body.identity, [field]: 'different' } }))
    await expect(call()).rejects.toMatchObject({ kind: 'identity' })
  })
  it('accepts no policy evidence without inventing a conclusion', async () => {
    const body = { ...sampleEvidence(), passages: [] }
    mockFetch.mockResolvedValue(Response.json(body))
    await expect(call()).resolves.toEqual(body)
  })
  it('caps response bytes before JSON parsing', async () => {
    mockFetch.mockResolvedValue(Response.json({ padding: 'x'.repeat(131073) }))
    await expect(call()).rejects.toMatchObject({ kind: 'malformed' })
  })
  it('rejects an HTML fallback', async () => {
    mockFetch.mockResolvedValue(new Response('<script>alert(1)</script>', { headers: { 'Content-Type': 'text/html' } }))
    await expect(call()).rejects.toMatchObject({ kind: 'malformed' })
  })
  it('rejects a non-200 success response', async () => {
    mockFetch.mockResolvedValue(Response.json(sampleEvidence(), { status: 201 }))
    await expect(call()).rejects.toMatchObject({ kind: 'malformed' })
  })
  it('does not send a request that was already cancelled', async () => {
    const controller = new AbortController(); controller.abort()
    await expect(fetchEvidence('order', 'delay', viewer, controller.signal)).rejects.toThrow()
    expect(mockFetch).not.toHaveBeenCalled()
  })
})
