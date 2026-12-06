import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { EXAMPLE_ORDER_ID, fetchOrder, isOrderId, OrderLookupError } from '../../api/orders'
import type { LookupFailure, OrderResponse } from '../../api/orders'

type LookupState =
  | { state: 'idle' }
  | { state: 'loading' }
  | { state: 'ready'; result: OrderResponse }
  | { state: 'failed'; kind: LookupFailure }

const failureCopy: Record<LookupFailure, readonly [string, string]> = {
  invalid: ['Check the order ID', 'Enter an ID such as syn-order-000035, with exactly six digits.'],
  access: ['Local demo access is unavailable', 'Open this demo through the local development address, then try again.'],
  unavailable: ['Order unavailable', 'This order is unavailable in the local demo. No evidence or answer was returned.'],
  answer: ['Answer unavailable', 'The API could not produce a valid demo answer. No partial result is shown. Try again.'],
  malformed: ['Response could not be verified', 'The response did not contain matching order facts and evidence. No result is shown. Try again.'],
  network: ['Lookup could not finish', 'The API may be offline or the request timed out. Check the connection and try again.'],
}

function utcTime(value: string): string {
  return `${value.slice(0, 10)} · ${value.slice(11, 19)} UTC`
}

function OrderResult({ result }: { result: OrderResponse }) {
  const { order, answer } = result
  const evidence = result.evidence[0]
  return (
    <div className="lookup-result">
      <section className="order-facts" aria-labelledby="order-title">
        <div className="result-heading"><div><span className="eyebrow">01 · Order facts</span><h3 id="order-title">{order.order_id}</h3></div><span className="order-status">{order.status}</span></div>
        <dl className="fact-grid">
          <div><dt>Order amount</dt><dd className="order-amount">{order.currency} {order.amount}</dd></div>
          <div><dt>Region</dt><dd>{order.region === 'SG' ? 'Singapore' : 'Malaysia'}</dd></div>
          <div><dt>Created</dt><dd><time dateTime={order.created_at}>{utcTime(order.created_at)}</time></dd></div>
          <div><dt>Promised</dt><dd><time dateTime={order.promised_at}>{utcTime(order.promised_at)}</time></dd></div>
          <div><dt>Delivered</dt><dd>{order.delivered_at ? <time dateTime={order.delivered_at}>{utcTime(order.delivered_at)}</time> : 'No delivery recorded'}</dd></div>
          <div><dt>Cancelled</dt><dd>{order.cancelled_at ? <time dateTime={order.cancelled_at}>{utcTime(order.cancelled_at)}</time> : 'No cancellation recorded'}</dd></div>
        </dl>
      </section>
      <section className="answer-panel" aria-labelledby="answer-title">
        <span className="eyebrow">02 · Read the summary</span>
        <h3 id="answer-title">Fake-model answer</h3>
        <p className="answer-text">{answer.text}</p>
        <a className="evidence-link" href="#order-evidence">Based on the order evidence below <span aria-hidden="true">↓</span></a>
      </section>
      <section className="evidence-panel" id="order-evidence" aria-labelledby="evidence-title" tabIndex={-1}>
        <span className="eyebrow">03 · Check the source</span>
        <h3 id="evidence-title">Order evidence</h3>
        <p>The answer cites this synthetic order record. Its facts match the order shown above.</p>
        <dl className="evidence-details">
          <div><dt>Record</dt><dd>{evidence.record_id}</dd></div>
          <div><dt>Source</dt><dd>Synthetic order fixtures</dd></div>
          <div><dt>Data as of</dt><dd><time dateTime={evidence.as_of}>{utcTime(evidence.as_of)}</time></dd></div>
        </dl>
        <details className="source-details"><summary>Source and request details</summary><dl>
          <div><dt>Evidence reference</dt><dd>{evidence.evidence_id}</dd></div>
          <div><dt>Dataset version</dt><dd>{evidence.dataset_version}</dd></div>
          <div><dt>Source SHA-256</dt><dd><code>{evidence.source_sha256}</code></dd></div>
          <div><dt>Request ID</dt><dd><code>{result.request_id}</code></dd></div>
        </dl></details>
      </section>
    </div>
  )
}

export function OrderLookup() {
  const [orderId, setOrderId] = useState(EXAMPLE_ORDER_ID)
  const [lookup, setLookup] = useState<LookupState>({ state: 'idle' })
  const active = useRef<AbortController | null>(null)
  const sequence = useRef(0)

  useEffect(() => () => {
    sequence.current += 1
    active.current?.abort()
  }, [])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const request = ++sequence.current
    active.current?.abort()
    const id = orderId.trim()
    if (!isOrderId(id)) {
      setLookup({ state: 'failed', kind: 'invalid' })
      return
    }
    setLookup({ state: 'loading' })
    const controller = new AbortController()
    active.current = controller
    const timeout = window.setTimeout(() => {
      controller.abort()
      if (request === sequence.current) setLookup({ state: 'failed', kind: 'network' })
    }, 5000)
    try {
      const result = await fetchOrder(id, controller.signal)
      if (request === sequence.current && !controller.signal.aborted) setLookup({ state: 'ready', result })
    } catch (error) {
      if (request === sequence.current) setLookup({ state: 'failed', kind: error instanceof OrderLookupError ? error.kind : 'network' })
    } finally {
      window.clearTimeout(timeout)
      if (request === sequence.current) active.current = null
    }
  }

  const error = lookup.state === 'failed' ? failureCopy[lookup.kind] : null

  return (
    <section className="lookup-section" aria-labelledby="lookup-title">
      <div className="lookup-input-panel">
        <span className="eyebrow">Read-only demonstration</span>
        <h2 id="lookup-title">Find an order.<br />Follow the evidence.</h2>
        <p>Look up one synthetic order and see how its facts support a simple answer.</p>
        <form onSubmit={(event) => { void submit(event) }} noValidate>
          <label htmlFor="order-id">Order ID</label>
          <input
            id="order-id"
            name="order_id"
            value={orderId}
            onChange={(event) => setOrderId(event.target.value)}
            autoComplete="off"
            spellCheck={false}
            maxLength={32}
            aria-describedby="order-id-hint"
            aria-invalid={lookup.state === 'failed' && lookup.kind === 'invalid'}
          />
          <p id="order-id-hint" className="input-hint">Try {EXAMPLE_ORDER_ID}. Order IDs end with six digits.</p>
          <button className="lookup-submit" type="submit">{lookup.state === 'loading' ? 'Search again' : 'Look up order'}<span aria-hidden="true">↗</span></button>
        </form>
        <p className="lookup-boundary">Development identity is fixed by the local server. This demo cannot perform actions or answer policy questions.</p>
      </div>
      <div className="lookup-output" aria-busy={lookup.state === 'loading'}>
        <div className="lookup-announcement" role="status" aria-live="polite">
          {lookup.state === 'loading' && <p>Looking up the order…</p>}
          {lookup.state === 'ready' && <p>Order facts, evidence and demo answer are ready.</p>}
        </div>
        {lookup.state === 'idle' && <div className="lookup-placeholder"><span className="placeholder-icon" aria-hidden="true">↗</span><h3>Start with a single order</h3><p>The result will include its facts, a cited summary and the source record.</p><span className="scope-badge">Synthetic data only</span></div>}
        {lookup.state === 'loading' && <div className="lookup-placeholder"><span className="placeholder-icon" aria-hidden="true">···</span><h3>Checking the order and its evidence</h3><p>A new search replaces any previous result.</p></div>}
        {error && <div className="lookup-error" role="alert"><span className="eyebrow">Lookup not completed</span><h3>{error[0]}</h3><p>{error[1]}</p></div>}
        {lookup.state === 'ready' && <OrderResult result={lookup.result} />}
      </div>
    </section>
  )
}
