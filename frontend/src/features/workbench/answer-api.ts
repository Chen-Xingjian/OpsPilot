import { observedFetch } from '../../observability/client'
import type { SessionIdentity } from '../auth/api'
import { EvidenceError, validRequest } from './api'
import type { EvidenceFailure, OrderFacts, Viewer } from './api'

export interface AnswerEvidence {
  evidence_id: string
  document_id: string
  version: number
  citation_location: string
  content: string
  content_sha256: string
  source_sha256: string
  title: string
  source_path: string
  source_start_line: number
  source_end_line: number
  region: 'SG' | 'MY'
  valid_from: string
  valid_to: string | null
}
export interface Finding {
  code: 'informational' | 'follow_up_available' | 'insufficient_evidence'
  reason: string
  ruleset_version: 'synthetic-delay-v1'
  elapsed_seconds: number | null
  threshold_seconds: number | null
  citation_ids: string[]
}
export interface ModelDraft {
  status: 'not_requested' | 'not_configured' | 'not_started' | 'skipped' | 'generated' | 'rejected' | 'timeout' | 'unavailable'
  text: string | null
  citation_ids: string[]
  model_id: string | null
  prompt_version: 'supported-claims-v1'
  attempts: 0 | 1
  elapsed_ms: number
  input_tokens: number | null
  output_tokens: number | null
  cost_status: 'not_incurred' | 'unverified'
}
export interface AnswerResponse {
  contract_version: 'order-answer-v1'
  identity: Viewer
  order: OrderFacts
  observed_at: string
  finding: Finding
  evidence: AnswerEvidence[]
  template: { text: string; citation_ids: string[] }
  model_draft: ModelDraft
  limitations: string[]
  next_step: { kind: 'none' | 'manual_review' | 'proposed_follow_up'; text: string }
  effects_performed: false
}

const IDENTIFIER = /^[A-Za-z0-9_-]{1,64}$/
function fields(value: unknown, names: string[]): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value) &&
    Object.keys(value).length === names.length && names.every((name) => Object.hasOwn(value, name))
}
function text(value: unknown, maximum: number): value is string {
  return typeof value === 'string' && value.trim().length > 0 && value.length <= maximum
}
function integer(value: unknown, minimum = 0, maximum = Number.MAX_SAFE_INTEGER): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= minimum && value <= maximum
}
function timestamp(value: unknown): value is string {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value)) return false
  const parsed = new Date(value)
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 19) === value.slice(0, 19)
}
function order(value: unknown, id: string, observedAt: string): value is OrderFacts {
  if (!fields(value, ['id', 'status', 'region', 'currency', 'amount', 'created_at', 'promised_at', 'delivered_at', 'cancelled_at'])) return false
  if (value.id !== id || !['pending', 'shipped', 'delivered', 'cancelled'].some((state) => state === value.status)) return false
  if (!((value.region === 'SG' && value.currency === 'SGD') || (value.region === 'MY' && value.currency === 'MYR'))) return false
  if (typeof value.amount !== 'string' || !/^(?:0|[1-9][0-9]{0,4})\.[0-9]{2}$/.test(value.amount)) return false
  if (!timestamp(value.created_at) || !timestamp(value.promised_at) || Date.parse(value.promised_at) < Date.parse(value.created_at) || Date.parse(value.created_at) > Date.parse(observedAt)) return false
  for (const [field, state] of [['delivered_at', 'delivered'], ['cancelled_at', 'cancelled']] as const) {
    const at = value[field]
    if (value.status === state ? !timestamp(at) || Date.parse(at) < Date.parse(value.created_at) || Date.parse(at) > Date.parse(observedAt) : at !== null) return false
  }
  return true
}
function evidence(value: unknown, region: string, observedAt: string): value is AnswerEvidence {
  if (!fields(value, ['evidence_id', 'document_id', 'version', 'citation_location', 'content', 'content_sha256', 'source_sha256', 'title', 'source_path', 'source_start_line', 'source_end_line', 'region', 'valid_from', 'valid_to'])) return false
  if (!text(value.evidence_id, 160) || !text(value.document_id, 64) || !IDENTIFIER.test(value.document_id) || !integer(value.version, 1, 1000000)) return false
  if (!text(value.citation_location, 16) || !/^P[0-9]{2,6}$/.test(value.citation_location)) return false
  if (value.evidence_id !== `policy:${value.document_id}:${value.version}:${value.citation_location}`) return false
  if (!text(value.content, 8000) || !text(value.title, 300) || !text(value.source_path, 256)) return false
  if (!text(value.content_sha256, 64) || !/^[0-9a-f]{64}$/.test(value.content_sha256) || !text(value.source_sha256, 71) || !/^sha256:[0-9a-f]{64}$/.test(value.source_sha256)) return false
  if (!integer(value.source_start_line, 1, 1000000) || !integer(value.source_end_line, value.source_start_line, 1000000)) return false
  if (value.region !== region || !timestamp(value.valid_from) || Date.parse(value.valid_from) > Date.parse(observedAt)) return false
  return value.valid_to === null || (timestamp(value.valid_to) && Date.parse(value.valid_to) > Date.parse(observedAt))
}
function citations(value: unknown, ids: Set<string>): value is string[] {
  return Array.isArray(value) && value.length <= 6 && value.every((id) => typeof id === 'string' && ids.has(id)) && new Set(value).size === value.length
}
function draft(value: unknown, ids: Set<string>, requested: boolean): value is ModelDraft {
  if (!fields(value, ['status', 'text', 'citation_ids', 'model_id', 'prompt_version', 'attempts', 'elapsed_ms', 'input_tokens', 'output_tokens', 'cost_status'])) return false
  if (!['not_requested', 'not_configured', 'not_started', 'skipped', 'generated', 'rejected', 'timeout', 'unavailable'].some((status) => value.status === status)) return false
  if ((!requested && value.status !== 'not_requested') || (requested && value.status === 'not_requested')) return false
  if (value.prompt_version !== 'supported-claims-v1' || !citations(value.citation_ids, ids) || !integer(value.attempts, 0, 1)) return false
  if (typeof value.elapsed_ms !== 'number' || !Number.isFinite(value.elapsed_ms) || value.elapsed_ms < 0) return false
  if (![value.input_tokens, value.output_tokens].every((tokens) => tokens === null || integer(tokens))) return false
  if (value.model_id !== null && !text(value.model_id, 300)) return false
  if (!['not_incurred', 'unverified'].some((status) => value.cost_status === status)) return false
  const unattempted = ['not_requested', 'not_configured', 'not_started', 'skipped'].some((status) => value.status === status)
  if (unattempted && (value.attempts !== 0 || value.cost_status !== 'not_incurred' || value.input_tokens !== null || value.output_tokens !== null || value.model_id !== null || value.elapsed_ms !== 0)) return false
  if (!unattempted && (value.attempts !== 1 || !text(value.model_id, 300) || value.cost_status !== 'unverified')) return false
  if (value.status === 'generated') return text(value.text, 16000) && text(value.model_id, 300)
  return value.text === null && value.citation_ids.length === 0
}
function response(value: unknown, id: string, viewer: Viewer, requested: boolean): value is AnswerResponse {
  if (!fields(value, ['contract_version', 'identity', 'order', 'observed_at', 'finding', 'evidence', 'template', 'model_draft', 'limitations', 'next_step', 'effects_performed'])) return false
  if (value.contract_version !== 'order-answer-v1' || value.effects_performed !== false || !timestamp(value.observed_at)) return false
  if (!fields(value.identity, ['user_id', 'org_id', 'role'])) return false
  if (value.identity.user_id !== viewer.user_id || value.identity.org_id !== viewer.org_id || value.identity.role !== viewer.role) throw new EvidenceError('identity')
  if (!order(value.order, id, value.observed_at) || !Array.isArray(value.evidence) || value.evidence.length > 6) return false
  const region = value.order.region, observedAt = value.observed_at
  if (!value.evidence.every((item) => evidence(item, region, observedAt))) return false
  const items: AnswerEvidence[] = value.evidence
  const ids = new Set(items.map((item) => item.evidence_id))
  if (ids.size !== items.length || new Set(items.map((item) => `${item.document_id}:${item.version}:${item.citation_location}`)).size !== items.length) return false
  const finding = value.finding
  if (!fields(finding, ['code', 'reason', 'ruleset_version', 'elapsed_seconds', 'threshold_seconds', 'citation_ids'])) return false
  if (!['informational', 'follow_up_available', 'insufficient_evidence'].some((code) => finding.code === code) || !text(finding.reason, 4000) || finding.ruleset_version !== 'synthetic-delay-v1' || !citations(finding.citation_ids, ids)) return false
  if (finding.elapsed_seconds !== null && !integer(finding.elapsed_seconds, Number.MIN_SAFE_INTEGER)) return false
  if (finding.threshold_seconds !== null && !integer(finding.threshold_seconds, 1)) return false
  if (!fields(value.template, ['text', 'citation_ids']) || !text(value.template.text, 16000) || !citations(value.template.citation_ids, ids)) return false
  if (!draft(value.model_draft, ids, requested)) return false
  const expectedCitations = items.map((item) => item.evidence_id).join('\n')
  if (finding.citation_ids.join('\n') !== expectedCitations || value.template.citation_ids.join('\n') !== expectedCitations) return false
  if (value.model_draft.status === 'generated' && value.model_draft.citation_ids.join('\n') !== expectedCitations) return false
  if (!Array.isArray(value.limitations) || value.limitations.length > 8 || !value.limitations.every((item) => text(item, 2000))) return false
  const nextStep = value.next_step
  if (!fields(nextStep, ['kind', 'text']) || !['none', 'manual_review', 'proposed_follow_up'].some((kind) => nextStep.kind === kind) || !text(nextStep.text, 4000)) return false
  if (finding.code === 'follow_up_available' && (finding.threshold_seconds === null || finding.elapsed_seconds === null || finding.citation_ids.length === 0 || nextStep.kind !== 'proposed_follow_up')) return false
  if (finding.code !== 'follow_up_available' && nextStep.kind === 'proposed_follow_up') return false
  if (finding.code === 'insufficient_evidence' && (value.limitations.length === 0 || value.model_draft.status === 'generated' || finding.threshold_seconds !== null || items.length !== 0)) return false
  return true
}
async function readJson(result: Response): Promise<unknown> {
  if (!result.headers.get('content-type')?.toLowerCase().startsWith('application/json') || !result.body) throw new EvidenceError('malformed')
  const reader = result.body.getReader(), chunks: Uint8Array[] = []
  let size = 0
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      size += value.length
      if (size > 131072) { void reader.cancel().catch(() => {}); throw new EvidenceError('malformed') }
      chunks.push(value)
    }
  } finally { reader.releaseLock() }
  const bytes = new Uint8Array(size)
  let offset = 0
  for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.length }
  try { return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes)) as unknown } catch { throw new EvidenceError('malformed') }
}

export async function fetchAnswer(id: string, query: string, includeDraft: boolean, viewer: SessionIdentity, signal: AbortSignal): Promise<AnswerResponse> {
  if (!validRequest(id, query) || !/^[a-f0-9]{64}$/.test(viewer.csrf_token)) throw new EvidenceError('invalid')
  signal.throwIfAborted()
  const result = await observedFetch('answer', `/api/orders/${encodeURIComponent(id)}/answer?${new URLSearchParams({ q: query, include_draft: String(includeDraft) })}`, {
    method: 'POST', signal, credentials: 'same-origin', cache: 'no-store', redirect: 'error',
    headers: { Accept: 'application/json', 'X-CSRF-Token': viewer.csrf_token },
  })
  const failures: Record<number, EvidenceFailure> = { 400: 'invalid', 401: 'signedout', 403: 'forbidden', 404: 'unknown', 422: 'invalid', 503: 'unavailable', 504: 'timeout' }
  if (!result.ok) throw new EvidenceError(failures[result.status] ?? 'network')
  if (result.status !== 200) throw new EvidenceError('malformed')
  const body = await readJson(result)
  signal.throwIfAborted()
  if (!response(body, id, viewer, includeDraft)) throw new EvidenceError('malformed')
  return body
}
