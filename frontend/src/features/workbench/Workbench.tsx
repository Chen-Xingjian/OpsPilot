import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { fetchSession } from '../auth/api'
import type { SessionStatus } from '../auth/api'
import { EvidenceError, fetchEvidence, sameViewer, validRequest } from './api'
import type { EvidenceFailure, EvidenceResponse } from './api'
import { fetchAnswer } from './answer-api'
import type { AnswerResponse } from './answer-api'
import { AnswerCard } from './AnswerCard'
import { TicketWorkflow } from './TicketWorkflow'
import './workbench.css'

type SessionView = SessionStatus | { state: 'loading' | 'unavailable' }
type Intent = 'evidence' | 'answer'
type Lookup = { state: 'idle' | 'cancelled' } | { state: 'loading'; intent: Intent } | { state: 'ready'; result: EvidenceResponse } | { state: 'answered'; result: AnswerResponse } | { state: 'failed'; kind: EvidenceFailure; intent?: Intent }
const errors: Record<EvidenceFailure, [string, string]> = {
  invalid: ['Check the request', 'Enter an order ID using letters, digits, hyphens or underscores, and a policy question of up to 2,000 characters.'],
  signedout: ['Sign in to continue', 'Your session is no longer active. Sign in before requesting evidence.'],
  forbidden: ['Access not permitted', 'Your current account cannot use this operation. Contact your project operator if this access is expected.'],
  unknown: ['Order unavailable', 'No order is available for this account and ID. Check the ID or use an order assigned to your account.'],
  unavailable: ['Evidence service unavailable', 'The service could not return evidence. Try again after the service is ready.'],
  malformed: ['Response could not be verified', 'The response did not contain matching order facts and policy evidence. No partial result is shown.'],
  identity: ['Session changed', 'Your account changed during the request. Check your session and start a new request.'],
  timeout: ['Request timed out', 'The request did not finish within 30 seconds. No result is retained. You can try again.'],
  network: ['Request could not finish', 'Check your connection and try again. No partial result is shown.'],
}
function date(value: string): string { return `${value.slice(0, 10)} ${value.slice(11, 19)} UTC` }

function Evidence({ result }: { result: EvidenceResponse }) {
  const { order, passages } = result
  return <>
    <section className="workbench-facts" aria-labelledby="order-facts-title">
      <div className="result-heading"><div><span className="eyebrow">Order facts</span><h3 id="order-facts-title">{order.id}</h3></div><span className="order-status">{order.status}</span></div>
      <dl className="fact-grid">
        <div><dt>Amount</dt><dd className="order-amount">{order.currency} {order.amount}</dd></div>
        <div><dt>Region</dt><dd>{order.region === 'SG' ? 'Singapore' : 'Malaysia'}</dd></div>
        <div><dt>Created</dt><dd><time dateTime={order.created_at}>{date(order.created_at)}</time></dd></div>
        <div><dt>Promised</dt><dd><time dateTime={order.promised_at}>{date(order.promised_at)}</time></dd></div>
        <div><dt>Delivered</dt><dd>{order.delivered_at ? date(order.delivered_at) : 'No delivery recorded'}</dd></div>
        <div><dt>Cancelled</dt><dd>{order.cancelled_at ? date(order.cancelled_at) : 'No cancellation recorded'}</dd></div>
      </dl>
    </section>
    <section className="workbench-sources" aria-labelledby="sources-title">
      <span className="eyebrow">Read the original evidence</span>
      <h3 id="sources-title" tabIndex={-1}>Policy passages</h3>
      <p>These passages are ranked using the words in your question and are limited to the order region. Check their relevance before drawing a conclusion; no answer has been generated.</p>
      {passages.length === 0 ? <div className="workbench-empty"><h3>No policy passages found</h3><p>There is no policy evidence for this request. Try a question with relevant policy terms. No policy conclusion can be drawn from this empty result.</p></div> : <>
        <nav aria-label="Policy citations"><ol className="citation-list">{passages.map((item, index) => <li key={`${item.document_id}:${item.version}:${item.ordinal}`}>
          <span>{item.title}</span><small>Version {item.version} · {item.citation_location}</small>
          <a href={`#policy-passage-${index + 1}`} onClick={() => { document.getElementById(`policy-passage-${index + 1}`)?.focus() }}>Read passage {index + 1}</a>
        </li>)}</ol></nav>
        {passages.map((item, index) => <section className="policy-passage" id={`policy-passage-${index + 1}`} key={`${item.document_id}:${item.version}:${item.ordinal}`} aria-labelledby={`passage-title-${index + 1}`} tabIndex={-1}>
          <span className="eyebrow">Passage {index + 1}</span><h3 id={`passage-title-${index + 1}`}>{item.title}</h3>
          <p className="passage-location">Version {item.version} · {item.citation_location} · Lines {item.source_start_line}–{item.source_end_line}</p>
          <blockquote>{item.content}</blockquote>
          <dl className="evidence-details">
            <div><dt>Document</dt><dd>{item.document_id}</dd></div>
            <div><dt>Source file</dt><dd>{item.source_path}</dd></div>
            <div><dt>Effective from</dt><dd>{date(item.valid_from)}</dd></div>
            <div><dt>Effective until</dt><dd>{item.valid_to ? date(item.valid_to) : 'No end date'}</dd></div>
          </dl>
          <details className="source-details"><summary>Verification details for passage {index + 1}</summary><dl>
            <div><dt>Observed at</dt><dd>{date(item.observed_at)}</dd></div>
            <div><dt>Source SHA-256 checksum</dt><dd><code>{item.source_sha256}</code></dd></div>
            <div><dt>Passage SHA-256 checksum</dt><dd><code>{item.content_sha256}</code></dd></div>
          </dl></details>
          <a className="back-to-citations" href="#sources-title" onClick={() => { document.getElementById('sources-title')?.focus() }}>Back to policy citations</a>
        </section>)}
      </>}
    </section>
  </>
}

export function Workbench() {
  const [session, setSession] = useState<SessionView>({ state: 'loading' })
  const [lookup, setLookup] = useState<Lookup>({ state: 'idle' })
  const [orderId, setOrderId] = useState('')
  const [query, setQuery] = useState('')
  const [includeDraft, setIncludeDraft] = useState(false)
  const active = useRef<AbortController | null>(null)
  const sequence = useRef(0)
  const sessionRequest = useRef<AbortController | null>(null)
  const resultTitle = useRef<HTMLHeadingElement | null>(null)
  const orderInput = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    function check() {
      sequence.current += 1
      active.current?.abort()
      active.current = null
      sessionRequest.current?.abort()
      const controller = new AbortController()
      sessionRequest.current = controller
      void fetchSession(controller.signal).then((value) => {
        if (!controller.signal.aborted) setSession(value)
      }).catch(() => {
        if (!controller.signal.aborted) setSession({ state: 'unavailable' })
      }).finally(() => {
        if (sessionRequest.current === controller) sessionRequest.current = null
      })
    }
    function clear() {
      sequence.current += 1
      active.current?.abort()
      active.current = null
      sessionRequest.current?.abort()
      setLookup({ state: 'idle' })
      setSession({ state: 'loading' })
    }
    function focus() { clear(); check() }
    function visibility() { if (document.hidden) clear(); else focus() }
    check()
    window.addEventListener('focus', focus)
    document.addEventListener('visibilitychange', visibility)
    return () => {
      sequence.current += 1
      active.current?.abort()
      sessionRequest.current?.abort()
      window.removeEventListener('focus', focus)
      document.removeEventListener('visibilitychange', visibility)
    }
  }, [])

  useEffect(() => {
    if (lookup.state === 'ready' || lookup.state === 'answered' || lookup.state === 'failed' || lookup.state === 'cancelled') resultTitle.current?.focus()
  }, [lookup])

  async function refreshSession() {
    if (sessionRequest.current) return
    sequence.current += 1
    active.current?.abort()
    active.current = null
    setLookup({ state: 'idle' })
    setSession({ state: 'loading' })
    const controller = new AbortController()
    sessionRequest.current = controller
    try { const value = await fetchSession(controller.signal); if (!controller.signal.aborted) setSession(value) }
    catch { if (!controller.signal.aborted) setSession({ state: 'unavailable' }) }
    finally { if (sessionRequest.current === controller) sessionRequest.current = null }
  }
  function edit(field: 'order' | 'query', value: string) {
    sequence.current += 1
    active.current?.abort()
    active.current = null
    setLookup({ state: 'idle' })
    if (field === 'order') setOrderId(value); else setQuery(value)
  }
  function toggleDraft(value: boolean) {
    sequence.current += 1
    active.current?.abort()
    active.current = null
    setLookup({ state: 'idle' })
    setIncludeDraft(value)
  }
  function cancel() {
    sequence.current += 1
    active.current?.abort()
    active.current = null
    setLookup({ state: 'cancelled' })
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (session.state !== 'signedin' || active.current) return
    const submitter = (event.nativeEvent as SubmitEvent).submitter
    const intent: Intent = submitter instanceof HTMLButtonElement && submitter.value === 'answer' ? 'answer' : 'evidence'
    const id = orderId.trim(), question = query.trim()
    if (!validRequest(id, question)) { setLookup({ state: 'failed', kind: 'invalid' }); orderInput.current?.focus(); return }
    const controller = new AbortController()
    active.current = controller
    const current = ++sequence.current
    const previous = session.identity
    setLookup({ state: 'loading', intent })
    const timer = window.setTimeout(() => {
      if (current !== sequence.current) return
      sequence.current += 1
      controller.abort()
      active.current = null
      setLookup({ state: 'failed', kind: 'timeout', intent })
    }, 30000)
    let sessionVerified = false
    try {
      const verified = await fetchSession(controller.signal)
      if (current !== sequence.current || controller.signal.aborted) return
      if (verified.state !== 'signedin') {
        setSession(verified); setLookup({ state: 'idle' }); return
      }
      if (!sameViewer(previous, verified.identity)) throw new EvidenceError('identity')
      sessionVerified = true
      if (intent === 'answer') {
        const result = await fetchAnswer(id, question, includeDraft, verified.identity, controller.signal)
        if (current !== sequence.current || controller.signal.aborted) return
        sessionVerified = false
        const after = await fetchSession(controller.signal)
        if (current !== sequence.current || controller.signal.aborted) return
        if (after.state !== 'signedin') { setSession(after); setLookup({ state: 'idle' }); return }
        if (!sameViewer(verified.identity, after.identity)) throw new EvidenceError('identity')
        sessionVerified = true
        setSession(after)
        setLookup({ state: 'answered', result })
      } else {
        const result = await fetchEvidence(id, question, verified.identity, controller.signal)
        if (current === sequence.current && !controller.signal.aborted) setLookup({ state: 'ready', result })
      }
    } catch (error) {
      if (current !== sequence.current || controller.signal.aborted) return
      const kind = error instanceof EvidenceError ? error.kind : 'network'
      if (kind === 'signedout') { setSession({ state: 'signedout' }); setLookup({ state: 'idle' }) }
      else if (kind === 'identity' || !sessionVerified) {
        setSession({ state: 'unavailable' }); setLookup({ state: 'idle' })
      } else setLookup({ state: 'failed', kind, intent })
    } finally {
      window.clearTimeout(timer)
      if (current === sequence.current) active.current = null
    }
  }
  const failure = lookup.state === 'failed' ? lookup.intent === 'answer' && lookup.kind === 'unavailable' ? ['Explanation service unavailable', 'The service could not return a verified explanation. No partial result is shown. Try again after the service is ready.'] : errors[lookup.kind] : null
  return <div className="workspace">
    <a className="skip-link" href="#main">Skip to content</a>
    <header className="topbar"><a className="brand" href="/" aria-label="OpsPilot home">OpsPilot</a><nav aria-label="Workspace"><a className="workbench-account" href="/analytics">Operational analysis</a><span aria-hidden="true"> · </span><a className="workbench-account" href="/auth">Account and sign out</a></nav></header>
    <main id="main" className="workbench-page" tabIndex={-1}>
      <div className="eyebrow">Evidence and simulated order support</div>
      <div className="intro"><h1>Order support workbench<span>.</span></h1><p>Find an order you can access, then inspect the policy passages that may help you understand it.</p></div>
      <div className="workbench-boundary">Find evidence returns policy passages. Explain delivery status adds a server-rule finding and optional model-assisted wording. A separate confirmed follow-up can create a simulated ticket. No refunds or customer actions.</div>
      {session.state !== 'signedin' ? <section className="workbench-session" aria-busy={session.state === 'loading'}>
        {session.state === 'loading' && <div role="status"><h2>Checking your session</h2><p>Waiting for the account service.</p></div>}
        {session.state === 'unconfigured' && <><div role="status"><h2>Sign-in is not configured</h2><p>This environment has no account sign-in service. Ask the project operator to configure access.</p></div><button onClick={() => { void refreshSession() }}>Check session</button></>}
        {session.state === 'signedout' && <><div role="status"><h2>Sign in to continue</h2><p>A verified account session is required to request order evidence. Open the account page, then choose Sign in to start authentication.</p></div><a className="workbench-primary" href="/auth">Open sign-in page</a></>}
        {session.state === 'unavailable' && <><div role="alert"><h2>Session unavailable</h2><p>Your current account could not be verified. Previous results have been cleared.</p></div><button onClick={() => { void refreshSession() }}>Check session</button></>}
      </section> : <>
        <section className="workbench-session-summary" aria-label="Current session"><div><strong>Your session is active</strong><p>{session.identity.user_id} · {session.identity.org_id} · {session.identity.role}</p></div><button onClick={() => { void refreshSession() }}>Check session</button></section>
        {'mode' in session && session.mode === 'local_rehearsal' && <p className="workbench-lab-note">Synthetic local rehearsal session. This does not verify Cognito sign-in or production readiness.</p>}
        <div className="workbench-layout">
          <section className="workbench-form" aria-labelledby="request-title"><span className="eyebrow">Your request</span><h2 id="request-title">Start with an order.</h2><p>The server checks your access and selects policies for the order region.</p>
            <form onSubmit={(event) => { void submit(event) }} noValidate>
              <label htmlFor="workbench-order">Order ID</label><input ref={orderInput} id="workbench-order" name="order_id" value={orderId} maxLength={64} autoComplete="off" spellCheck={false} onChange={(event) => edit('order', event.target.value)} aria-describedby="workbench-order-hint" aria-invalid={lookup.state === 'failed' && lookup.kind === 'invalid' && !/^[A-Za-z0-9_-]{1,64}$/.test(orderId.trim())} />
              <p id="workbench-order-hint" className="input-hint">Use an ID assigned to your account. Letters, digits, hyphens and underscores are allowed.</p>
              <label htmlFor="workbench-query">Policy question</label><textarea id="workbench-query" name="query" value={query} maxLength={2000} rows={5} onChange={(event) => edit('query', event.target.value)} aria-describedby="workbench-query-hint" aria-invalid={lookup.state === 'failed' && lookup.kind === 'invalid' && (!query.trim() || query.length > 2000)} />
              <p id="workbench-query-hint" className="input-hint">Use policy terms, such as delivery delay and follow-up. Up to 2,000 characters.</p>
              <button className="workbench-primary" type="submit" name="intent" value="evidence" disabled={lookup.state === 'loading'}>{lookup.state === 'loading' && lookup.intent === 'evidence' ? 'Finding evidence…' : 'Find evidence'}</button>
              <div className="answer-option"><input id="include-model-draft" type="checkbox" checked={includeDraft} onChange={(event) => toggleDraft(event.target.checked)} aria-describedby="model-draft-hint" /><label htmlFor="include-model-draft">Include model-assisted draft</label></div>
              <p id="model-draft-hint" className="input-hint">Optional for delivery explanations. A draft requires an enabled model provider and supported evidence; it performs no action.</p>
              <button className="workbench-secondary" type="submit" name="intent" value="answer" disabled={lookup.state === 'loading'}>{lookup.state === 'loading' && lookup.intent === 'answer' ? 'Explaining delivery…' : 'Explain delivery status'}</button>
              {lookup.state === 'loading' && <button className="workbench-cancel" type="button" onClick={cancel}>Cancel request</button>}
            </form>
          </section>
          <div className="workbench-output" aria-busy={lookup.state === 'loading'}>
            <div className="workbench-live" role="status" aria-live="polite">{lookup.state === 'loading' ? lookup.intent === 'answer' ? 'Checking your account, order and supported delivery explanation…' : 'Checking your account, order and policy evidence…' : lookup.state === 'ready' ? `${lookup.result.passages.length} policy passages returned. No answer generated.` : lookup.state === 'answered' ? 'Delivery finding, explanation and evidence are ready. No action performed.' : ''}</div>
            {lookup.state === 'idle' && <div className="workbench-placeholder"><span aria-hidden="true">↗</span><h2>Follow the evidence.</h2><p>Your order facts and original policy passages will appear here.</p></div>}
            {lookup.state === 'loading' && <div className="workbench-placeholder"><h2>{lookup.intent === 'answer' ? 'Preparing a supported explanation' : 'Finding authorized evidence'}</h2><p>This page stops waiting after 30 seconds. Cancel request stops waiting and discards the result; it does not confirm that provider processing was cancelled.</p></div>}
            {lookup.state === 'cancelled' && <div className="workbench-notice"><h2 ref={resultTitle} tabIndex={-1}>Request cancelled</h2><p>This page stopped waiting and retains no result. This does not confirm provider cancellation. Edit the request or choose an operation to try again.</p></div>}
            {failure && <div className="workbench-notice" role="alert"><h2 ref={resultTitle} tabIndex={-1}>{failure[0]}</h2><p>{failure[1]}</p></div>}
            {lookup.state === 'ready' && <><h2 className="workbench-ready" ref={resultTitle} tabIndex={-1}>Order evidence ready</h2><Evidence result={lookup.result} /></>}
            {lookup.state === 'answered' && <><h2 className="workbench-ready" ref={resultTitle} tabIndex={-1}>Delivery explanation ready</h2><AnswerCard result={lookup.result} /></>}
          </div>
        </div>
        <TicketWorkflow key={`${session.identity.user_id}:${session.identity.org_id}:${session.identity.role}:${session.identity.csrf_token}:${orderId}:${query}`} identity={session.identity} orderId={orderId.trim()} query={query.trim()} onSessionChange={(value) => { setLookup({ state: 'idle' }); setSession(value) }} />
      </>}
      <footer><span>OpsPilot / Order support</span><span>Access is verified by the server</span></footer>
    </main>
  </div>
}
