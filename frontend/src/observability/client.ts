/** First-party fixed-code error capture. No messages, URLs, bodies or storage. */
export type BrowserEventCode = 'browser_exception' | 'unhandled_rejection' | 'render_exception' | 'network_failure'
export type ApiOperation = 'health' | 'demo_order' | 'session' | 'signout' | 'evidence' | 'answer' | 'ticket' | 'analytics'

interface RecentRequest {
  receipt: string
  expiresAt: number
}

const CODES = new Set<BrowserEventCode>(['browser_exception', 'unhandled_rejection', 'render_exception', 'network_failure'])
const HEX_ID = /^[a-f0-9]{32}$/
const RECEIPT = /^(?:[a-f0-9]{32}|[a-f0-9]{64})$/
const RELEASE = /^(?:git:[a-f0-9]{40}|sha256:[a-f0-9]{64}|local-unversioned)$/
const RUN = /^run-[a-f0-9]{32}$/
const CONTEXT_TTL_MS = 60_000
const DELIVERY_TIMEOUT_MS = 2_000
const MAX_DELIVERIES_PER_MINUTE = 10
let recentRequest: RecentRequest | null = null
let windowStartedAt = 0
let deliveries = 0
let uninstall: (() => void) | undefined

/** Reset transient diagnostics; never touches business state or browser storage. */
export function resetBrowserTelemetry(): void {
  recentRequest = null
  windowStartedAt = 0
  deliveries = 0
}

function firstPartyApi(input: RequestInfo | URL): boolean {
  try {
    const value = input instanceof Request ? input.url : String(input)
    const target = new URL(value, window.location.origin)
    return target.origin === window.location.origin && target.pathname.startsWith('/api/') && target.pathname !== '/api/telemetry/browser'
  } catch { return false }
}

function rememberResponse(response: Response): void {
  // Receiving a complete server-issued receipt is the sole activation signal.
  // We intentionally retain only its opaque reference, not raw response data.
  recentRequest = null
  try {
    if (response.url && new URL(response.url).origin !== window.location.origin) return
    const request = response.headers.get('x-opspilot-request-id')
    const trace = response.headers.get('x-opspilot-trace-id')
    const release = response.headers.get('x-opspilot-release-id')
    const receipt = response.headers.get('x-opspilot-telemetry-receipt')
    const run = response.headers.get('x-opspilot-run-id')
    if (!request || !HEX_ID.test(request) || /^0+$/.test(request) || !trace || !HEX_ID.test(trace) || /^0+$/.test(trace) || !release || !RELEASE.test(release) || !receipt || !RECEIPT.test(receipt) || (run !== null && !RUN.test(run))) return
    recentRequest = { receipt, expiresAt: Date.now() + CONTEXT_TTL_MS }
  } catch {
    // Malformed or absent telemetry metadata never changes request behavior.
  }
}

/** Link an error to a recent completed request, never assert browser causality. */
export async function captureBrowserEvent(event: BrowserEventCode): Promise<boolean> {
  try {
    if (!CODES.has(event)) return false
    const now = Date.now(), context = recentRequest
    recentRequest = null // A receipt is consumed once, even if delivery fails.
    if (context === null || now >= context.expiresAt) return false
    if (now < windowStartedAt || now - windowStartedAt >= 60_000) {
      windowStartedAt = now
      deliveries = 0
    }
    if (deliveries >= MAX_DELIVERIES_PER_MINUTE) return false
    deliveries += 1
    const controller = new AbortController()
    let timeout: number | undefined
    const expired = new Promise<boolean>((resolve) => {
      timeout = window.setTimeout(() => { controller.abort(); resolve(false) }, DELIVERY_TIMEOUT_MS)
    })
    try {
      // Deliberately use the original fetch API, not observedFetch: no recursion,
      // user data, copied credentials, response parsing or retries.
      // Same-origin transport can carry its ambient HttpOnly session cookie.
      const delivered = fetch(`/api/telemetry/browser?${new URLSearchParams({ event, receipt: context.receipt })}`, {
        method: 'POST', credentials: 'same-origin', cache: 'no-store', redirect: 'error',
        referrerPolicy: 'no-referrer', headers: { Accept: 'application/json' }, signal: controller.signal,
      }).then((response) => response.ok).catch(() => false)
      return await Promise.race([delivered, expired])
    } finally { window.clearTimeout(timeout) }
  } catch { return false }
}

/** Keep fetch semantics intact while accepting only first-party server receipts. */
export async function observedFetch(_operation: ApiOperation, input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const observed = firstPartyApi(input)
  try {
    const response = await fetch(input, init)
    if (observed) rememberResponse(response)
    return response
  } catch (error) {
    // A transport failure has no response of its own. Any emitted event is only
    // related to the prior completed request; cancellation is not an incident.
    const signal = init?.signal ?? (input instanceof Request ? input.signal : undefined)
    if (observed && !signal?.aborted) void captureBrowserEvent('network_failure')
    throw error
  }
}

/** Install fixed-code listeners; raw browser exception objects are never read. */
export function installBrowserErrorCapture(): () => void {
  if (uninstall) return uninstall
  const exception = (event: Event) => {
    if (event instanceof ErrorEvent) void captureBrowserEvent('browser_exception')
  }
  const rejection = () => { void captureBrowserEvent('unhandled_rejection') }
  window.addEventListener('error', exception)
  window.addEventListener('unhandledrejection', rejection)
  let active = true
  uninstall = () => {
    if (!active) return
    active = false
    window.removeEventListener('error', exception)
    window.removeEventListener('unhandledrejection', rejection)
    resetBrowserTelemetry()
    uninstall = undefined
  }
  return uninstall
}
