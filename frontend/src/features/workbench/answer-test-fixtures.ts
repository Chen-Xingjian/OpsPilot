import type { AnswerResponse } from './answer-api'
import { sampleEvidence, viewer } from './test-fixtures'

export function sampleAnswer(): AnswerResponse {
  const source = sampleEvidence().passages[0]!
  const evidence = ['P01', 'P02'].map((location, index) => ({
    evidence_id: `policy:${source.document_id}:2:${location}`,
    document_id: source.document_id, version: 2, citation_location: location,
    content: index === 0 ? source.content : 'A proposed follow-up still requires confirmation. No ticket has been created.',
    content_sha256: source.content_sha256, source_sha256: source.source_sha256,
    title: source.title, source_path: source.source_path,
    source_start_line: 9 + index * 4, source_end_line: 11 + index * 4,
    region: source.region, valid_from: source.valid_from, valid_to: null,
  }))
  const citationIds = evidence.map((item) => item.evidence_id)
  return {
    contract_version: 'order-answer-v1', identity: { ...viewer }, order: sampleEvidence().order,
    observed_at: '2026-10-14T12:00:00+00:00',
    finding: { code: 'follow_up_available', reason: 'The undelivered order meets the 12-hour waiting threshold.', ruleset_version: 'synthetic-delay-v1', elapsed_seconds: 3585600, threshold_seconds: 43200, citation_ids: citationIds },
    evidence,
    template: { text: 'The order is shipped and has no recorded delivery. A follow-up may be proposed; no ticket was created.', citation_ids: [...citationIds] },
    model_draft: { status: 'not_requested', text: null, citation_ids: [], model_id: null, prompt_version: 'supported-claims-v1', attempts: 0, elapsed_ms: 0, input_tokens: null, output_tokens: null, cost_status: 'not_incurred' },
    limitations: ['Synthetic policy and order data; no carrier investigation has been performed.'],
    next_step: { kind: 'proposed_follow_up', text: 'Review the proposed follow-up with a person before any later confirmation.' },
    effects_performed: false,
  }
}
export function generatedAnswer(): AnswerResponse {
  const answer = sampleAnswer()
  answer.model_draft = { ...answer.model_draft, status: 'generated', text: 'This shipped order has no recorded delivery. A follow-up can be proposed, but none has been created.', citation_ids: [...answer.finding.citation_ids], model_id: 'test-provider:test-model', attempts: 1, elapsed_ms: 18.5, input_tokens: 120, output_tokens: 36, cost_status: 'unverified' }
  return answer
}
export function gapAnswer(): AnswerResponse {
  const answer = sampleAnswer()
  answer.finding = { code: 'insufficient_evidence', reason: 'No mapped applicable policy supports this question.', ruleset_version: 'synthetic-delay-v1', elapsed_seconds: null, threshold_seconds: null, citation_ids: [] }
  answer.evidence = []
  answer.template = { text: 'The order facts are available, but no supported policy conclusion can be drawn.', citation_ids: [] }
  answer.next_step = { kind: 'manual_review', text: 'Ask an authorized person to inspect the policy gap.' }
  return answer
}
