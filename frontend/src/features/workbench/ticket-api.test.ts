import { beforeEach, describe, expect, it, vi } from 'vitest'
import { confirmTicket, fetchTicketOutcome, previewTicket, startTicketRun, TicketError, validSummary } from './ticket-api'
import { defaultSummary, orderId, runId, sampleOutcome, sampleProposal } from './ticket-test-fixtures'
import { sessionIdentity } from './test-fixtures'

describe('confirmed ticket wire boundary', () => {
  const mockFetch = vi.fn<typeof fetch>()
  const signal = () => new AbortController().signal
  beforeEach(() => { mockFetch.mockReset(); vi.stubGlobal('fetch', mockFetch) })
  it('sends a bodyless start with a stable scoped request key and no browser identity fields', async () => {
    mockFetch.mockResolvedValue(Response.json({ run_id: runId, status: 'queued' }, { status: 202 }))
    await startTicketRun(orderId, 'Why is my delivery delayed?', 'stable-key', sessionIdentity, signal())
    const [url, options] = mockFetch.mock.calls[0]!
    expect(new URL(String(url), 'https://local.test').searchParams.get('request_key')).toBe('stable-key')
    expect(options).toMatchObject({ method: 'POST', credentials: 'same-origin', cache: 'no-store', redirect: 'error', referrerPolicy: 'no-referrer', headers: { 'X-CSRF-Token': sessionIdentity.csrf_token } })
    expect(options?.body).toBeUndefined()
    expect(String(url)).not.toMatch(/user_id|org_id|session/)
  })
  it('keeps the confirmation token in a header and binds the exact draft/hash/key', async () => {
    const value = sampleProposal()
    mockFetch.mockResolvedValue(Response.json(sampleOutcome('queued', value.draft_id), { status: 202 }))
    await confirmTicket(value, 'same-confirm-key', sessionIdentity, signal())
    const [url, options] = mockFetch.mock.calls[0]!
    expect(String(url)).not.toContain(value.confirmation_token)
    expect(new URL(String(url), 'https://local.test').searchParams.toString()).toBe(`draft_id=${value.draft_id}&payload_hash=${value.payload_hash}`)
    expect(options?.headers).toEqual({ Accept: 'application/json', 'X-CSRF-Token': sessionIdentity.csrf_token, 'X-Confirmation-Token': value.confirmation_token, 'X-Idempotency-Key': 'same-confirm-key' })
    expect(options?.body).toBeUndefined()
  })
  it.each([
    ['missing ticket', { ...sampleOutcome('committed'), ticket_id: null }],
    ['different run', { ...sampleOutcome('committed'), run_id: 'other-run' }],
    ['wrong simulation label', { ...sampleOutcome('committed'), simulation: false }],
    ['different schema', { ...sampleOutcome('committed'), schema_version: 'untrusted-v1' }],
    ['extra private data', { ...sampleOutcome('committed'), private_trace: 'hidden' }],
    ['pending ticket claim', { ...sampleOutcome('queued'), ticket_id: 'ticket-001' }],
    ['unbound committed result', { ...sampleOutcome('committed'), draft_id: null }],
    ['invented status', { ...sampleOutcome('committed'), status: 'success' }],
  ])('rejects %s instead of presenting a committed result', async (_name, body) => {
    mockFetch.mockResolvedValue(Response.json(body))
    await expect(fetchTicketOutcome(runId, signal())).rejects.toMatchObject({ kind: 'malformed' })
  })
  it.each([
    ['changed order', () => ({ ...sampleProposal(), payload: { ...sampleProposal().payload, order_id: 'other-order' } })],
    ['changed summary', () => ({ ...sampleProposal(), payload: { ...sampleProposal().payload, summary: 'different summary' } })],
    ['unknown category', () => ({ ...sampleProposal(), payload: { ...sampleProposal().payload, category: 'refund' } })],
    ['missing evidence', () => ({ ...sampleProposal(), evidence: { ...sampleProposal().evidence, citation_ids: [] } })],
    ['duplicate citations', () => ({ ...sampleProposal(), evidence: { ...sampleProposal().evidence, citation_ids: ['policy:syn-policy-a-01:2:P01', 'policy:syn-policy-a-01:2:P01'] } })],
    ['unknown rule', () => ({ ...sampleProposal(), evidence: { ...sampleProposal().evidence, ruleset_version: 'untrusted-rule' } })],
    ['malformed credential', () => ({ ...sampleProposal(), confirmation_token: 'short' })],
    ['invalid expiry', () => ({ ...sampleProposal(), expires_at: '2026-02-31T12:00:00Z' })],
    ['malformed binding', () => ({ ...sampleProposal(), payload_hash: 'not-a-digest' })],
  ])('rejects preview with %s', async (_name, body) => {
    mockFetch.mockResolvedValue(Response.json(body()))
    await expect(previewTicket(runId, orderId, defaultSummary, sessionIdentity, signal())).rejects.toMatchObject({ kind: 'malformed' })
  })
  it.each([[401, 'signedout'], [403, 'forbidden'], [404, 'unknown'], [409, 'conflict'], [410, 'expired'], [422, 'invalid'], [429, 'limit'], [503, 'unavailable']])('maps HTTP %s without exposing a server message', async (status, kind) => {
    mockFetch.mockResolvedValue(Response.json({ message: 'private database trace' }, { status: Number(status) }))
    await expect(fetchTicketOutcome(runId, signal())).rejects.toEqual(new TicketError(String(kind) as TicketError['kind']))
  })
  it('distinguishes the per-run draft limit from the account active-run limit', async () => {
    mockFetch.mockResolvedValue(Response.json({ code: 'DRAFT_LIMIT', message: 'private server detail', request_id: 'request-001' }, { status: 429 }))
    await expect(previewTicket(runId, orderId, defaultSummary, sessionIdentity, signal())).rejects.toMatchObject({ kind: 'draft_limit' })
  })
  it('rejects an oversized response and an unexpected success status', async () => {
    mockFetch.mockResolvedValueOnce(Response.json({ content: 'x'.repeat(17000) })).mockResolvedValueOnce(Response.json(sampleOutcome(), { status: 202 }))
    await expect(fetchTicketOutcome(runId, signal())).rejects.toMatchObject({ kind: 'malformed' })
    await expect(fetchTicketOutcome(runId, signal())).rejects.toMatchObject({ kind: 'malformed' })
  })
  it('rejects a confirm result bound to another draft', async () => {
    mockFetch.mockResolvedValue(Response.json({ ...sampleOutcome('committed'), draft_id: 'other-draft' }))
    await expect(confirmTicket(sampleProposal(), 'key', sessionIdentity, signal())).rejects.toMatchObject({ kind: 'malformed' })
  })
  it.each(['', ' outer', 'outer ', 'two\nlines', 'tab\there', 'bad\u0000value', 'x'.repeat(501)])('rejects invalid summary %j before a request', async (value) => {
    expect(validSummary(value)).toBe(false)
    await expect(previewTicket(runId, orderId, value, sessionIdentity, signal())).rejects.toMatchObject({ kind: 'invalid' })
    expect(mockFetch).not.toHaveBeenCalled()
  })
})
