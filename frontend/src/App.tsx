import { useEffect, useState } from 'react'
import { fetchHealth } from './api/health'
import type { Health } from './api/health'
import { OrderLookup } from './features/orders/OrderLookup'
import { AuthPage } from './features/auth/AuthPage'
import { Workbench } from './features/workbench/Workbench'
import { AnalyticsPage } from './features/analytics/AnalyticsPage'

type Connection =
  | { state: 'checking' }
  | { state: 'connected'; health: Health }
  | { state: 'unavailable' }

const connectionCopy = {
  checking: ['Checking the connection', 'Waiting for a response from your local API.'],
  connected: ['Your API is reachable', 'The browser received a valid skeleton health response.'],
  unavailable: ['Your API is unavailable', 'Start the local backend, then check the connection again.'],
} as const

export function App() {
  if (window.location.pathname === '/analytics') return <AnalyticsPage />
  if (window.location.pathname === '/workbench') return <Workbench />
  return window.location.pathname === '/auth' ? <AuthPage /> : <LocalDemo />
}

function LocalDemo() {
  const [connection, setConnection] = useState<Connection>({ state: 'checking' })
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    let disposed = false
    const timeout = window.setTimeout(() => controller.abort(), 5000)

    void fetchHealth(controller.signal)
      .then((health) => {
        if (!disposed) setConnection({ state: 'connected', health })
      })
      .catch(() => {
        if (!disposed) setConnection({ state: 'unavailable' })
      })
      .finally(() => window.clearTimeout(timeout))

    return () => {
      disposed = true
      window.clearTimeout(timeout)
      controller.abort()
    }
  }, [attempt])

  const [heading, detail] = connectionCopy[connection.state]

  return (
    <div className="workspace">
      <a className="skip-link" href="#main">Skip to content</a>
      <header className="topbar">
        <a className="brand" href="/" aria-label="OpsPilot home">
          <span className="brand-mark" aria-hidden="true">O<span /></span>
          OpsPilot
        </a>
        <span className="environment"><span aria-hidden="true" />Local development</span>
      </header>

      <main id="main">
        <div className="eyebrow"><span className="node-label">N06</span> Local synthetic demo</div>
        <div className="intro">
          <h1>Answers with a source<span>.</span></h1>
          <p>A small, local OpsPilot journey: read a synthetic order, inspect its evidence, and see a deterministic demo answer.</p>
          <div className="demo-labels"><span>Development identity</span><span>Fake-model answer</span><span>No live actions</span></div>
        </div>

        <OrderLookup />

        <section className={`connection-card ${connection.state}`} aria-labelledby="connection-title">
          <div className="card-topline"><span className="eyebrow">Connection check</span><span className="endpoint">GET /api/health</span></div>
          <div className="connection-body">
            <span className="connection-icon" aria-hidden="true">{connection.state === 'connected' ? '↗' : connection.state === 'checking' ? '···' : '−'}</span>
            <div className="connection-copy" role="status" aria-live="polite">
              <h2 id="connection-title">{heading}</h2>
              <p>{detail}</p>
            </div>
            <button
              type="button"
              disabled={connection.state === 'checking'}
              onClick={() => {
                setConnection({ state: 'checking' })
                setAttempt((value) => value + 1)
              }}
            >
              {connection.state === 'checking' ? 'Checking…' : 'Check again'}<span aria-hidden="true">↻</span>
            </button>
          </div>
          <dl className="connection-details">
            <div><dt>Interface</dt><dd>React · TypeScript</dd></div>
            <div><dt>API service</dt><dd>{connection.state === 'connected' ? connection.health.service : 'Not yet verified'}</dd></div>
            <div><dt>API version</dt><dd>{connection.state === 'connected' ? connection.health.version : 'Not yet verified'}</dd></div>
          </dl>
        </section>

        <section className="scope-section" aria-labelledby="scope-title">
          <div className="scope-intro"><span className="eyebrow">A bounded first journey</span><h2 id="scope-title">Local proof only.</h2><p>The health check tests connectivity. The order demo uses synthetic fixtures, a development identity and a fake model.</p></div>
          <div className="scope-list">
            <div className="scope-row"><span className="scope-number">01</span><div><h3>Order facts and evidence</h3><p>A read-only order lookup with one matching source record and a demo answer.</p></div><span className="scope-badge">This increment</span></div>
            <div className="scope-row"><span className="scope-number">02</span><div><h3>Production capabilities</h3><p>Real sign-in, database, policy retrieval, live models, tickets and cloud delivery.</p></div><span className="scope-badge planned">Not implemented</span></div>
          </div>
        </section>
        <footer><span>OpsPilot <span className="footer-divider">/</span> Development workspace</span><span>Synthetic data · No real customer outcomes</span></footer>
      </main>
    </div>
  )
}
