import { observedFetch } from '../observability/client'
export const EXAMPLE_ORDER_ID = 'syn-order-000035'

const DATASET_VERSION = 'synthetic-commerce-v1'
const AS_OF = '2026-10-01T00:00:00Z'
const WINDOW_START = '2026-09-01T00:00:00Z'
const ORDER_ID = /^syn-order-[0-9]{6}$/
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
const SOURCE_HASH = /^sha256:[0-9a-f]{64}$/
const MAX_ANSWER_LENGTH = 4096

export interface OrderFacts {
  order_id: string
  status: 'pending' | 'shipped' | 'delivered' | 'cancelled'
  region: 'SG' | 'MY'
  currency: 'SGD' | 'MYR'
  amount: string
  created_at: string
  promised_at: string
  delivered_at: string | null
  cancelled_at: string | null
}

export interface OrderEvidence {
  evidence_id: string
  record_id: string
  source: 'synthetic-orders'
  source_sha256: string
  dataset_version: 'synthetic-commerce-v1'
  as_of: '2026-10-01T00:00:00Z'
  facts: OrderFacts
}

export interface OrderResponse {
  request_id: string
  scope: 'development-only'
  synthetic: true
  model: 'fake'
  identity_mode: 'development'
  dataset_version: 'synthetic-commerce-v1'
  as_of: '2026-10-01T00:00:00Z'
  order: OrderFacts
  evidence: [OrderEvidence]
  answer: { text: string; evidence_ids: [string] }
}

export type LookupFailure = 'invalid' | 'access' | 'unavailable' | 'answer' | 'malformed' | 'network'

export class OrderLookupError extends Error {
  readonly kind: LookupFailure

  constructor(kind: LookupFailure) {
    super(`Order lookup failed: ${kind}.`)
    this.name = 'OrderLookupError'
    this.kind = kind
  }
}

const ORDER_FIELDS = [
  'order_id', 'status', 'region', 'currency', 'amount', 'created_at',
  'promised_at', 'delivered_at', 'cancelled_at',
] as const

function hasFields(value: unknown, fields: readonly string[]): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value) &&
    Object.keys(value).length === fields.length && fields.every((field) => Object.hasOwn(value, field))
}

function isTimestamp(value: unknown): value is string {
  if (typeof value !== 'string' || !/^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$/.test(value)) return false
  const date = new Date(value)
  return Number.isFinite(date.getTime()) && date.toISOString() === value.replace('Z', '.000Z')
}

function isOrder(value: unknown): value is OrderFacts {
  if (!hasFields(value, ORDER_FIELDS)) return false
  if (typeof value.order_id !== 'string' || !ORDER_ID.test(value.order_id)) return false
  if (typeof value.status !== 'string' || !['pending', 'shipped', 'delivered', 'cancelled'].includes(value.status)) return false
  if (!((value.region === 'SG' && value.currency === 'SGD') || (value.region === 'MY' && value.currency === 'MYR'))) return false
  if (typeof value.amount !== 'string' || !/^(?:0|[1-9][0-9]{0,4})\.[0-9]{2}$/.test(value.amount)) return false
  if (!isTimestamp(value.created_at) || !isTimestamp(value.promised_at)) return false
  if (value.created_at < WINDOW_START || value.created_at >= AS_OF || value.promised_at <= value.created_at) return false
  if (Date.parse(value.promised_at) - Date.parse(value.created_at) > 7 * 24 * 60 * 60 * 1000) return false
  for (const [field, state] of [['delivered_at', 'delivered'], ['cancelled_at', 'cancelled']] as const) {
    const timestamp = value[field]
    if (value.status === state) {
      if (!isTimestamp(timestamp) || timestamp < value.created_at || timestamp >= AS_OF) return false
    } else if (timestamp !== null) return false
  }
  return true
}

function isOrderResponse(value: unknown, requestedId: string): value is OrderResponse {
  if (!hasFields(value, [
    'request_id', 'scope', 'synthetic', 'model', 'identity_mode', 'dataset_version',
    'as_of', 'order', 'evidence', 'answer',
  ])) return false
  if (typeof value.request_id !== 'string' || !UUID.test(value.request_id)) return false
  if (value.scope !== 'development-only' || value.synthetic !== true || value.model !== 'fake' || value.identity_mode !== 'development') return false
  if (value.dataset_version !== DATASET_VERSION || value.as_of !== AS_OF || !isOrder(value.order)) return false
  if (value.order.order_id !== requestedId || !Array.isArray(value.evidence) || value.evidence.length !== 1) return false
  const evidence: unknown = value.evidence[0]
  if (!hasFields(evidence, ['evidence_id', 'record_id', 'source', 'source_sha256', 'dataset_version', 'as_of', 'facts'])) return false
  const evidenceId = `order:${requestedId}`
  if (evidence.evidence_id !== evidenceId || evidence.record_id !== requestedId || evidence.source !== 'synthetic-orders') return false
  if (typeof evidence.source_sha256 !== 'string' || !SOURCE_HASH.test(evidence.source_sha256)) return false
  if (evidence.dataset_version !== value.dataset_version || evidence.as_of !== value.as_of || !isOrder(evidence.facts)) return false
  const order = value.order
  const facts = evidence.facts
  if (!ORDER_FIELDS.every((field) => order[field] === facts[field])) return false
  if (!hasFields(value.answer, ['text', 'evidence_ids'])) return false
  if (typeof value.answer.text !== 'string' || !value.answer.text.trim() || value.answer.text.length > MAX_ANSWER_LENGTH) return false
  return Array.isArray(value.answer.evidence_ids) && value.answer.evidence_ids.length === 1 && value.answer.evidence_ids[0] === evidenceId
}

export function isOrderId(value: string): boolean {
  return ORDER_ID.test(value)
}

export async function fetchOrder(orderId: string, signal: AbortSignal): Promise<OrderResponse> {
  if (!isOrderId(orderId)) throw new OrderLookupError('invalid')
  const response = await observedFetch('demo_order', `/api/orders/${encodeURIComponent(orderId)}`, {
    headers: { Accept: 'application/json' },
    signal,
    cache: 'no-store',
    credentials: 'omit',
  })
  if (!response.ok) {
    const kind: LookupFailure = response.status === 404 ? 'unavailable'
      : response.status === 400 ? 'invalid'
        : response.status === 403 ? 'access'
          : response.status === 503 ? 'answer' : 'network'
    throw new OrderLookupError(kind)
  }
  if (response.status !== 200) throw new OrderLookupError('malformed')
  let body: unknown
  try {
    body = await response.json()
  } catch {
    throw new OrderLookupError('malformed')
  }
  if (!isOrderResponse(body, orderId)) throw new OrderLookupError('malformed')
  return body
}
