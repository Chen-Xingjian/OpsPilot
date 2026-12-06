import type { SessionIdentity } from '../auth/api'
import type { AnalyticsResponse, PeriodMetric } from './api'
export const analyticsIdentity: SessionIdentity = { user_id: 'syn-actor-a-01', org_id: 'syn-org-a', role: 'service', csrf_token: 'a'.repeat(64) }
export function samplePeriod(start: string, eligible = 28, delayed = 7): PeriodMetric {
  const days = Array.from({ length: 7 }, (_, index) => new Date(Date.parse(start) + index * 86400000).toISOString().slice(0, 10))
  return { start, end: new Date(Date.parse(start) + 7 * 86400000).toISOString().slice(0, 10), eligible_orders: eligible, delayed_orders: delayed, delay_rate: eligible === 0 ? null : (delayed / eligible).toFixed(6), status: eligible === 0 ? 'no_data' : eligible < 20 ? 'small_cohort' : 'available', daily: days.map((day, index) => ({ day, eligible_orders: index === 0 ? eligible : 0, delayed_orders: index === 0 ? delayed : 0, delay_rate: index === 0 && eligible > 0 ? (delayed / eligible).toFixed(6) : null })) }
}
export function sampleAnalytics(identity: SessionIdentity = analyticsIdentity): AnalyticsResponse {
  return {
    schema_version: 'service-metrics-v1', metric: 'delayed_order_rate', identity: { user_id: identity.user_id, org_id: identity.org_id, role: identity.role }, scope: identity.role === 'service' ? 'own_orders' : 'organization_aggregate', region: 'SG', currency: 'SGD', group_by: 'day', cutoff: '2026-10-01T00:00:00Z',
    data: { dataset_version: 'synthetic-commerce-v1', source_manifest_sha256: `sha256:${'b'.repeat(64)}`, snapshot_sha256: `sha256:${'c'.repeat(64)}`, basis: 'current_scoped_database' }, baseline: samplePeriod('2026-09-01'), current: samplePeriod('2026-09-08', 28, 14), change_percentage_points: '25.000000', comparison_status: 'comparable', limitations: ['Synthetic records describe historical promised-date cohorts, not a causal intervention.'],
    guidance: { status: 'limited_scope_guidance', message: 'Only permitted scope and version guidance is available.', suggestions: [{ text: 'Check the documented scope before investigating.', citation_ids: ['policy:syn-policy-a-05:1:P01'] }], evidence: [{ citation_id: 'policy:syn-policy-a-05:1:P01', document_id: 'syn-policy-a-05', version: 1, title: 'General operations scope', citation_location: 'P01', content: 'Check the organization and region before using this guidance.', source_path: 'data/policies/syn-policy-a-05.md', source_sha256: `sha256:${'d'.repeat(64)}`, source_start_line: 9, source_end_line: 11 }] }, model_status: 'not_used',
  }
}
