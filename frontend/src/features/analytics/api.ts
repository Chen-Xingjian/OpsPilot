import { observedFetch } from '../../observability/client'
import type { SessionIdentity } from '../auth/api'

export interface AnalyticsRequest { region: 'SG' | 'MY'; baseline_start: string; baseline_end: string; current_start: string; current_end: string }
export interface DailyMetric { day: string; eligible_orders: number; delayed_orders: number; delay_rate: string | null }
export interface PeriodMetric { start: string; end: string; eligible_orders: number; delayed_orders: number; delay_rate: string | null; status: 'available' | 'small_cohort' | 'no_data'; daily: DailyMetric[] }
export interface GuidanceEvidence { citation_id: string; document_id: string; version: number; title: string; citation_location: string; content: string; source_path: string; source_sha256: string; source_start_line: number; source_end_line: number }
export interface AnalyticsResponse {
  schema_version: 'service-metrics-v1'; metric: 'delayed_order_rate'; identity: Pick<SessionIdentity, 'user_id' | 'org_id' | 'role'>
  scope: 'own_orders' | 'organization_aggregate'; region: 'SG' | 'MY'; currency: 'SGD' | 'MYR'; group_by: 'day'; cutoff: '2026-10-01T00:00:00Z'
  data: { dataset_version: 'synthetic-commerce-v1'; source_manifest_sha256: string; snapshot_sha256: string; basis: 'current_scoped_database' }
  baseline: PeriodMetric; current: PeriodMetric; change_percentage_points: string | null; comparison_status: 'comparable' | 'small_cohort' | 'no_data'; limitations: string[]
  guidance: { status: 'limited_scope_guidance' | 'evidence_gap'; suggestions: { text: string; citation_ids: string[] }[]; evidence: GuidanceEvidence[]; message: string }; model_status: 'not_used'
}
export type AnalyticsFailure = 'invalid' | 'signedout' | 'forbidden' | 'unavailable' | 'malformed' | 'identity' | 'network' | 'timeout'
export class AnalyticsError extends Error { constructor(readonly kind: AnalyticsFailure) { super('The analytical response could not be verified.') } }
const DAY = 86400000
const MAX_COHORT_ROWS = 10000
export const DEFAULT_REQUEST: AnalyticsRequest = { region: 'SG', baseline_start: '2026-09-01', baseline_end: '2026-09-08', current_start: '2026-09-08', current_end: '2026-09-15' }
function fields(value: unknown, names: string[]): value is Record<string, unknown> { return typeof value === 'object' && value !== null && !Array.isArray(value) && Object.keys(value).length === names.length && names.every((key) => Object.hasOwn(value, key)) }
function boundedText(value: unknown, maximum: number): value is string { return typeof value === 'string' && value.trim().length > 0 && value.length <= maximum }
function date(value: unknown): value is string { return typeof value === 'string' && /^2026-(?:09|10)-[0-3][0-9]$/.test(value) && Number.isFinite(Date.parse(value)) && new Date(value).toISOString().slice(0, 10) === value }
function count(value: unknown): value is number { return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 }
function digest(value: unknown): value is string { return typeof value === 'string' && /^sha256:[0-9a-f]{64}$/.test(value) }
export function validAnalyticsRequest(value: AnalyticsRequest): boolean {
  if (!['SG', 'MY'].includes(value.region) || ![value.baseline_start, value.baseline_end, value.current_start, value.current_end].every(date)) return false
  const [bs, be, cs, ce] = [value.baseline_start, value.baseline_end, value.current_start, value.current_end].map(Date.parse) as [number, number, number, number]
  return bs >= Date.parse('2026-09-01') && cs >= Date.parse('2026-09-01') && be <= Date.parse('2026-10-01') && ce <= Date.parse('2026-10-01') && be > bs && ce > cs && be - bs === ce - cs && be - bs <= 31 * DAY && (be <= cs || ce <= bs)
}
function decimal(numerator: bigint, denominator: bigint, factor: bigint): string {
  const negative = numerator < 0n, absolute = negative ? -numerator : numerator
  const scaled = (absolute * factor * 2n + denominator) / (2n * denominator)
  return `${negative && scaled !== 0n ? '-' : ''}${scaled / 1000000n}.${String(scaled % 1000000n).padStart(6, '0')}`
}
function rate(delayed: number, eligible: number): string | null { return eligible === 0 ? null : decimal(BigInt(delayed), BigInt(eligible), 1000000n) }
function metric(value: Record<string, unknown>): boolean { return count(value.eligible_orders) && count(value.delayed_orders) && value.eligible_orders <= MAX_COHORT_ROWS && value.delayed_orders <= value.eligible_orders && value.delay_rate === rate(value.delayed_orders, value.eligible_orders) }
function period(value: unknown, start: string, end: string): value is PeriodMetric {
  if (!fields(value, ['start', 'end', 'eligible_orders', 'delayed_orders', 'delay_rate', 'status', 'daily']) || value.start !== start || value.end !== end || !metric(value)) return false
  if (!Array.isArray(value.daily) || value.daily.length !== (Date.parse(end) - Date.parse(start)) / DAY || value.daily.length > 31) return false
  let eligible = 0, delayed = 0
  for (const [index, item] of value.daily.entries()) {
    if (!fields(item, ['day', 'eligible_orders', 'delayed_orders', 'delay_rate']) || item.day !== new Date(Date.parse(start) + index * DAY).toISOString().slice(0, 10) || !metric(item)) return false
    eligible += item.eligible_orders as number; delayed += item.delayed_orders as number
    if (!Number.isSafeInteger(eligible) || !Number.isSafeInteger(delayed)) return false
  }
  return value.eligible_orders === eligible && value.delayed_orders === delayed && value.status === (eligible === 0 ? 'no_data' : eligible < 20 ? 'small_cohort' : 'available')
}
function evidence(value: unknown): value is GuidanceEvidence {
  if (!fields(value, ['citation_id', 'document_id', 'version', 'title', 'citation_location', 'content', 'source_path', 'source_sha256', 'source_start_line', 'source_end_line'])) return false
  if (!boundedText(value.document_id, 64) || !/^[A-Za-z0-9_-]+$/.test(value.document_id) || !count(value.version) || value.version < 1 || value.version > 1000000) return false
  if (!boundedText(value.citation_id, 128) || !boundedText(value.citation_location, 16) || !/^P[0-9]{2,6}$/.test(value.citation_location) || value.citation_id !== `policy:${value.document_id}:${value.version}:${value.citation_location}`) return false
  return boundedText(value.title, 200) && boundedText(value.content, 2000) && boundedText(value.source_path, 200) && digest(value.source_sha256) && count(value.source_start_line) && value.source_start_line >= 1 && count(value.source_end_line) && value.source_end_line >= value.source_start_line && value.source_end_line <= 1000000
}
function response(value: unknown, request: AnalyticsRequest, identity: SessionIdentity): value is AnalyticsResponse {
  if (!fields(value, ['schema_version', 'metric', 'identity', 'scope', 'region', 'currency', 'group_by', 'cutoff', 'data', 'baseline', 'current', 'change_percentage_points', 'comparison_status', 'limitations', 'guidance', 'model_status'])) return false
  if (value.schema_version !== 'service-metrics-v1' || value.metric !== 'delayed_order_rate' || value.group_by !== 'day' || value.cutoff !== '2026-10-01T00:00:00Z' || value.model_status !== 'not_used') return false
  if (!fields(value.identity, ['user_id', 'org_id', 'role'])) return false
  if (value.identity.user_id !== identity.user_id || value.identity.org_id !== identity.org_id || value.identity.role !== identity.role || value.scope !== (identity.role === 'service' ? 'own_orders' : 'organization_aggregate')) throw new AnalyticsError('identity')
  if (value.region !== request.region || value.currency !== (request.region === 'SG' ? 'SGD' : 'MYR')) return false
  if (!fields(value.data, ['dataset_version', 'source_manifest_sha256', 'snapshot_sha256', 'basis']) || value.data.dataset_version !== 'synthetic-commerce-v1' || value.data.basis !== 'current_scoped_database' || !digest(value.data.source_manifest_sha256) || !digest(value.data.snapshot_sha256)) return false
  if (!period(value.baseline, request.baseline_start, request.baseline_end) || !period(value.current, request.current_start, request.current_end)) return false
  const baseline = value.baseline, current = value.current
  if (baseline.eligible_orders + current.eligible_orders > MAX_COHORT_ROWS) return false
  const noData = !baseline.eligible_orders || !current.eligible_orders
  const expectedChange = noData ? null : decimal(BigInt(current.delayed_orders) * BigInt(baseline.eligible_orders) - BigInt(baseline.delayed_orders) * BigInt(current.eligible_orders), BigInt(current.eligible_orders) * BigInt(baseline.eligible_orders), 100000000n)
  if (value.change_percentage_points !== expectedChange || value.comparison_status !== (noData ? 'no_data' : baseline.eligible_orders < 20 || current.eligible_orders < 20 ? 'small_cohort' : 'comparable')) return false
  if (!Array.isArray(value.limitations) || value.limitations.length < 1 || value.limitations.length > 8 || !value.limitations.every((item) => boundedText(item, 500))) return false
  const guidance = value.guidance
  if (!fields(guidance, ['status', 'suggestions', 'evidence', 'message']) || !boundedText(guidance.message, 500) || !Array.isArray(guidance.evidence) || guidance.evidence.length > 6 || !guidance.evidence.every(evidence) || !Array.isArray(guidance.suggestions) || guidance.suggestions.length > 4) return false
  const citations: GuidanceEvidence[] = guidance.evidence
  const ids = new Set(citations.map((item) => item.citation_id))
  if (ids.size !== citations.length) return false
  for (const item of guidance.suggestions) {
    if (!fields(item, ['text', 'citation_ids']) || !boundedText(item.text, 500) || !Array.isArray(item.citation_ids) || item.citation_ids.length < 1 || item.citation_ids.length > 6 || new Set(item.citation_ids).size !== item.citation_ids.length || !item.citation_ids.every((id) => typeof id === 'string' && ids.has(id))) return false
  }
  return guidance.status === 'evidence_gap' ? citations.length === 0 && guidance.suggestions.length === 0 : guidance.status === 'limited_scope_guidance' && citations.length > 0 && guidance.suggestions.length > 0
}
export async function fetchAnalytics(request: AnalyticsRequest, identity: SessionIdentity, signal: AbortSignal): Promise<AnalyticsResponse> {
  if (!validAnalyticsRequest(request)) throw new AnalyticsError('invalid')
  const params = new URLSearchParams({ metric: 'delayed_order_rate', group_by: 'day', ...request })
  const result = await observedFetch('analytics', `/api/analytics/service-metrics?${params}`, { signal, method: 'GET', credentials: 'same-origin', cache: 'no-store', redirect: 'error', headers: { Accept: 'application/json' } })
  if (result.status !== 200) throw new AnalyticsError(result.status === 401 ? 'signedout' : result.status === 403 ? 'forbidden' : result.status === 422 ? 'invalid' : 'unavailable')
  let body: unknown
  try {
    const raw = await result.text()
    if (raw.length > 131072) throw new Error('Response limit exceeded')
    body = JSON.parse(raw)
  } catch { throw new AnalyticsError('malformed') }
  if (signal.aborted) throw new AnalyticsError('network')
  if (!response(body, request, identity)) throw new AnalyticsError('malformed')
  return body
}
export function ratePercent(value: string | null): string {
  if (value === null) return 'Unknown — no eligible orders'
  const units = BigInt(value.replace('.', ''))
  return `${units / 10000n}.${String(units % 10000n).padStart(4, '0')}%`
}
