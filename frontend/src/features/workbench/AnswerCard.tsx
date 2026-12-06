import type { AnswerEvidence, AnswerResponse, ModelDraft } from './answer-api'

function date(value: string): string { return `${value.slice(0, 10)} ${value.slice(11, 19)} UTC` }
const findings = {
  informational: 'Delivery information',
  follow_up_available: 'Follow-up can be proposed',
  insufficient_evidence: 'More evidence is needed',
}
const draftMessages: Record<ModelDraft['status'], [string, string]> = {
  not_requested: ['Model draft not requested', 'The explanation shown here uses a server template. No model call was requested.'],
  not_configured: ['Model draft is not configured', 'No model provider is enabled for this environment. The server template and rule finding remain available.'],
  not_started: ['Model request was not started', 'A local provider check, capacity limit or configured budget guard prevented dispatch. The server template remains available; no model request was started.'],
  skipped: ['Model draft was skipped', 'The available evidence does not support a model draft. Read the finding and limitations before proceeding.'],
  generated: ['Model-assisted draft', 'A model arranged supported wording. This draft does not decide eligibility or perform an action.'],
  rejected: ['Model draft could not be verified', 'The draft failed the server checks and is not displayed. Use the server template and original evidence.'],
  timeout: ['Model draft timed out', 'The model did not finish within its allowed time. No model draft is displayed; the server template remains available.'],
  unavailable: ['Model draft is unavailable', 'The model request failed. No model draft is displayed; the server template remains available.'],
}

function Citations({ ids, evidence, label }: { ids: string[]; evidence: AnswerEvidence[]; label: string }) {
  if (ids.length === 0) return null
  return <nav aria-label={label}><ul className="answer-citations">{ids.map((id) => {
    const index = evidence.findIndex((item) => item.evidence_id === id)
    const item = evidence[index]
    if (!item) return null
    return <li key={id}><a href={`#answer-passage-${index + 1}`} onClick={() => { document.getElementById(`answer-passage-${index + 1}`)?.focus() }}>
      {item.title} · Version {item.version} · {item.citation_location}
    </a></li>
  })}</ul></nav>
}

export function AnswerCard({ result }: { result: AnswerResponse }) {
  const { order, finding, evidence, model_draft: draft } = result
  const [draftTitle, draftDescription] = draftMessages[draft.status]
  return <>
    <section className="workbench-facts" aria-labelledby="answer-facts-title">
      <span className="eyebrow">Order facts</span><h3 id="answer-facts-title">{order.id}</h3>
      <p className="answer-observed">Observed at <time dateTime={result.observed_at}>{date(result.observed_at)}</time>. Facts and policy applicability use this server observation time.</p>
      <dl className="fact-grid">
        <div><dt>Status</dt><dd>{order.status}</dd></div>
        <div><dt>Amount</dt><dd className="order-amount">{order.currency} {order.amount}</dd></div>
        <div><dt>Region</dt><dd>{order.region === 'SG' ? 'Singapore' : 'Malaysia'}</dd></div>
        <div><dt>Created</dt><dd>{date(order.created_at)}</dd></div>
        <div><dt>Promised</dt><dd>{date(order.promised_at)}</dd></div>
        <div><dt>Delivered</dt><dd>{order.delivered_at ? date(order.delivered_at) : 'No delivery recorded'}</dd></div>
        <div><dt>Cancelled</dt><dd>{order.cancelled_at ? date(order.cancelled_at) : 'No cancellation recorded'}</dd></div>
      </dl>
    </section>
    <section className="answer-section answer-finding" aria-labelledby="answer-finding-title">
      <span className="eyebrow">Server rule finding</span><h3 id="answer-finding-title">{findings[finding.code]}</h3>
      <p>{finding.reason}</p><p className="answer-explanation">This finding comes from a fixed server rule, not a model decision.</p>
      <dl className="fact-grid">
        {finding.elapsed_seconds !== null && <div><dt>Time relative to promise</dt><dd>{finding.elapsed_seconds} seconds {finding.elapsed_seconds < 0 ? '(negative means before the promise)' : '(at or after the promise)'}</dd></div>}
        {finding.threshold_seconds !== null && <div><dt>Policy waiting threshold</dt><dd>{finding.threshold_seconds} seconds ({finding.threshold_seconds / 3600} hours)</dd></div>}
      </dl>
      <Citations ids={finding.citation_ids} evidence={evidence} label="Rule finding citations" />
      <details className="source-details"><summary>Rule verification details</summary><p>Ruleset version: <code>{finding.ruleset_version}</code></p></details>
    </section>
    <section className="answer-section" aria-labelledby="answer-template-title">
      <span className="eyebrow">Deterministic explanation</span><h3 id="answer-template-title">Server template</h3>
      <p className="answer-text">{result.template.text}</p>
      <Citations ids={result.template.citation_ids} evidence={evidence} label="Template citations" />
    </section>
    <section className="answer-section" aria-labelledby="answer-draft-title">
      <span className="eyebrow">Optional model wording</span><h3 id="answer-draft-title">{draftTitle}</h3><p>{draftDescription}</p>
      {draft.status === 'generated' && <><p className="answer-text">{draft.text}</p><Citations ids={draft.citation_ids} evidence={evidence} label="Model draft citations" /></>}
      {draft.attempts === 1 && <details className="source-details"><summary>Model attempt details</summary><dl>
        <div><dt>Model</dt><dd>{draft.model_id}</dd></div><div><dt>Prompt version</dt><dd>{draft.prompt_version}</dd></div>
        <div><dt>Attempts</dt><dd>{draft.attempts}</dd></div><div><dt>Elapsed time</dt><dd>{draft.elapsed_ms} milliseconds</dd></div>
        <div><dt>Usage</dt><dd>{draft.input_tokens === null ? 'Input usage unavailable' : `${draft.input_tokens} input tokens`} · {draft.output_tokens === null ? 'Output usage unavailable' : `${draft.output_tokens} output tokens`}</dd></div>
        <div><dt>Cost</dt><dd>Unverified; no cost claim is available.</dd></div>
      </dl></details>}
    </section>
    <section className="answer-section" aria-labelledby="answer-limits-title">
      <h3 id="answer-limits-title">Limitations and next step</h3>
      {result.limitations.length > 0 ? <ul>{result.limitations.map((limit, index) => <li key={index}>{limit}</li>)}</ul> : <p>No additional evidence limitation was reported for this bounded finding.</p>}
      <p><strong>{result.next_step.kind === 'proposed_follow_up' ? 'Proposed next step' : result.next_step.kind === 'manual_review' ? 'Human review needed' : 'Informational next step'}:</strong> {result.next_step.text}</p>
      <p className="answer-explanation">No ticket was created, no refund was issued and no customer action was performed.</p>
    </section>
    <section className="workbench-sources" aria-labelledby="answer-sources-title">
      <span className="eyebrow">Check the supporting policy</span><h3 id="answer-sources-title" tabIndex={-1}>Policy evidence</h3>
      {evidence.length === 0 ? <p>No applicable supporting policy is included. The evidence gap must not be treated as permission to act.</p> : evidence.map((item, index) => <section key={item.evidence_id} className="policy-passage" id={`answer-passage-${index + 1}`} aria-labelledby={`answer-passage-title-${index + 1}`} tabIndex={-1}>
        <span className="eyebrow">Evidence {index + 1}</span><h3 id={`answer-passage-title-${index + 1}`}>{item.title}</h3>
        <p className="passage-location">Version {item.version} · {item.citation_location} · Lines {item.source_start_line}–{item.source_end_line}</p>
        <blockquote>{item.content}</blockquote><dl className="evidence-details">
          <div><dt>Document</dt><dd>{item.document_id}</dd></div><div><dt>Source file</dt><dd>{item.source_path}</dd></div>
          <div><dt>Effective from</dt><dd>{date(item.valid_from)}</dd></div><div><dt>Effective until</dt><dd>{item.valid_to ? date(item.valid_to) : 'No end date'}</dd></div>
        </dl><details className="source-details"><summary>Verification details for evidence {index + 1}</summary><dl>
          <div><dt>Evidence reference</dt><dd>{item.evidence_id}</dd></div><div><dt>Source SHA-256 checksum</dt><dd><code>{item.source_sha256}</code></dd></div>
          <div><dt>Passage SHA-256 checksum</dt><dd><code>{item.content_sha256}</code></dd></div>
        </dl></details><a className="back-to-citations" href="#answer-sources-title" onClick={() => { document.getElementById('answer-sources-title')?.focus() }}>Back to policy evidence</a>
      </section>)}
    </section>
  </>
}
