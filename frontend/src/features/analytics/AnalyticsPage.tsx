import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { fetchSession } from '../auth/api'
import type { SessionStatus } from '../auth/api'
import { sameViewer } from '../workbench/api'
import { AnalyticsError, DEFAULT_REQUEST, fetchAnalytics, ratePercent, validAnalyticsRequest } from './api'
import type { AnalyticsFailure, AnalyticsRequest, AnalyticsResponse, PeriodMetric } from './api'
import './analytics.css'

type SessionView = SessionStatus | { state: 'loading' | 'unavailable' }
type ResultView = { state: 'idle' | 'loading' | 'cancelled' } | { state: 'failed'; kind: AnalyticsFailure } | { state: 'ready'; result: AnalyticsResponse }
const errors: Record<AnalyticsFailure, [string, string]> = {
  invalid: ['Check the comparison periods', 'Choose two equal-length, nonoverlapping periods within 1 September–1 October 2026. End dates are exclusive. Each period must contain at least one day.'],
  signedout: ['Sign in to continue', 'A current account session is required to request operational aggregates.'],
  forbidden: ['Analysis is not permitted', 'The current account cannot read these aggregates. No raw-order access is granted by this page.'],
  unavailable: ['Analysis service unavailable', 'The service could not return a verified comparison. Try again after it is ready.'],
  malformed: ['Comparison could not be verified', 'The response did not contain matching scope, periods, counts, rates and evidence. No partial result is shown.'],
  identity: ['Session changed', 'Your account changed during the comparison. Check your session before requesting a new result.'],
  network: ['Comparison could not finish', 'Check the connection and try again. No previous or partial comparison is retained.'],
  timeout: ['Comparison timed out', 'The request did not finish within 30 seconds. No result is retained. You can try again.'],
}
function Period({ title, value }: { title: string; value: PeriodMetric }) {
  return <section className="analytics-period" aria-label={title}>
    <h3>{title}</h3><p>{value.start} inclusive → {value.end} exclusive, UTC</p>
    <strong className="analytics-rate">{ratePercent(value.delay_rate)}</strong>
    <dl className="analytics-counts"><div><dt>Delayed orders (numerator)</dt><dd>{value.delayed_orders}</dd></div><div><dt>Eligible orders (denominator)</dt><dd>{value.eligible_orders}</dd></div></dl>
    {value.status === 'no_data' && <p className="analytics-caveat">No eligible orders. The rate is unknown, not zero percent.</p>}
    {value.status === 'small_cohort' && <p className="analytics-caveat">Small cohort: fewer than 20 eligible orders. Treat this rate cautiously.</p>}
    <div className="analytics-table-scroll" tabIndex={0} role="region" aria-label={`${title} daily metrics`}>
      <table><caption>{title}: promised UTC day</caption><thead><tr><th scope="col">Day</th><th scope="col">Delayed</th><th scope="col">Eligible</th><th scope="col">Delay rate</th></tr></thead><tbody>{value.daily.map((row) => <tr key={row.day}><th scope="row">{row.day}</th><td>{row.delayed_orders}</td><td>{row.eligible_orders}</td><td>{row.delay_rate === null ? 'Unknown' : ratePercent(row.delay_rate)}</td></tr>)}</tbody></table>
    </div>
  </section>
}
function Comparison({ value }: { value: AnalyticsResponse }) {
  return <>
    <dl className="analytics-facts"><div><dt>Scope</dt><dd>{value.scope === 'own_orders' ? 'Only orders owned by your service account' : 'Organization aggregate — no individual order details'}</dd></div><div><dt>Region / currency</dt><dd>{value.region === 'SG' ? 'Singapore' : 'Malaysia'} / {value.currency}</dd></div><div><dt>Observation cutoff</dt><dd><time dateTime={value.cutoff}>1 October 2026, 00:00 UTC</time></dd></div><div><dt>Source basis</dt><dd>Current authorized database records from the synthetic dataset</dd></div></dl>
    <p className="analytics-definition">An eligible order is not cancelled and was promised before the cutoff. A late delivery, or an eligible order still undelivered at the cutoff, is delayed. Orders are grouped by promised UTC day. Money is not added across currencies.</p>
    <div className="analytics-periods"><Period title="Baseline period" value={value.baseline} /><Period title="Current period" value={value.current} /></div>
    <section className="analytics-change" aria-labelledby="change-title"><h3 id="change-title">Current minus baseline</h3><strong>{value.change_percentage_points === null ? 'Difference unavailable' : `${value.change_percentage_points} percentage points`}</strong><p>This is an absolute rate difference, not a relative percentage change.</p>
      {value.comparison_status === 'no_data' && <p>At least one period has no eligible orders. No numerical difference is inferred.</p>}
      {value.comparison_status === 'small_cohort' && <p>At least one period has a small cohort. This comparison does not establish an operational trend.</p>}
    </section>
    <section className="analytics-limits" aria-labelledby="limits-title"><h3 id="limits-title">Interpretation limits</h3><ul>{value.limitations.map((text, index) => <li key={index}>{text}</li>)}</ul><p>These historical synthetic cohorts do not establish causes, customer satisfaction or real business improvement.</p></section>
    <section className="analytics-guidance" aria-labelledby="guidance-title"><h3 id="guidance-title" tabIndex={-1}>{value.guidance.status === 'evidence_gap' ? 'Investigation evidence is unavailable' : 'Permitted scope guidance'}</h3><p>{value.guidance.message}</p><p>Guidance supports what to check. It does not identify a carrier, warehouse or staffing cause. Restricted service policies are not added to an analyst result.</p>
      {value.guidance.suggestions.length > 0 && <ol className="analytics-suggestions">{value.guidance.suggestions.map((suggestion, index) => <li key={index}><p>{suggestion.text}</p><span>{suggestion.citation_ids.map((id) => { const ordinal = value.guidance.evidence.findIndex((item) => item.citation_id === id) + 1; return <a key={id} href={`#analytics-passage-${ordinal}`} onClick={() => document.getElementById(`analytics-passage-${ordinal}`)?.focus()}>Read guidance passage {ordinal}</a> })}</span></li>)}</ol>}
      {value.guidance.evidence.map((item, index) => <section className="analytics-passage" key={item.citation_id} id={`analytics-passage-${index + 1}`} tabIndex={-1} aria-labelledby={`analytics-source-title-${index + 1}`}><span className="eyebrow">Guidance passage {index + 1}</span><h4 id={`analytics-source-title-${index + 1}`}>{item.title}</h4><p>Version {item.version} · {item.citation_location} · Lines {item.source_start_line}–{item.source_end_line}</p><blockquote>{item.content}</blockquote><dl><div><dt>Document</dt><dd>{item.document_id}</dd></div><div><dt>Source file</dt><dd>{item.source_path}</dd></div><div><dt>Source SHA-256 checksum</dt><dd><code>{item.source_sha256}</code></dd></div></dl><a href="#guidance-title" onClick={() => document.getElementById('guidance-title')?.focus()}>Back to permitted guidance</a></section>)}
    </section>
    <details className="analytics-provenance"><summary>Data version and calculation provenance</summary><dl><div><dt>Dataset version</dt><dd>{value.data.dataset_version}</dd></div><div><dt>Source manifest SHA-256 checksum</dt><dd><code>{value.data.source_manifest_sha256}</code></dd></div><div><dt>Scoped database snapshot SHA-256 checksum</dt><dd><code>{value.data.snapshot_sha256}</code></dd></div><div><dt>Calculation</dt><dd>Deterministic counts and six-place decimal rates; no model-generated numbers.</dd></div></dl><p>The source manifest identifies the imported dataset. The snapshot identifies the scoped records used for this result; this does not claim those records are unchanged since import.</p></details>
  </>
}
export function AnalyticsPage() {
  const [session, setSession] = useState<SessionView>({ state: 'loading' })
  const [request, setRequest] = useState<AnalyticsRequest>({ ...DEFAULT_REQUEST })
  const [view, setView] = useState<ResultView>({ state: 'idle' })
  const active = useRef<AbortController | null>(null), sessionRequest = useRef<AbortController | null>(null), sequence = useRef(0), heading = useRef<HTMLHeadingElement | null>(null)
  useEffect(() => {
    function clear() { sequence.current += 1; active.current?.abort(); active.current = null; sessionRequest.current?.abort(); setView({ state: 'idle' }); setSession({ state: 'loading' }) }
    function check() {
      clear()
      const controller = new AbortController(); sessionRequest.current = controller
      void fetchSession(controller.signal).then((value) => { if (!controller.signal.aborted) setSession(value) }).catch(() => { if (!controller.signal.aborted) setSession({ state: 'unavailable' }) }).finally(() => { if (sessionRequest.current === controller) sessionRequest.current = null })
    }
    function visibility() { if (document.hidden) clear(); else check() }
    check(); window.addEventListener('focus', check); document.addEventListener('visibilitychange', visibility)
    return () => { sequence.current += 1; active.current?.abort(); sessionRequest.current?.abort(); window.removeEventListener('focus', check); document.removeEventListener('visibilitychange', visibility) }
  }, [])
  useEffect(() => { if (view.state === 'ready' || view.state === 'failed' || view.state === 'cancelled') heading.current?.focus() }, [view])
  async function refresh() {
    if (sessionRequest.current) return
    sequence.current += 1; active.current?.abort(); active.current = null; setView({ state: 'idle' }); setSession({ state: 'loading' })
    const controller = new AbortController(); sessionRequest.current = controller
    try { const value = await fetchSession(controller.signal); if (!controller.signal.aborted) setSession(value) } catch { if (!controller.signal.aborted) setSession({ state: 'unavailable' }) } finally { if (sessionRequest.current === controller) sessionRequest.current = null }
  }
  function edit<K extends keyof AnalyticsRequest>(key: K, value: AnalyticsRequest[K]) { sequence.current += 1; active.current?.abort(); active.current = null; setView({ state: 'idle' }); setRequest((previous) => ({ ...previous, [key]: value })) }
  function cancel() { sequence.current += 1; active.current?.abort(); active.current = null; setView({ state: 'cancelled' }) }
  async function compare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (session.state !== 'signedin' || active.current) return
    if (!validAnalyticsRequest(request)) { setView({ state: 'failed', kind: 'invalid' }); return }
    const controller = new AbortController(), current = ++sequence.current, previous = session.identity
    active.current = controller; setView({ state: 'loading' })
    let verified = false
    const available = () => current === sequence.current && !controller.signal.aborted
    const timer = window.setTimeout(() => { if (available()) { sequence.current += 1; controller.abort(); active.current = null; setView({ state: 'failed', kind: 'timeout' }) } }, 30000)
    try {
      const before = await fetchSession(controller.signal)
      if (!available()) return
      if (before.state !== 'signedin') { setSession(before); setView({ state: 'idle' }); return }
      if (!sameViewer(previous, before.identity) || previous.csrf_token !== before.identity.csrf_token) throw new AnalyticsError('identity')
      verified = true
      const value = await fetchAnalytics(request, before.identity, controller.signal)
      if (!available()) return
      verified = false
      const after = await fetchSession(controller.signal)
      if (!available()) return
      if (after.state !== 'signedin') { setSession(after); setView({ state: 'idle' }); return }
      if (!sameViewer(before.identity, after.identity) || before.identity.csrf_token !== after.identity.csrf_token) throw new AnalyticsError('identity')
      verified = true; setSession(after); setView({ state: 'ready', result: value })
    } catch (error) {
      if (!available()) return
      const kind = error instanceof AnalyticsError ? error.kind : 'network'
      if (kind === 'signedout') { setSession({ state: 'signedout' }); setView({ state: 'idle' }) }
      else if (!verified || kind === 'identity') { setSession({ state: 'unavailable' }); setView({ state: 'idle' }) }
      else setView({ state: 'failed', kind })
    } finally { window.clearTimeout(timer); if (current === sequence.current) active.current = null }
  }
  const failure = view.state === 'failed' ? errors[view.kind] : null
  return <div className="workspace"><a className="skip-link" href="#main">Skip to content</a><header className="topbar"><a className="brand" href="/" aria-label="OpsPilot home">OpsPilot</a><nav className="analytics-nav" aria-label="Workspace"><a href="/workbench">Order workbench</a><a href="/auth">Account and sign out</a></nav></header>
    <main id="main" className="analytics-page" tabIndex={-1}><div className="eyebrow">Authorized aggregate comparisons</div><div className="intro"><h1>Operational analysis<span>.</span></h1><p>Compare delayed-order rates with clear denominators, time boundaries and permitted investigation evidence.</p></div><p className="analytics-boundary">This page reads aggregates only. It does not reveal individual orders, export customer records or create actions. A numerical difference does not establish a cause.</p>
      {session.state !== 'signedin' ? <section className="analytics-session" aria-busy={session.state === 'loading'}>
        {session.state === 'loading' && <div role="status"><h2>Checking your session</h2><p>Waiting for the account service.</p></div>}
        {session.state === 'signedout' && <><div role="status"><h2>Sign in to continue</h2><p>Open the account page, sign in, then return to operational analysis.</p></div><a className="analytics-primary" href="/auth">Open sign-in page</a></>}
        {session.state === 'unconfigured' && <><div role="status"><h2>Sign-in is not configured</h2><p>This environment has no configured account service.</p></div><button onClick={() => { void refresh() }}>Check session</button></>}
        {session.state === 'unavailable' && <><div role="alert"><h2>Session unavailable</h2><p>The current account could not be verified. Previous analytical results have been cleared.</p></div><button onClick={() => { void refresh() }}>Check session</button></>}
      </section> : <><section className="analytics-session-summary" aria-label="Current session"><div><strong>Your session is active</strong><p>{session.identity.user_id} · {session.identity.org_id} · {session.identity.role}</p><p>{session.identity.role === 'service' ? 'Service scope: only your own orders are aggregated.' : 'Aggregate capability: organization aggregates, without individual order or write access.'}</p></div><button onClick={() => { void refresh() }}>Check session</button></section>{session.mode === 'local_rehearsal' && <p className="analytics-lab-note">Synthetic local rehearsal session. This does not verify live identity service or production readiness.</p>}
        <section className="analytics-form" aria-labelledby="analytics-request-title"><h2 id="analytics-request-title">Choose comparable periods</h2><p>Both periods use the same region, currency and observation cutoff. Use equal-length, nonoverlapping periods within 1 September–1 October 2026. Each end date is exclusive; days are UTC.</p><form onSubmit={(event) => { void compare(event) }} noValidate><div className="analytics-region"><label htmlFor="analytics-region">Region</label><select id="analytics-region" value={request.region} onChange={(event) => edit('region', event.target.value as 'SG' | 'MY')}><option value="SG">Singapore / SGD</option><option value="MY">Malaysia / MYR</option></select></div><div className="analytics-date-grid">{([['baseline_start', 'Baseline start'], ['baseline_end', 'Baseline end (exclusive)'], ['current_start', 'Current start'], ['current_end', 'Current end (exclusive)']] as const).map(([key, label]) => <div key={key}><label htmlFor={`analytics-${key}`}>{label}</label><input id={`analytics-${key}`} type="date" min="2026-09-01" max="2026-10-01" value={request[key]} onChange={(event) => edit(key, event.target.value)} aria-describedby="analytics-date-help" /></div>)}</div><p id="analytics-date-help">Counts include promises inside each start-inclusive, end-exclusive period and before the fixed cutoff. Cancelled orders are excluded.</p><button className="analytics-primary" disabled={view.state === 'loading'}>{view.state === 'loading' ? 'Comparing periods…' : 'Compare periods'}</button>{view.state === 'loading' && <button type="button" onClick={cancel}>Cancel comparison</button>}</form></section>
        <section className="analytics-output" aria-live="polite" aria-busy={view.state === 'loading'}>{view.state === 'idle' && <div className="analytics-placeholder"><h2>Start with a comparison</h2><p>The result will show delayed and eligible counts, exact rates and the difference in percentage points. No model generates these numbers.</p></div>}{view.state === 'loading' && <div role="status"><h2>Calculating the comparison</h2><p>Checking current access and computing bounded aggregates.</p></div>}{view.state === 'cancelled' && <div className="analytics-notice"><h2 ref={heading} tabIndex={-1}>Comparison cancelled</h2><p>The page stopped waiting and cleared the result. No business action was requested.</p></div>}{failure && <div role="alert" className="analytics-notice"><h2 ref={heading} tabIndex={-1}>{failure[0]}</h2><p>{failure[1]}</p></div>}{view.state === 'ready' && <><h2 ref={heading} tabIndex={-1}>Comparison ready</h2><Comparison value={view.result} /></>}</section>
      </>}</main><footer className="footer"><span>OpsPilot · Local synthetic workspace</span><span>Access is verified by the server.</span></footer></div>
}
