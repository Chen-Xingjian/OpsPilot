import type { EvidenceResponse } from './api'

export const viewer = { user_id: 'syn-actor-a-01', org_id: 'syn-org-a', role: 'service' as const }
export const sessionIdentity = { ...viewer, csrf_token: 'c'.repeat(64) }
export function sampleEvidence(): EvidenceResponse {
  return {
    order: { id: 'syn-order-000035', status: 'shipped', region: 'SG', currency: 'SGD', amount: '123.45', created_at: '2026-09-01T00:00:00+00:00', promised_at: '2026-09-03T00:00:00+00:00', delivered_at: null, cancelled_at: null },
    identity: { ...viewer },
    mode: 'local_lexical_vector_baseline',
    generation_status: 'not_run',
    passages: [{
      "index_id": `n10-${"a".repeat(48)}`,
      "document_id": "syn-policy-a-01",
      "version": 2,
      "ordinal": 1,
      "content": "## P01\n\nFor syn-org-a SG orders, an authorized delay inquiry is eligible for a proposed follow-up once an undelivered, non-cancelled order is at least 12 hours past promised_at at the stated observation time. This version reduces the earlier 24-hour waiting threshold to 12 hours. A negative or shorter elapsed interval supports a factual status answer, not an escalation promise.",
      "content_sha256": "a".repeat(64),
      "citation_location": "P01",
      "source_start_line": 9,
      "source_end_line": 11,
      "title": "SG delivery delay triage: 12-hour follow-up threshold",
      "source_path": "policies/syn-policy-a-01-v2.md",
      "source_sha256": `sha256:${"b".repeat(64)}`,
      "valid_from": "2026-09-15T00:00:00+00:00",
      "valid_to": null,
      "region": "SG",
      "distance": 0.38122852928808504,
      "embedding_model": "sha256-word-count-v1",
      "observed_at": "2026-10-14T12:00:00+00:00"
}],
  }
}
