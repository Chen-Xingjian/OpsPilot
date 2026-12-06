import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchHealth } from './health'

const healthy = { status: 'ok', service: 'opspilot-api', version: '0.1.0', scope: 'skeleton' }

describe('health API boundary', () => {
  const mockFetch = vi.fn<typeof fetch>()

  beforeEach(() => {
    mockFetch.mockReset()
    vi.stubGlobal('fetch', mockFetch)
  })

  it('accepts the backend contract without sending credentials', async () => {
    mockFetch.mockResolvedValue(Response.json(healthy))
    const signal = new AbortController().signal
    await expect(fetchHealth(signal)).resolves.toEqual(healthy)
    expect(mockFetch).toHaveBeenCalledWith('/api/health', expect.objectContaining({
      signal, credentials: 'omit', cache: 'no-store',
    }))
  })

  it('rejects an HTTP failure even when its body resembles a healthy response', async () => {
    mockFetch.mockResolvedValue(Response.json(healthy, { status: 503 }))
    await expect(fetchHealth(new AbortController().signal)).rejects.toThrow('successful health response')
  })

  it.each([
    null,
    {},
    { ...healthy, status: 'degraded' },
    { ...healthy, service: 'another-service' },
    { ...healthy, version: 1 },
    { ...healthy, version: '' },
    { ...healthy, scope: 'production' },
  ])('rejects malformed or unexpected service data: %j', async (body) => {
    mockFetch.mockResolvedValue(Response.json(body))
    await expect(fetchHealth(new AbortController().signal)).rejects.toThrow('invalid health data')
  })

  it('rejects an HTML fallback instead of reporting a false healthy API', async () => {
    mockFetch.mockResolvedValue(new Response('<html>Frontend fallback</html>'))
    await expect(fetchHealth(new AbortController().signal)).rejects.toThrow('invalid health data')
  })

  it('propagates network failure', async () => {
    mockFetch.mockRejectedValue(new TypeError('Failed to fetch'))
    await expect(fetchHealth(new AbortController().signal)).rejects.toThrow('Failed to fetch')
  })
})
