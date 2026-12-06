import type { TicketOutcome, TicketProposal } from './ticket-api'

export const runId = 'run-test-001'
export const orderId = 'syn-order-000035'
export const defaultSummary = 'Please review the delivery delay for this order.'
export function sampleProposal(summary = defaultSummary): TicketProposal {
  return {
    schema_version: 'mock-ticket-v1', run_id: runId, status: 'proposal', draft_id: 'draft-test-001', confirmation_id: 'confirmation-test-001', confirmation_token: 't'.repeat(43), payload_hash: 'b'.repeat(64), expires_at: new Date(Date.now() + 300000).toISOString(), simulation: true,
    payload: { order_id: orderId, category: 'delivery_follow_up', summary },
    evidence: { ruleset_version: 'synthetic-delay-v1', citation_ids: ['policy:syn-policy-a-01:2:P01', 'policy:syn-policy-a-01:2:P02'], fingerprint: 'c'.repeat(64) },
  }
}
export function sampleOutcome(status: TicketOutcome['status'] = 'proposal', draftId: string | null = null): TicketOutcome {
  return { schema_version: 'mock-ticket-v1', run_id: runId, status, simulation: true, ticket_id: status === 'committed' ? 'ticket-test-001' : null, draft_id: status === 'committed' ? 'draft-test-001' : draftId }
}
