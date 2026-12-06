import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { captureBrowserEvent, installBrowserErrorCapture, observedFetch, resetBrowserTelemetry } from './client'

function issued(overrides: Record<string, string | null> = {}): Response {
  const headers = new Headers({
    'x-opspilot-request-id': 'a'.repeat(32), 'x-opspilot-trace-id': 'b'.repeat(32),
    'x-opspilot-release-id': `sha256:${'c'.repeat(64)}`, 'x-opspilot-telemetry-receipt': 'd'.repeat(64),
  })
  for (const [name, value] of Object.entries(overrides)) {
    if (value === null) headers.delete(name)
    else headers.set(name, value)
  }
  return Response.json({ private: 'Never read or exported by telemetry' }, { headers })
}

const mockFetch = vi.fn<typeof fetch>()
let stop: (() => void) | undefined
beforeEach(() => { resetBrowserTelemetry(); mockFetch.mockReset(); vi.stubGlobal('fetch', mockFetch) })
afterEach(() => { stop?.(); stop = undefined; resetBrowserTelemetry(); vi.useRealTimers() })

async function activate(response = issued()): Promise<Response> {
  mockFetch.mockResolvedValueOnce(response)
  return observedFetch('session', '/api/me')
}

describe('server-issued browser diagnostics', () => {
  it('stays disabled without a complete server receipt and leaves response data untouched', async () => {
    const response = Response.json({ secret: 'private input' })
    await activate(response)
    expect(response.bodyUsed).toBe(false)
    expect(await captureBrowserEvent('browser_exception')).toBe(false)
    expect(mockFetch).toHaveBeenCalledOnce()
  })

  it('sends only a fixed code and one opaque receipt to a first-party bodyless endpoint', async () => {
    const response = await activate()
    mockFetch.mockResolvedValueOnce(new Response(null, { status: 204 }))
    expect(await captureBrowserEvent('browser_exception')).toBe(true)
    expect(response.bodyUsed).toBe(false)
    const [url, options] = mockFetch.mock.calls[1]!
    const target = new URL(String(url), window.location.origin)
    expect(target.origin).toBe(window.location.origin)
    expect(target.pathname).toBe('/api/telemetry/browser')
    expect([...target.searchParams.keys()]).toEqual(['event', 'receipt'])
    expect(target.searchParams.get('event')).toBe('browser_exception')
    expect(target.searchParams.get('receipt')).toBe('d'.repeat(64))
    expect(options).toMatchObject({ method: 'POST', credentials: 'same-origin', redirect: 'error', cache: 'no-store', referrerPolicy: 'no-referrer', headers: { Accept: 'application/json' } })
    expect(options?.body).toBeUndefined()
    expect(JSON.stringify(options)).not.toMatch(/private|token|stack|message|authorization/i)
    expect(await captureBrowserEvent('render_exception')).toBe(false)
    expect(mockFetch).toHaveBeenCalledTimes(2)
    expect([localStorage.length, sessionStorage.length]).toEqual([0, 0])
  })

  it.each([
    ['x-opspilot-request-id', null], ['x-opspilot-request-id', 'caller-selected'],
    ['x-opspilot-trace-id', '0'.repeat(31)], ['x-opspilot-trace-id', '0'.repeat(32)], ['x-opspilot-trace-id', 'A'.repeat(32)],
    ['x-opspilot-release-id', 'latest'], ['x-opspilot-release-id', 'git:main'],
    ['x-opspilot-telemetry-receipt', 'unsafe/private/input'], ['x-opspilot-telemetry-receipt', 'd'.repeat(65)],
    ['x-opspilot-run-id', 'syn-order-000101'], ['x-opspilot-run-id', 'run-' + 'a'.repeat(33)],
  ])('does not activate for invalid %s metadata', async (name, value) => {
    await activate(issued({ [name!]: value! }))
    expect(await captureBrowserEvent('browser_exception')).toBe(false)
    expect(mockFetch).toHaveBeenCalledOnce()
  })

  it.each(['local-unversioned', `git:${'a'.repeat(40)}`, `sha256:${'a'.repeat(64)}`])('accepts documented release identity %s', async (release) => {
    await activate(issued({ 'x-opspilot-release-id': release, 'x-opspilot-run-id': 'run-' + 'b'.repeat(32) }))
    mockFetch.mockResolvedValueOnce(new Response(null, { status: 204 }))
    expect(await captureBrowserEvent('browser_exception')).toBe(true)
  })

  it('does not accept externally served metadata or an external API response', async () => {
    mockFetch.mockResolvedValueOnce(issued())
    await observedFetch('session', 'https://outside.example.test/api/me')
    expect(await captureBrowserEvent('browser_exception')).toBe(false)
    const redirected = issued()
    Object.defineProperty(redirected, 'url', { value: 'https://outside.example.test/api/me' })
    await activate(redirected)
    expect(await captureBrowserEvent('browser_exception')).toBe(false)
  })

  it('clears old context when the next first-party response has no opt-in metadata', async () => {
    await activate()
    await activate(Response.json({ status: 'ok' }))
    expect(await captureBrowserEvent('browser_exception')).toBe(false)
    expect(mockFetch).toHaveBeenCalledTimes(2)
  })

  it('expires recent context after one minute without persisting it', async () => {
    vi.useFakeTimers()
    await activate()
    await vi.advanceTimersByTimeAsync(60_000)
    expect(await captureBrowserEvent('browser_exception')).toBe(false)
    expect(mockFetch).toHaveBeenCalledOnce()
  })

  it('bounds delivery even if a failed transport ignores abort and never resolves', async () => {
    vi.useFakeTimers()
    await activate()
    mockFetch.mockImplementationOnce(() => new Promise(() => {}))
    const result = captureBrowserEvent('browser_exception')
    await vi.advanceTimersByTimeAsync(2_001)
    expect(await result).toBe(false)
    expect(mockFetch.mock.calls[1]![1]?.signal?.aborted).toBe(true)
    expect(await captureBrowserEvent('browser_exception')).toBe(false)
    expect(mockFetch).toHaveBeenCalledTimes(2)
  })

  it('does not retry a refused or failed delivery and keeps business fetch usable', async () => {
    await activate()
    mockFetch.mockRejectedValueOnce(new Error('private transport detail'))
    expect(await captureBrowserEvent('browser_exception')).toBe(false)
    const next = Response.json({ status: 'ok' })
    mockFetch.mockResolvedValueOnce(next)
    expect(await observedFetch('health', '/api/health')).toBe(next)
    expect(mockFetch).toHaveBeenCalledTimes(3)
    expect(await captureBrowserEvent('browser_exception')).toBe(false)
  })

  it('limits bursts across freshly issued receipts and allows a later time window', async () => {
    vi.useFakeTimers()
    for (let index = 0; index < 11; index += 1) {
      await activate()
      if (index < 10) mockFetch.mockResolvedValueOnce(new Response(null, { status: 204 }))
      expect(await captureBrowserEvent('browser_exception')).toBe(index < 10)
    }
    expect(mockFetch).toHaveBeenCalledTimes(21)
    await vi.advanceTimersByTimeAsync(60_000)
    await activate()
    mockFetch.mockResolvedValueOnce(new Response(null, { status: 204 }))
    expect(await captureBrowserEvent('browser_exception')).toBe(true)
  })
})

describe('fixed browser error classifications', () => {
  it('captures an error event without reading its sensitive error fields', async () => {
    await activate()
    stop = installBrowserErrorCapture()
    expect(installBrowserErrorCapture()).toBe(stop)
    mockFetch.mockResolvedValueOnce(new Response(null, { status: 204 }))
    const event = new ErrorEvent('error')
    for (const field of ['message', 'error', 'filename', 'lineno', 'colno']) {
      Object.defineProperty(event, field, { get: () => { throw new Error('Must not inspect exception content') } })
    }
    expect(() => window.dispatchEvent(event)).not.toThrow()
    await vi.waitFor(() => expect(mockFetch).toHaveBeenCalledTimes(2))
    expect(String(mockFetch.mock.calls[1]![0])).toContain('event=browser_exception&receipt=')
  })

  it('captures rejected promises without reading the rejection reason', async () => {
    await activate()
    stop = installBrowserErrorCapture()
    mockFetch.mockResolvedValueOnce(new Response(null, { status: 204 }))
    const event = new Event('unhandledrejection')
    Object.defineProperty(event, 'reason', { get: () => { throw new Error('Must not inspect rejection content') } })
    window.dispatchEvent(event)
    await vi.waitFor(() => expect(mockFetch).toHaveBeenCalledTimes(2))
    expect(String(mockFetch.mock.calls[1]![0])).toContain('event=unhandled_rejection&receipt=')
  })

  it('ignores resource errors and stops capturing after listener cleanup', async () => {
    await activate()
    stop = installBrowserErrorCapture()
    window.dispatchEvent(new Event('error'))
    expect(mockFetch).toHaveBeenCalledOnce()
    stop()
    window.dispatchEvent(new ErrorEvent('error'))
    expect(mockFetch).toHaveBeenCalledOnce()
  })

  it('keeps a transport error unchanged and reports only a recent-request association', async () => {
    await activate()
    const failure = new Error('private failing URL and request data')
    mockFetch.mockRejectedValueOnce(failure).mockResolvedValueOnce(new Response(null, { status: 204 }))
    await expect(observedFetch('evidence', '/api/orders/private?query=private')).rejects.toBe(failure)
    await vi.waitFor(() => expect(mockFetch).toHaveBeenCalledTimes(3))
    expect(String(mockFetch.mock.calls[2]![0])).toMatch(/^\/api\/telemetry\/browser\?event=network_failure&receipt=[a-f0-9]{64}$/)
    expect(JSON.stringify(mockFetch.mock.calls[2])).not.toContain('private')
  })

  it('does not classify deliberate cancellation as a network incident', async () => {
    await activate()
    const controller = new AbortController(); controller.abort()
    mockFetch.mockRejectedValueOnce(new DOMException('Aborted', 'AbortError'))
    await expect(observedFetch('session', '/api/me', { signal: controller.signal })).rejects.toThrow()
    expect(mockFetch).toHaveBeenCalledTimes(2)
  })
})
