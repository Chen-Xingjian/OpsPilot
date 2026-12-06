import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchAnswer } from './answer-api'
import type { AnswerResponse } from './answer-api'
import { gapAnswer, generatedAnswer, sampleAnswer } from './answer-test-fixtures'
import { sessionIdentity } from './test-fixtures'

describe('authenticated answer contract', () => {
  const mockFetch = vi.fn<typeof fetch>()
  const call = (includeDraft = false) => fetchAnswer('syn-order-000035', 'delivery delay', includeDraft, sessionIdentity, new AbortController().signal)
  beforeEach(() => { mockFetch.mockReset(); vi.stubGlobal('fetch', mockFetch) })

  it('uses an explicit bodyless POST with current session CSRF and no browser authority fields', async () => {
    mockFetch.mockResolvedValue(Response.json(sampleAnswer()))
    await expect(call()).resolves.toEqual(sampleAnswer())
    expect(mockFetch).toHaveBeenCalledExactlyOnceWith('/api/orders/syn-order-000035/answer?q=delivery+delay&include_draft=false', expect.objectContaining({
      method: 'POST', credentials: 'same-origin', cache: 'no-store', redirect: 'error', headers: { Accept: 'application/json', 'X-CSRF-Token': sessionIdentity.csrf_token },
    }))
    expect(mockFetch.mock.calls[0]?.[1]).not.toHaveProperty('body')
  })
  it('accepts a separately labelled supported model draft', async () => {
    mockFetch.mockResolvedValue(Response.json(generatedAnswer()))
    await expect(call(true)).resolves.toEqual(generatedAnswer())
    expect(mockFetch.mock.calls[0]?.[0]).toContain('include_draft=true')
  })
  it('retains an explicit gap without inventing a threshold or citations', async () => {
    mockFetch.mockResolvedValue(Response.json(gapAnswer()))
    await expect(call()).resolves.toEqual(gapAnswer())
  })
  it('accepts negative time relative to promise without deciding eligibility in the browser', async () => {
    const answer = sampleAnswer()
    answer.finding.code = 'informational'; answer.finding.elapsed_seconds = -60
    answer.next_step.kind = 'none'
    mockFetch.mockResolvedValue(Response.json(answer))
    await expect(call()).resolves.toEqual(answer)
  })
  it.each(['not_configured', 'not_started', 'skipped'] as const)('accepts an explicit unattempted %s draft', async (status) => {
    const answer = sampleAnswer(); answer.model_draft.status = status
    mockFetch.mockResolvedValue(Response.json(answer))
    await expect(call(true)).resolves.toEqual(answer)
  })
  it('rejects a not-started request that claims a call, provider identity, usage or cost', async () => {
    const original = sampleAnswer(); original.model_draft.status = 'not_started'
    for (const fields of [{ attempts: 1 }, { model_id: 'test-model' }, { input_tokens: 10 }, { output_tokens: 0 }, { cost_status: 'unverified' }, { elapsed_ms: 1 }, { text: 'not dispatched' }, { citation_ids: original.finding.citation_ids }]) {
      mockFetch.mockResolvedValue(Response.json({ ...original, model_draft: { ...original.model_draft, ...fields } }))
      await expect(call(true)).rejects.toMatchObject({ kind: 'malformed' })
    }
    mockFetch.mockResolvedValue(Response.json(original))
    await expect(call(false)).rejects.toMatchObject({ kind: 'malformed' })
  })
  it.each(['rejected', 'timeout', 'unavailable'] as const)('preserves an explicit failed %s attempt without showing draft text', async (status) => {
    const answer = generatedAnswer()
    answer.model_draft.status = status; answer.model_draft.text = null; answer.model_draft.citation_ids = []
    mockFetch.mockResolvedValue(Response.json(answer))
    await expect(call(true)).resolves.toEqual(answer)
  })
  it.each([[400, 'invalid'], [401, 'signedout'], [403, 'forbidden'], [404, 'unknown'], [422, 'invalid'], [503, 'unavailable'], [504, 'timeout'], [500, 'network']])('maps HTTP %i without exposing backend diagnostics', async (status, kind) => {
    mockFetch.mockResolvedValue(new Response('private database details', { status: Number(status) }))
    await expect(call()).rejects.toMatchObject({ kind })
  })
  const mutations: [string, (value: AnswerResponse) => unknown][] = [
    ['unknown version', (a) => ({ ...a, contract_version: 'demo-v0' })],
    ['extra envelope field', (a) => ({ ...a, internal: 'secret' })],
    ['claimed action', (a) => ({ ...a, effects_performed: true })],
    ['another order', (a) => ({ ...a, order: { ...a.order, id: 'other-order' } })],
    ['wrong currency', (a) => ({ ...a, order: { ...a.order, currency: 'MYR' } })],
    ['impossible date', (a) => ({ ...a, observed_at: '2026-09-31T00:00:00Z' })],
    ['non-UTC observation', (a) => ({ ...a, observed_at: '2026-10-14T20:00:00+08:00' })],
    ['terminal state without timestamp', (a) => ({ ...a, order: { ...a.order, status: 'delivered' } })],
    ['overlong evidence', (a) => ({ ...a, evidence: [{ ...a.evidence[0], content: 'x'.repeat(8001) }] })],
    ['too many evidence items', (a) => ({ ...a, evidence: Array.from({ length: 7 }, () => a.evidence[0]) })],
    ['duplicate evidence identity', (a) => ({ ...a, evidence: [a.evidence[0], a.evidence[0]] })],
    ['wrong evidence region', (a) => ({ ...a, evidence: [{ ...a.evidence[0], region: 'MY' }, a.evidence[1]] })],
    ['forged version binding', (a) => ({ ...a, evidence: [{ ...a.evidence[0], version: 1 }, a.evidence[1]] })],
    ['forged paragraph binding', (a) => ({ ...a, evidence: [{ ...a.evidence[0], citation_location: 'P03' }, a.evidence[1]] })],
    ['invalid source hash', (a) => ({ ...a, evidence: [{ ...a.evidence[0], source_sha256: 'a'.repeat(64) }, a.evidence[1]] })],
    ['invalid content hash', (a) => ({ ...a, evidence: [{ ...a.evidence[0], content_sha256: `sha256:${'a'.repeat(64)}` }, a.evidence[1]] })],
    ['expired evidence', (a) => ({ ...a, evidence: [{ ...a.evidence[0], valid_to: a.observed_at }, a.evidence[1]] })],
    ['future evidence', (a) => ({ ...a, evidence: [{ ...a.evidence[0], valid_from: '2027-01-01T00:00:00Z' }, a.evidence[1]] })],
    ['reversed source lines', (a) => ({ ...a, evidence: [{ ...a.evidence[0], source_start_line: 20 }, a.evidence[1]] })],
    ['unknown finding', (a) => ({ ...a, finding: { ...a.finding, code: 'refund_approved' } })],
    ['changed ruleset', (a) => ({ ...a, finding: { ...a.finding, ruleset_version: 'model-decides-v1' } })],
    ['unbound citation', (a) => ({ ...a, finding: { ...a.finding, citation_ids: ['policy:other:1:P01'] } })],
    ['missing template citation', (a) => ({ ...a, template: { ...a.template, citation_ids: [a.evidence[0]!.evidence_id] } })],
    ['missing threshold for follow-up', (a) => ({ ...a, finding: { ...a.finding, threshold_seconds: null } })],
    ['inconsistent next step', (a) => ({ ...a, finding: { ...a.finding, code: 'informational' } })],
    ['too many limitations', (a) => ({ ...a, limitations: Array.from({ length: 9 }, () => 'limited') })],
    ['draft text without a model attempt', (a) => ({ ...a, model_draft: { ...a.model_draft, text: 'Approved' } })],
    ['no-call model identity', (a) => ({ ...a, model_draft: { ...a.model_draft, model_id: 'fabricated-model' } })],
    ['no-call elapsed time', (a) => ({ ...a, model_draft: { ...a.model_draft, elapsed_ms: 1 } })],
    ['no-call token claims', (a) => ({ ...a, model_draft: { ...a.model_draft, input_tokens: 10 } })],
    ['no-call cost claim', (a) => ({ ...a, model_draft: { ...a.model_draft, cost_status: 'unverified' } })],
    ['extra nested field', (a) => ({ ...a, next_step: { ...a.next_step, execute_now: true } })],
  ]
  it.each(mutations)('rejects %s as a whole response', async (_name, mutate) => {
    mockFetch.mockResolvedValue(Response.json(mutate(sampleAnswer())))
    await expect(call()).rejects.toMatchObject({ kind: 'malformed' })
  })
  it.each(['user_id', 'org_id', 'role'] as const)('rejects another viewer %s', async (field) => {
    const a = sampleAnswer(); mockFetch.mockResolvedValue(Response.json({ ...a, identity: { ...a.identity, [field]: 'other' } }))
    await expect(call()).rejects.toMatchObject({ kind: 'identity' })
  })
  it.each(['model', 'citation', 'citation_order', 'cost', 'attempts', 'text', 'prompt', 'request'] as const)('rejects inconsistent generated %s metadata', async (mutation) => {
    const a = generatedAnswer()
    if (mutation === 'model') a.model_draft.model_id = null
    if (mutation === 'citation') a.model_draft.citation_ids = []
    if (mutation === 'citation_order') a.model_draft.citation_ids.reverse()
    if (mutation === 'cost') a.model_draft.cost_status = 'not_incurred'
    if (mutation === 'attempts') a.model_draft.attempts = 0
    if (mutation === 'text') a.model_draft.text = null
    const body = mutation === 'prompt' ? { ...a, model_draft: { ...a.model_draft, prompt_version: 'unknown' } } : a
    mockFetch.mockResolvedValue(Response.json(body))
    await expect(call(mutation !== 'request')).rejects.toMatchObject({ kind: 'malformed' })
  })
  it('does not accept requested generation as silently not requested', async () => {
    mockFetch.mockResolvedValue(Response.json(sampleAnswer()))
    await expect(call(true)).rejects.toMatchObject({ kind: 'malformed' })
  })
  it('rejects fabricated gap thresholds even with no evidence', async () => {
    const a = gapAnswer(); a.finding.threshold_seconds = 43200
    mockFetch.mockResolvedValue(Response.json(a)); await expect(call()).rejects.toMatchObject({ kind: 'malformed' })
  })
  it('rejects oversized, non-JSON and non-200 responses', async () => {
    for (const response of [Response.json({ padding: 'x'.repeat(131073) }), new Response('<h1>fallback</h1>', { headers: { 'Content-Type': 'text/html' } }), Response.json(sampleAnswer(), { status: 201 })]) {
      mockFetch.mockResolvedValue(response); await expect(call()).rejects.toMatchObject({ kind: 'malformed' })
    }
  })
  it('rejects invalid input and an absent CSRF token before networking', async () => {
    for (const [id, query, csrf] of [['../secret', 'delay', sessionIdentity.csrf_token], ['order', '', sessionIdentity.csrf_token], ['order', 'q'.repeat(2001), sessionIdentity.csrf_token], ['order', 'delay', ''], ['order', 'delay', 'g'.repeat(64)], ['order', 'delay', 'c'.repeat(32)]]) {
      await expect(fetchAnswer(id!, query!, false, { ...sessionIdentity, csrf_token: csrf! }, new AbortController().signal)).rejects.toMatchObject({ kind: 'invalid' })
    }
    expect(mockFetch).not.toHaveBeenCalled()
  })
  it('rejects cancellation both before transport and after a late response', async () => {
    const controller = new AbortController(); controller.abort()
    await expect(fetchAnswer('order', 'delay', false, sessionIdentity, controller.signal)).rejects.toThrow()
    expect(mockFetch).not.toHaveBeenCalled()
    const later = new AbortController()
    mockFetch.mockImplementation(async () => { later.abort(); return Response.json(sampleAnswer()) })
    await expect(fetchAnswer('syn-order-000035', 'delay', false, sessionIdentity, later.signal)).rejects.toThrow()
  })
})
