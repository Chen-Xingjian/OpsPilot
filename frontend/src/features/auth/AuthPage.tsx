import { useEffect, useRef, useState } from 'react'
import type { MouseEvent } from 'react'
import { endSession, fetchSession } from './api'
import type { SessionStatus } from './api'
import { navigateToLogout } from './navigation'
import './auth.css'

type View = SessionStatus | { state: 'loading' | 'unavailable' | 'signingout' | 'logoutfailed' | 'signinfailed' }

export function AuthPage() {
  const [view, setView] = useState<View>({ state: 'loading' })
  const [attempt, setAttempt] = useState(0)
  const logoutRequest = useRef<AbortController | null>(null)
  const [openingSignIn, setOpeningSignIn] = useState(false)
  const signInStarted = useRef(false)
  const signInDeadline = useRef<number | undefined>(undefined)

  useEffect(() => {
    const controller = new AbortController()
    void fetchSession(controller.signal).then((result) => {
      if (!controller.signal.aborted) setView(result)
    }).catch(() => {
      if (!controller.signal.aborted) setView({ state: 'unavailable' })
    })
    return () => {
      controller.abort()
      logoutRequest.current?.abort()
      window.clearTimeout(signInDeadline.current)
    }
  }, [attempt])

  useEffect(() => {
    function restore(event: PageTransitionEvent) {
      if (!event.persisted) return
      window.clearTimeout(signInDeadline.current)
      signInStarted.current = false
      setOpeningSignIn(false)
      setView({ state: 'loading' })
      setAttempt((value) => value + 1)
    }
    window.addEventListener('pageshow', restore)
    return () => window.removeEventListener('pageshow', restore)
  }, [])

  function startSignIn(event: MouseEvent<HTMLAnchorElement>) {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    if (signInStarted.current) {
      event.preventDefault()
      return
    }
    signInStarted.current = true
    setOpeningSignIn(true)
    signInDeadline.current = window.setTimeout(() => {
      setOpeningSignIn(false)
      setView({ state: 'signinfailed' })
    }, 8000)
  }

  function retry() {
    window.clearTimeout(signInDeadline.current)
    signInStarted.current = false
    setOpeningSignIn(false)
    setView({ state: 'loading' })
    setAttempt((value) => value + 1)
  }

  async function logout() {
    if (view.state !== 'signedin' || logoutRequest.current) return
    const controller = new AbortController()
    logoutRequest.current = controller
    const csrfToken = view.identity.csrf_token
    setView({ state: 'signingout' })
    try {
      const url = await endSession(csrfToken, controller.signal, view.mode)
      if (!controller.signal.aborted) navigateToLogout(url)
    } catch {
      if (!controller.signal.aborted) setView({ state: 'logoutfailed' })
    } finally {
      logoutRequest.current = null
    }
  }

  return (
    <div className="workspace">
      <a className="skip-link" href="#main">Skip to content</a>
      <header className="topbar">
        <a className="brand" href="/" aria-label="OpsPilot home">OpsPilot</a>
        <span className="environment">Account access</span>
      </header>
      <main id="main" className="auth-page">
        <div className="eyebrow">Account and session</div>
        <div className="intro">
          <h1>Your OpsPilot session<span>.</span></h1>
          <p>Sign in through the configured identity service. Your organization and role come from the server.</p>
        </div>
        <section className="auth-card" aria-labelledby="auth-title" aria-busy={view.state === 'loading' || view.state === 'signingout'}>
          {view.state === 'loading' && <div role="status"><h2 id="auth-title">Checking your session</h2><p>Waiting for the account service.</p></div>}
          {view.state === 'unconfigured' && <>
            <div role="status"><h2 id="auth-title">Sign-in is not configured</h2><p>This environment has no configured Cognito sign-in service. No account session has been created.</p></div>
            <p>Ask the project operator to configure account access for this environment.</p>
            <button type="button" onClick={retry}>Check again</button>
          </>}
          {view.state === 'signedout' && <>
            <div role="status"><h2 id="auth-title">You are signed out</h2><p>{view.mode === 'local_rehearsal' ? 'Continue to the synthetic local rehearsal sign-in. This does not verify Cognito.' : 'Continue to Cognito, the configured account sign-in service.'}</p></div>
            <a className="auth-primary" href="/api/auth/login" onClick={startSignIn} aria-disabled={openingSignIn || undefined}>{openingSignIn ? 'Opening sign-in…' : 'Sign in'}</a>
            {openingSignIn && <p role="status">Opening the sign-in page. Please wait.</p>}
            <p className="auth-note">If sign-in was cancelled or denied, you can try again. This page does not create or assign organization access.</p>
          </>}
          {view.state === 'signinfailed' && <>
            <div role="alert"><h2 id="auth-title">Sign-in did not open</h2><p>The sign-in page did not open in time. Check your session before trying again.</p></div>
            <button type="button" onClick={retry}>Check session</button>
          </>}
          {view.state === 'signedin' && <>
            <div role="status"><h2 id="auth-title">You are signed in</h2><p>{view.mode === 'local_rehearsal' ? 'Your synthetic local rehearsal session is active. This does not verify Cognito sign-in or production readiness.' : 'Your server session is active.'}</p></div>
            <dl className="auth-identity">
              <div><dt>User</dt><dd>{view.identity.user_id}</dd></div>
              <div><dt>Organization</dt><dd>{view.identity.org_id}</dd></div>
              <div><dt>Role</dt><dd>{view.identity.role}</dd></div>
            </dl>
            <p><a className="auth-primary" href="/workbench">Open order workbench</a></p>
            <p><a href="/analytics">Open operational analysis</a></p>
            <button type="button" onClick={() => { void logout() }}>Sign out</button>
          </>}
          {view.state === 'signingout' && <div role="status"><h2 id="auth-title">Signing out</h2><p>Ending the server session and completing sign-out.</p></div>}
          {view.state === 'unavailable' && <>
            <div role="alert"><h2 id="auth-title">Session unavailable</h2><p>The account service could not verify your session. No sign-in result is assumed.</p></div>
            <button type="button" onClick={retry}>Check again</button>
          </>}
          {view.state === 'logoutfailed' && <>
            <div role="alert"><h2 id="auth-title">Sign-out could not be confirmed</h2><p>The server session may have ended, but sign-out from the identity service is not confirmed. Check your session before trying again.</p></div>
            <button type="button" onClick={retry}>Check session</button>
          </>}
        </section>
        <p className="auth-demo-link"><a href="/">Return to home</a></p>
        {view.state === 'unconfigured' && <p className="auth-note">The synthetic demo runs on a separate local development server and uses its own development identity.</p>}
        <footer><span>OpsPilot / Account access</span><span>Session status is verified by the server</span></footer>
      </main>
    </div>
  )
}
