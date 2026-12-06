import { observedFetch } from '../../observability/client'
export interface SessionIdentity {
  user_id: string
  org_id: string
  role: 'service' | 'analyst' | 'admin'
  csrf_token: string
}

export type AuthMode = 'cognito' | 'local_rehearsal'

export type SessionStatus =
  | { state: 'unconfigured' }
  | { state: 'signedout'; mode?: AuthMode }
  | { state: 'signedin'; identity: SessionIdentity; mode?: AuthMode }

function fields(value: unknown, names: string[]): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value) &&
    Object.keys(value).length === names.length && names.every((name) => Object.hasOwn(value, name))
}

function identity(value: unknown): value is SessionIdentity {
  return fields(value, ['user_id', 'org_id', 'role', 'csrf_token']) &&
    typeof value.user_id === 'string' && /^[A-Za-z0-9_-]{1,64}$/.test(value.user_id) &&
    typeof value.org_id === 'string' && /^[A-Za-z0-9_-]{1,64}$/.test(value.org_id) &&
    typeof value.role === 'string' && ['service', 'analyst', 'admin'].includes(value.role) &&
    typeof value.csrf_token === 'string' && /^[A-Za-z0-9_-]{32,128}$/.test(value.csrf_token)
}

async function bounded<T>(signal: AbortSignal, operation: (signal: AbortSignal) => Promise<T>): Promise<T> {
  const controller = new AbortController()
  let timer: number | undefined
  let rejectAbort: (() => void) | undefined
  const interrupted = new Promise<never>((_resolve, reject) => {
    rejectAbort = () => {
      controller.abort()
      reject(new Error('The session request could not finish.'))
    }
    timer = window.setTimeout(rejectAbort, 5000)
    signal.addEventListener('abort', rejectAbort, { once: true })
    if (signal.aborted) rejectAbort()
  })
  try {
    if (signal.aborted) return await interrupted
    return await Promise.race([operation(controller.signal), interrupted])
  } finally {
    window.clearTimeout(timer)
    if (rejectAbort) signal.removeEventListener('abort', rejectAbort)
  }
}

function options(signal: AbortSignal): RequestInit {
  return { signal, credentials: 'same-origin', cache: 'no-store', redirect: 'error', headers: { Accept: 'application/json' } }
}

export async function fetchSession(signal: AbortSignal): Promise<SessionStatus> {
  return bounded(signal, async (requestSignal) => {
    const response = await observedFetch('session', '/api/auth/status', options(requestSignal))
    if (response.status !== 200) throw new Error('Session status is unavailable.')
    const status: unknown = await response.json()
    if (!fields(status, ['mode']) || typeof status.mode !== 'string' || !['cognito', 'local_rehearsal', 'unconfigured'].includes(status.mode)) {
      throw new Error('Session status could not be verified.')
    }
    requestSignal.throwIfAborted()
    if (status.mode === 'unconfigured') return { state: 'unconfigured' }
    const sessionResponse = await observedFetch('session', '/api/me', options(requestSignal))
    if (sessionResponse.status === 401) return status.mode === 'local_rehearsal' ? { state: 'signedout', mode: 'local_rehearsal' } : { state: 'signedout' }
    if (sessionResponse.status !== 200) throw new Error('The session could not be verified.')
    const body: unknown = await sessionResponse.json()
    if (!identity(body)) throw new Error('The session could not be verified.')
    return status.mode === 'local_rehearsal' ? { state: 'signedin', identity: body, mode: 'local_rehearsal' } : { state: 'signedin', identity: body }
  })
}

export function safeLogoutUrl(value: unknown, origin: string, mode: AuthMode = 'cognito'): string {
  if (typeof value !== 'string' || value.length > 2048) throw new Error('The sign-out address could not be verified.')
  const target = new URL(value)
  if (mode === 'local_rehearsal') {
    if (value !== `${origin}/auth` || target.origin !== origin || target.pathname !== '/auth' || target.search || target.hash || target.username || target.password) throw new Error('The sign-out address could not be verified.')
    return target.href
  }
  if (target.protocol !== 'https:' || target.username || target.password || target.port || target.hash ||
    target.pathname !== '/logout' ||
    !/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.auth\.ap-southeast-1\.amazoncognito\.com$/.test(target.hostname)) {
    throw new Error('The sign-out address could not be verified.')
  }
  const keys = [...target.searchParams.keys()].sort()
  const client = target.searchParams.get('client_id')
  const redirect = target.searchParams.get('logout_uri')
  if (keys.join(',') !== 'client_id,logout_uri' || !client || !/^[a-z0-9]{1,128}$/.test(client) || !redirect) {
    throw new Error('The sign-out address could not be verified.')
  }
  const returnTo = new URL(redirect)
  if (returnTo.origin !== origin || returnTo.pathname !== '/auth' || returnTo.search || returnTo.hash || returnTo.username || returnTo.password) {
    throw new Error('The sign-out address could not be verified.')
  }
  return target.href
}

export async function endSession(csrfToken: string, signal: AbortSignal, mode: AuthMode = 'cognito'): Promise<string> {
  return bounded(signal, async (requestSignal) => {
    const response = await observedFetch('signout', '/api/auth/logout', {
      ...options(requestSignal), method: 'POST',
      headers: { Accept: 'application/json', 'X-CSRF-Token': csrfToken },
    })
    if (response.status !== 200) throw new Error('Sign-out could not be confirmed.')
    const body: unknown = await response.json()
    if (!fields(body, ['logout_url'])) throw new Error('Sign-out could not be confirmed.')
    return safeLogoutUrl(body.logout_url, window.location.origin, mode)
  })
}
