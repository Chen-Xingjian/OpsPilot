import { useEffect, useRef, useState } from 'react'
import { fetchSession } from '../auth/api'
import type { SessionIdentity, SessionStatus } from '../auth/api'
import { sameViewer, validRequest } from './api'
import { cancelTicketRun, confirmTicket, fetchTicketOutcome, previewTicket, startTicketRun, TicketError, validRunId, validSummary } from './ticket-api'
import type { TicketFailure, TicketOutcome, TicketProposal } from './ticket-api'

const messages: Record<TicketFailure, string> = {
  invalid: 'Check the order ID, policy question and one-line summary. The summary must contain 1–500 characters without outer spaces.',
  signedout: 'Your session ended. Sign in again before checking the saved outcome.',
  forbidden: 'This account cannot perform the operation. No successful ticket result has been verified.',
  unknown: 'This run or order is unavailable to the current account.',
  conflict: 'The draft, policy or run changed. Check the saved outcome. If the run still needs confirmation, prepare a new preview.',
  expired: 'This confirmation expired. Check the saved outcome before preparing a new preview.',
  draft_limit: 'This run has reached its eight-preview limit. Keep its run ID, cancel it if still waiting, then reload the page and prepare a new run.',
  limit: 'This account has reached the active-run limit. Complete or cancel an existing run before trying again.',
  unavailable: 'The service is unavailable. Keep the run ID and check its saved outcome when the service returns.',
  malformed: 'The response could not be verified. No ticket creation is claimed. Check the saved outcome.',
  identity: 'Your session changed. Previous draft and confirmation details have been cleared.',
  timeout: 'This page stopped waiting after 30 seconds. Server processing may continue. Keep the run ID and check the saved outcome.',
  stopped: 'Waiting stopped. Server processing may continue. Keep the run ID and check the saved outcome.',
  network: 'The request could not finish. Its server outcome is unknown. Keep the run ID and check the saved outcome before starting another run.',
}
function delay(signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const abort = () => { window.clearTimeout(timer); reject(new TicketError('network')) }
    const timer = window.setTimeout(() => { signal.removeEventListener('abort', abort); resolve() }, 1000)
    signal.addEventListener('abort', abort, { once: true })
    if (signal.aborted) abort()
  })
}
async function poll(runId: string, signal: AbortSignal): Promise<TicketOutcome> {
  for (let attempt = 0; ; attempt += 1) {
    const result = await fetchTicketOutcome(runId, signal)
    if (!['queued', 'running'].includes(result.status) || attempt === 14) return result
    await delay(signal)
  }
}
interface Props {
  identity: SessionIdentity
  orderId: string
  query: string
  onSessionChange: (value: SessionStatus | { state: 'unavailable' }) => void
}
export function TicketWorkflow({ identity, orderId, query, onSessionChange }: Props) {
  const [runId, setRunId] = useState('')
  const [recoveryId, setRecoveryId] = useState('')
  const [summary, setSummary] = useState('Please review the delivery delay for this order.')
  const [outcome, setOutcome] = useState<TicketOutcome | null>(null)
  const [proposal, setProposal] = useState<TicketProposal | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<TicketFailure | null>(null)
  const [expired, setExpired] = useState(false)
  const [confirmationSent, setConfirmationSent] = useState(false)
  const active = useRef<AbortController | null>(null)
  const sequence = useRef(0)
  const startKey = useRef<string | null>(null)
  const confirmKey = useRef<string | null>(null)
  const heading = useRef<HTMLHeadingElement | null>(null)

  useEffect(() => () => { sequence.current += 1; active.current?.abort() }, [])
  useEffect(() => {
    if (!proposal) return
    const timer = window.setTimeout(() => setExpired(true), Math.max(0, Date.parse(proposal.expires_at) - Date.now()))
    return () => window.clearTimeout(timer)
  }, [proposal])
  useEffect(() => { if (proposal || outcome || error) heading.current?.focus() }, [proposal, outcome, error])

  async function operate<T>(operation: (current: SessionIdentity, signal: AbortSignal) => Promise<T>, apply: (value: T) => void) {
    if (active.current) return
    const controller = new AbortController(), current = ++sequence.current
    active.current = controller
    setBusy(true); setError(null)
    const timer = window.setTimeout(() => {
      if (current !== sequence.current) return
      sequence.current += 1; controller.abort(); active.current = null; setBusy(false); setError('timeout')
    }, 30000)
    function available() { return current === sequence.current && !controller.signal.aborted }
    async function verify(): Promise<SessionIdentity> {
      let value: SessionStatus
      try { value = await fetchSession(controller.signal) } catch {
        if (available()) onSessionChange({ state: 'unavailable' })
        throw new TicketError('identity')
      }
      if (!available()) throw new TicketError('network')
      if (value.state !== 'signedin') { onSessionChange(value); throw new TicketError('signedout') }
      if (!sameViewer(identity, value.identity) || value.identity.csrf_token !== identity.csrf_token) {
        onSessionChange({ state: 'unavailable' }); throw new TicketError('identity')
      }
      return value.identity
    }
    try {
      const currentIdentity = await verify()
      const value = await operation(currentIdentity, controller.signal)
      if (!available()) return
      await verify()
      if (available()) apply(value)
    } catch (failure) {
      if (!available()) return
      const kind = failure instanceof TicketError ? failure.kind : 'network'
      if (kind === 'signedout') onSessionChange({ state: 'signedout' })
      else if (kind === 'identity') onSessionChange({ state: 'unavailable' })
      else {
        if (kind === 'expired' || kind === 'conflict') { setProposal(null); confirmKey.current = null; setConfirmationSent(false) }
        setError(kind)
      }
    } finally {
      window.clearTimeout(timer)
      if (available()) { active.current = null; setBusy(false) }
    }
  }
  function showOutcome(value: TicketOutcome) {
    setOutcome(value)
    if (value.status === 'committed' || value.status === 'failed' || value.status === 'cancelled') {
      setProposal(null); confirmKey.current = null
    }
  }
  function start() {
    if (!validRequest(orderId, query)) { setError('invalid'); return }
    startKey.current ??= crypto.randomUUID()
    const key = startKey.current
    void operate(async (current, signal) => {
      const value = await startTicketRun(orderId, query, key, current, signal)
      if (!signal.aborted) { setRunId(value.run_id); setRecoveryId(value.run_id) }
      return poll(value.run_id, signal)
    }, showOutcome)
  }
  function preview() {
    if (!validSummary(summary)) { setError('invalid'); return }
    setProposal(null); confirmKey.current = null; setExpired(false)
    void operate((current, signal) => previewTicket(runId, orderId, summary, current, signal), (value) => {
      setProposal(value); setExpired(Date.parse(value.expires_at) <= Date.now()); setConfirmationSent(false); confirmKey.current = crypto.randomUUID()
    })
  }
  function confirm() {
    if (!proposal || !confirmKey.current) return
    if (!confirmationSent && Date.parse(proposal.expires_at) <= Date.now()) { setExpired(true); setError('expired'); return }
    const value = proposal, key = confirmKey.current
    setConfirmationSent(true)
    void operate(async (current, signal) => {
      const result = await confirmTicket(value, key, current, signal)
      return result.status === 'committed' ? result : poll(value.run_id, signal)
    }, showOutcome)
  }
  function recover() {
    if (!validRunId(recoveryId)) { setError('invalid'); return }
    if (runId !== recoveryId) { setOutcome(null); setProposal(null); confirmKey.current = null; setConfirmationSent(false) }
    setRunId(recoveryId)
    void operate((_current, signal) => poll(recoveryId, signal), showOutcome)
  }
  function cancel() {
    void operate(async (current, signal) => {
      await cancelTicketRun(runId, current, signal)
      return fetchTicketOutcome(runId, signal)
    }, showOutcome)
  }
  function stopWaiting() {
    sequence.current += 1; active.current?.abort(); active.current = null; setBusy(false); setError('stopped')
  }
  function editSummary(value: string) {
    setSummary(value); setProposal(null); confirmKey.current = null; setExpired(false); setError(null)
  }
  const pending = outcome?.status === 'queued' || outcome?.status === 'running'
  const requestReady = validRequest(orderId, query)
  const canPreview = requestReady && outcome?.status === 'proposal' && (!confirmationSent || error === 'expired' || error === 'conflict')
  const title = outcome?.status === 'committed' ? 'Simulated ticket committed' : outcome?.status === 'cancelled' ? 'Run cancelled' : outcome?.status === 'failed' ? 'Run stopped without a committed ticket result' : pending ? outcome.draft_id ? 'Confirmed request is processing' : 'Checking follow-up eligibility' : proposal ? 'Review the exact simulated ticket' : outcome?.status === 'proposal' ? 'Prepare the simulated ticket draft' : 'Simulated follow-up'
  return <section className="ticket-workflow" aria-labelledby="ticket-title" aria-busy={busy}>
    <span className="eyebrow">Confirm before creating a simulated ticket</span>
    <h2 id="ticket-title" ref={heading} tabIndex={-1}>{title}</h2>
    <p>This creates a local simulated support ticket only. It does not issue a refund, change an order or contact a customer. The server checks current access and delivery rules again before saving.</p>
    {!runId && <><p>Use the Order ID and Policy question above, then prepare a follow-up. Preparing and previewing do not create a ticket.</p><button className="workbench-primary" disabled={busy} onClick={start}>Prepare simulated follow-up</button></>}
    {runId && <p className="ticket-run"><strong>Run ID:</strong> <code>{runId}</code><br />Keep this ID to check the saved result after a connection loss or page reload.</p>}
    {busy && <div role="status" className="ticket-status">Checking the saved workflow. A queued request is not proof of a created ticket.</div>}
    {error && <div role="alert" className="ticket-error">{messages[error]}</div>}
    {pending && !busy && <p role="status">{outcome.draft_id ? 'Confirmation is saved; ticket creation is not yet confirmed.' : 'The eligibility check is still queued or running.'} Check the saved outcome again. If it remains queued, the local worker may not be running.</p>}
    {outcome?.status === 'failed' && <p>No committed ticket result is available for this run. Its eligibility, access, policy or execution checks did not permit completion.</p>}
    {outcome?.status === 'cancelled' && <p>The saved run is cancelled. No committed ticket result is available.</p>}
    {outcome?.status === 'committed' && <div className="ticket-committed" role="status"><strong>Ticket ID: <code>{outcome.ticket_id}</code></strong><p>This identifier comes from the stored transaction result. Rechecking this run returns the same simulated ticket.</p></div>}
    {outcome?.status === 'proposal' && !requestReady && <p role="status">To preview this saved run, first fill in its original Order ID and Policy question above. Editing those fields clears this recovered view; then paste the saved run ID again and choose Check saved outcome.</p>}
    {canPreview && <div className="ticket-editor">
      <label htmlFor="ticket-summary">Ticket summary</label><input id="ticket-summary" type="text" value={summary} maxLength={500} disabled={busy} onChange={(event) => editSummary(event.target.value)} aria-describedby="ticket-summary-hint" />
      <p id="ticket-summary-hint">One line, up to 500 characters. Editing clears the previous preview and requires a new confirmation.</p>
      <button disabled={busy || !validSummary(summary)} onClick={preview}>Preview exact ticket</button>
    </div>}
    {proposal && outcome?.status !== 'committed' && <div className="ticket-preview">
      <strong>SIMULATION — no customer action</strong>
      <dl><div><dt>Order</dt><dd>{proposal.payload.order_id}</dd></div><div><dt>Category</dt><dd>Delivery follow-up <code>({proposal.payload.category})</code></dd></div><div><dt>Exact summary</dt><dd className="ticket-summary">{proposal.payload.summary}</dd></div><div><dt>Rule version</dt><dd>{proposal.evidence.ruleset_version}</dd></div><div><dt>Bound policy evidence</dt><dd><ul>{proposal.evidence.citation_ids.map((id) => <li key={id}><code>{id}</code></li>)}</ul></dd></div><div><dt>Confirmation expires</dt><dd><time dateTime={proposal.expires_at}>{proposal.expires_at.replace('T', ' ').replace(/(?:Z|\+00:00)$/, ' UTC')}</time></dd></div></dl>
      {expired && !confirmationSent && <p role="status">The preview expired. Prepare a new preview before confirming.</p>}
      <button className="workbench-primary" disabled={busy || (expired && !confirmationSent) || pending} onClick={confirm}>{confirmationSent ? 'Retry same confirmation' : 'Confirm simulated ticket'}</button>
      <p>Confirm submits exactly this draft. Repeated submission of this confirmation uses the same request key. Policy or order changes require a new preview.</p>
    </div>}
    <div className="ticket-recovery"><label htmlFor="ticket-recovery">Saved run ID</label><input id="ticket-recovery" value={recoveryId} maxLength={64} autoComplete="off" spellCheck={false} disabled={busy} onChange={(event) => setRecoveryId(event.target.value)} aria-describedby="ticket-recovery-hint" /><p id="ticket-recovery-hint">Paste a run ID you saved. Access is checked again; only a committed result proves ticket creation.</p><button disabled={busy || !validRunId(recoveryId)} onClick={recover}>Check saved outcome</button></div>
    {busy ? <button className="ticket-cancel" onClick={stopWaiting}>Stop waiting</button> : runId && outcome?.status !== 'committed' && outcome?.status !== 'failed' && outcome?.status !== 'cancelled' && <button className="ticket-cancel" onClick={cancel}>Cancel this run</button>}
    <p className="ticket-boundary">Closing this page or stopping the wait does not cancel server work. Use Cancel this run, then read the stored outcome. If a ticket already committed, its ID remains the outcome.</p>
  </section>
}
