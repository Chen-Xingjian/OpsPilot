import { observedFetch } from '../../observability/client'
import type { SessionIdentity } from '../auth/api'
import { validRequest } from './api'

export type TicketFailure = 'invalid' | 'signedout' | 'forbidden' | 'unknown' | 'conflict' | 'expired' | 'limit' | 'draft_limit' | 'unavailable' | 'malformed' | 'identity' | 'timeout' | 'network' | 'stopped'
export class TicketError extends Error {
  readonly kind: TicketFailure
  constructor(kind: TicketFailure) { super(`Simulated ticket request failed: ${kind}.`); this.name = 'TicketError'; this.kind = kind }
}
export interface TicketProposal {
  schema_version: 'mock-ticket-v1'
  run_id: string
  status: 'proposal'
  draft_id: string
  confirmation_id: string
  confirmation_token: string
  payload_hash: string
  expires_at: string
  simulation: true
  payload: { order_id: string; category: 'delivery_follow_up'; summary: string }
  evidence: { ruleset_version: 'synthetic-delay-v1'; citation_ids: string[]; fingerprint: string }
}
export interface TicketOutcome {
  schema_version: 'mock-ticket-v1'
  run_id: string
  status: 'proposal' | 'queued' | 'running' | 'committed' | 'failed' | 'cancelled'
  simulation: true
  ticket_id: string | null
  draft_id: string | null
}
export interface RunReceipt { run_id: string; status: 'queued' | 'running' | 'waiting_confirmation' | 'completed' | 'failed' | 'cancelled' }

const ID = /^[A-Za-z0-9_-]{1,64}$/
const HASH = /^[a-f0-9]{64}$/
const KEY = /^[A-Za-z0-9_-]{1,128}$/
export function validRunId(value: string): boolean { return ID.test(value) }
export function validSummary(value: string): boolean { return value.length > 0 && value.length <= 500 && value.trim() === value && Array.from(value).every((character) => character.charCodeAt(0) >= 32 && character.charCodeAt(0) !== 127) }
function fields(value: unknown, keys: string[]): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value) && Object.keys(value).length === keys.length && keys.every((key) => Object.hasOwn(value, key))
}
function identifier(value: unknown): value is string { return typeof value === 'string' && ID.test(value) }
function hash(value: unknown): value is string { return typeof value === 'string' && HASH.test(value) }
function timestamp(value: unknown): value is string {
  return typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value) && Number.isFinite(Date.parse(value)) && new Date(value).toISOString().slice(0, 19) === value.slice(0, 19)
}
function receipt(value: unknown, runId?: string): value is RunReceipt {
  return fields(value, ['run_id', 'status']) && identifier(value.run_id) && (runId === undefined || value.run_id === runId) && ['queued', 'running', 'waiting_confirmation', 'completed', 'failed', 'cancelled'].some((status) => value.status === status)
}
function proposal(value: unknown, runId: string, orderId: string, summary: string): value is TicketProposal {
  if (!fields(value, ['schema_version', 'run_id', 'status', 'draft_id', 'confirmation_id', 'confirmation_token', 'payload_hash', 'expires_at', 'simulation', 'payload', 'evidence'])) return false
  if (value.schema_version !== 'mock-ticket-v1' || value.run_id !== runId || value.status !== 'proposal' || value.simulation !== true || !identifier(value.draft_id) || !identifier(value.confirmation_id)) return false
  if (typeof value.confirmation_token !== 'string' || !/^[A-Za-z0-9_-]{43}$/.test(value.confirmation_token) || !hash(value.payload_hash) || !timestamp(value.expires_at)) return false
  if (!fields(value.payload, ['order_id', 'category', 'summary']) || value.payload.order_id !== orderId || value.payload.category !== 'delivery_follow_up' || value.payload.summary !== summary) return false
  const evidence = value.evidence
  return fields(evidence, ['ruleset_version', 'citation_ids', 'fingerprint']) && evidence.ruleset_version === 'synthetic-delay-v1' && hash(evidence.fingerprint) && Array.isArray(evidence.citation_ids) && evidence.citation_ids.length > 0 && evidence.citation_ids.length <= 6 && evidence.citation_ids.every((id) => typeof id === 'string' && /^policy:[A-Za-z0-9_-]{1,64}:[1-9][0-9]{0,5}:P[0-9]{2,6}$/.test(id)) && new Set(evidence.citation_ids).size === evidence.citation_ids.length
}
function outcome(value: unknown, runId: string): value is TicketOutcome {
  if (!fields(value, ['schema_version', 'run_id', 'status', 'simulation', 'ticket_id', 'draft_id']) || value.schema_version !== 'mock-ticket-v1' || value.run_id !== runId || value.simulation !== true) return false
  if (!['proposal', 'queued', 'running', 'committed', 'failed', 'cancelled'].some((status) => status === value.status)) return false
  if (value.draft_id !== null && !identifier(value.draft_id)) return false
  return value.status === 'committed' ? identifier(value.ticket_id) && identifier(value.draft_id) : value.ticket_id === null
}
async function readJson(response: Response): Promise<unknown> {
  if (!response.headers.get('content-type')?.toLowerCase().startsWith('application/json') || !response.body) throw new TicketError('malformed')
  const reader = response.body.getReader(), chunks: Uint8Array[] = []
  let size = 0
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      size += value.length
      if (size > 16384) { void reader.cancel().catch(() => {}); throw new TicketError('malformed') }
      chunks.push(value)
    }
  } finally { reader.releaseLock() }
  const bytes = new Uint8Array(size)
  let offset = 0
  for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.length }
  try { return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes)) as unknown } catch { throw new TicketError('malformed') }
}
async function request(path: string, signal: AbortSignal, statusCodes: number[], headers: Record<string, string> = {}, method = 'GET'): Promise<unknown> {
  signal.throwIfAborted()
  const response = await observedFetch('ticket', path, { method, signal, credentials: 'same-origin', cache: 'no-store', redirect: 'error', referrerPolicy: 'no-referrer', headers: { Accept: 'application/json', ...headers } })
  const errors: Record<number, TicketFailure> = { 400: 'invalid', 401: 'signedout', 403: 'forbidden', 404: 'unknown', 409: 'conflict', 410: 'expired', 422: 'invalid', 429: 'limit', 503: 'unavailable', 504: 'timeout' }
  if (!response.ok) {
    if (response.status === 429) {
      const error = await readJson(response)
      if (fields(error, ['code', 'message', 'request_id']) && error.code === 'DRAFT_LIMIT') throw new TicketError('draft_limit')
    }
    throw new TicketError(errors[response.status] ?? 'network')
  }
  if (!statusCodes.includes(response.status)) throw new TicketError('malformed')
  const body = await readJson(response)
  signal.throwIfAborted()
  return body
}
function csrf(identity: SessionIdentity): Record<string, string> {
  if (!HASH.test(identity.csrf_token)) throw new TicketError('identity')
  return { 'X-CSRF-Token': identity.csrf_token }
}
function path(runId: string, operation: string): string {
  if (!validRunId(runId)) throw new TicketError('invalid')
  return `/api/agent/runs/${encodeURIComponent(runId)}/${operation}`
}
export async function startTicketRun(orderId: string, query: string, requestKey: string, identity: SessionIdentity, signal: AbortSignal): Promise<RunReceipt> {
  if (!validRequest(orderId, query) || !KEY.test(requestKey)) throw new TicketError('invalid')
  const body = await request(`/api/agent/runs?${new URLSearchParams({ order_id: orderId, q: query, request_key: requestKey })}`, signal, [202], csrf(identity), 'POST')
  if (!receipt(body)) throw new TicketError('malformed')
  return body
}
export async function previewTicket(runId: string, orderId: string, summary: string, identity: SessionIdentity, signal: AbortSignal): Promise<TicketProposal> {
  if (!ID.test(orderId) || !validSummary(summary)) throw new TicketError('invalid')
  const body = await request(`${path(runId, 'draft')}?${new URLSearchParams({ category: 'delivery_follow_up', summary })}`, signal, [200], csrf(identity), 'POST')
  if (!proposal(body, runId, orderId, summary)) throw new TicketError('malformed')
  return body
}
export async function confirmTicket(value: TicketProposal, idempotencyKey: string, identity: SessionIdentity, signal: AbortSignal): Promise<TicketOutcome> {
  if (!proposal(value, value.run_id, value.payload.order_id, value.payload.summary) || !KEY.test(idempotencyKey)) throw new TicketError('invalid')
  const body = await request(`${path(value.run_id, 'confirm')}?${new URLSearchParams({ draft_id: value.draft_id, payload_hash: value.payload_hash })}`, signal, [200, 202], { ...csrf(identity), 'X-Confirmation-Token': value.confirmation_token, 'X-Idempotency-Key': idempotencyKey }, 'POST')
  if (!outcome(body, value.run_id) || body.draft_id !== value.draft_id || !['queued', 'committed'].includes(body.status)) throw new TicketError('malformed')
  return body
}
export async function fetchTicketOutcome(runId: string, signal: AbortSignal): Promise<TicketOutcome> {
  const body = await request(path(runId, 'action'), signal, [200])
  if (!outcome(body, runId)) throw new TicketError('malformed')
  return body
}
export async function cancelTicketRun(runId: string, identity: SessionIdentity, signal: AbortSignal): Promise<RunReceipt> {
  const body = await request(path(runId, 'cancel'), signal, [202], csrf(identity), 'POST')
  if (!receipt(body, runId)) throw new TicketError('malformed')
  return body
}
