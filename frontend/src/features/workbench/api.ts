import { observedFetch } from '../../observability/client'
import type { SessionIdentity } from '../auth/api'

export type Viewer = Pick<SessionIdentity, 'user_id' | 'org_id' | 'role'>
export interface OrderFacts {
  id: string
  status: 'pending' | 'shipped' | 'delivered' | 'cancelled'
  region: 'SG' | 'MY'
  currency: 'SGD' | 'MYR'
  amount: string
  created_at: string
  promised_at: string
  delivered_at: string | null
  cancelled_at: string | null
}
export interface PolicyPassage {
  index_id: string
  document_id: string
  version: number
  ordinal: number
  content: string
  content_sha256: string
  citation_location: string
  source_start_line: number
  source_end_line: number
  title: string
  source_path: string
  source_sha256: string
  valid_from: string
  valid_to: string | null
  region: 'SG' | 'MY'
  distance: number
  embedding_model: 'sha256-word-count-v1'
  observed_at: string
}
export interface EvidenceResponse {
  order: OrderFacts
  passages: PolicyPassage[]
  identity: Viewer
  mode: 'local_lexical_vector_baseline'
  generation_status: 'not_run'
}
export type EvidenceFailure = 'invalid' | 'signedout' | 'forbidden' | 'unknown' | 'unavailable' | 'malformed' | 'identity' | 'timeout' | 'network'
export class EvidenceError extends Error {
  readonly kind: EvidenceFailure
  constructor(kind: EvidenceFailure) {
    super(`Evidence request failed: ${kind}.`)
    this.name = 'EvidenceError'
    this.kind = kind
  }
}

const IDENTIFIER = /^[A-Za-z0-9_-]{1,64}$/
const DIGEST = /^sha256:[0-9a-f]{64}$/
const PASSAGE_FIELDS = [
  'index_id', 'document_id', 'version', 'ordinal', 'content', 'content_sha256',
  'citation_location', 'source_start_line', 'source_end_line', 'title', 'source_path',
  'source_sha256', 'valid_from', 'valid_to', 'region', 'distance', 'embedding_model', 'observed_at',
]
function fields(value: unknown, names: string[]): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value) &&
    Object.keys(value).length === names.length && names.every((name) => Object.hasOwn(value, name))
}
function text(value: unknown, maximum: number): value is string {
  return typeof value === 'string' && value.trim().length > 0 && value.length <= maximum
}
function integer(value: unknown, maximum = 1000000): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 1 && value <= maximum
}
function timestamp(value: unknown): value is string {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value)) return false
  const parsed = new Date(value)
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 19) === value.slice(0, 19)
}
function order(value: unknown, id: string): value is OrderFacts {
  if (!fields(value, ['id', 'status', 'region', 'currency', 'amount', 'created_at', 'promised_at', 'delivered_at', 'cancelled_at'])) return false
  if (value.id !== id || !['pending', 'shipped', 'delivered', 'cancelled'].some((state) => state === value.status)) return false
  if (!((value.region === 'SG' && value.currency === 'SGD') || (value.region === 'MY' && value.currency === 'MYR'))) return false
  if (typeof value.amount !== 'string' || !/^(?:0|[1-9][0-9]{0,4})\.[0-9]{2}$/.test(value.amount)) return false
  if (!timestamp(value.created_at) || !timestamp(value.promised_at) || Date.parse(value.promised_at) < Date.parse(value.created_at)) return false
  for (const [field, state] of [['delivered_at', 'delivered'], ['cancelled_at', 'cancelled']] as const) {
    const at = value[field]
    if (value.status === state ? !timestamp(at) || Date.parse(at) < Date.parse(value.created_at) : at !== null) return false
  }
  return true
}
function passage(value: unknown, region: string): value is PolicyPassage {
  if (!fields(value, PASSAGE_FIELDS)) return false
  if (!text(value.index_id, 64) || !/^n10-[0-9a-f]{48}$/.test(value.index_id) || !text(value.document_id, 64) || !IDENTIFIER.test(value.document_id)) return false
  if (!integer(value.version) || !integer(value.ordinal) || !text(value.content, 8000) || !text(value.title, 300) || !text(value.source_path, 256)) return false
  if (!text(value.content_sha256, 64) || !/^[0-9a-f]{64}$/.test(value.content_sha256) || !text(value.source_sha256, 71) || !DIGEST.test(value.source_sha256)) return false
  if (!text(value.citation_location, 16) || !/^P[0-9]{2,6}$/.test(value.citation_location) || !integer(value.source_start_line) || !integer(value.source_end_line) || value.source_end_line < value.source_start_line) return false
  if (value.region !== region || value.embedding_model !== 'sha256-word-count-v1' || typeof value.distance !== 'number' || !Number.isFinite(value.distance) || value.distance < -0.000001 || value.distance > 2.000001) return false
  if (!timestamp(value.valid_from) || !timestamp(value.observed_at) || Date.parse(value.valid_from) > Date.parse(value.observed_at)) return false
  return value.valid_to === null || (timestamp(value.valid_to) && Date.parse(value.valid_to) > Date.parse(value.observed_at))
}
export function sameViewer(left: Viewer, right: Viewer): boolean {
  return left.user_id === right.user_id && left.org_id === right.org_id && left.role === right.role
}
export function validRequest(id: string, query: string): boolean {
  return IDENTIFIER.test(id) && query.trim().length > 0 && query.length <= 2000
}
function response(value: unknown, id: string, viewer: Viewer): value is EvidenceResponse {
  if (!fields(value, ['order', 'passages', 'identity', 'mode', 'generation_status'])) return false
  if (!fields(value.identity, ['user_id', 'org_id', 'role'])) return false
  if (value.identity.user_id !== viewer.user_id || value.identity.org_id !== viewer.org_id || value.identity.role !== viewer.role) throw new EvidenceError('identity')
  if (!order(value.order, id) || value.mode !== 'local_lexical_vector_baseline' || value.generation_status !== 'not_run') return false
  if (!Array.isArray(value.passages) || value.passages.length > 5) return false
  const region = value.order.region
  if (!value.passages.every((item) => passage(item, region))) return false
  const passages = value.passages
  const keys = passages.map((item: PolicyPassage) => `${item.document_id}:${item.version}:${item.ordinal}`)
  return new Set(keys).size === keys.length && passages.every((item: PolicyPassage) =>
    item.index_id === passages[0]?.index_id && item.observed_at === passages[0]?.observed_at)
}
async function readJson(result: Response): Promise<unknown> {
  if (!result.headers.get('content-type')?.toLowerCase().startsWith('application/json') || !result.body) throw new EvidenceError('malformed')
  const reader = result.body.getReader()
  const chunks: Uint8Array[] = []
  let size = 0
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      size += value.length
      if (size > 131072) {
        void reader.cancel().catch(() => {})
        throw new EvidenceError('malformed')
      }
      chunks.push(value)
    }
  } finally {
    reader.releaseLock()
  }
  const bytes = new Uint8Array(size)
  let offset = 0
  for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.length }
  try { return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes)) as unknown } catch { throw new EvidenceError('malformed') }
}

export async function fetchEvidence(id: string, query: string, viewer: Viewer, signal: AbortSignal): Promise<EvidenceResponse> {
  if (!validRequest(id, query)) throw new EvidenceError('invalid')
  signal.throwIfAborted()
  const result = await observedFetch('evidence', `/api/orders/${encodeURIComponent(id)}/evidence?${new URLSearchParams({ q: query, limit: '5' })}`, {
    signal, credentials: 'same-origin', cache: 'no-store', redirect: 'error', headers: { Accept: 'application/json' },
  })
  const failures: Record<number, EvidenceFailure> = { 400: 'invalid', 401: 'signedout', 403: 'forbidden', 404: 'unknown', 422: 'invalid', 503: 'unavailable' }
  if (!result.ok) throw new EvidenceError(failures[result.status] ?? 'network')
  if (result.status !== 200) throw new EvidenceError('malformed')
  const body = await readJson(result)
  signal.throwIfAborted()
  if (!response(body, id, viewer)) throw new EvidenceError('malformed')
  return body
}
