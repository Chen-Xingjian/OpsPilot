import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchSession, safeLogoutUrl } from './api'

const origin = 'http://127.0.0.1:5173'
const query = `?client_id=client123&logout_uri=${encodeURIComponent(`${origin}/auth`)}`
const base = 'https://opspilot.auth.ap-southeast-1.amazoncognito.com'
const credentialTarget = new URL(`${base}/logout${query}`)
credentialTarget.username = 'synthetic'
credentialTarget.password = crypto.randomUUID()

describe('logout redirect boundary', () => {
  it('accepts the configured regional Cognito sign-out route and same-origin return path', () => {
    expect(safeLogoutUrl(`${base}/logout${query}`, origin)).toBe(`${base}/logout${query}`)
  })

  it.each([
    `http://opspilot.auth.ap-southeast-1.amazoncognito.com/logout${query}`,
    `https://opspilot.auth.ap-southeast-1.amazoncognito.com.attacker.invalid/logout${query}`,
    `https://attacker.invalid/logout${query}`,
    `https://opspilot.auth.us-east-1.amazoncognito.com/logout${query}`,
    credentialTarget.href,
    `${base}:444/logout${query}`,
    `${base}/oauth2/authorize${query}`,
    `${base}/logout/${query}`,
    `${base}/logout${query}#token`,
    `${base}/logout${query}&client_id=second`,
    `${base}/logout${query}&access_token=secret`,
    `${base}/logout?client_id=client123&logout_uri=https%3A%2F%2Fattacker.invalid%2Fauth`,
    `${base}/logout?client_id=client123&logout_uri=${encodeURIComponent(`${origin}/auth?token=secret`)}`,
    `${base}/logout?client_id=client123&logout_uri=${encodeURIComponent(`${origin}/`)}`,
    `${base}/logout`,
    '/logout',
    'javascript:alert(1)',
    null,
  ])('rejects unsafe or unexpected sign-out targets: %s', (value) => {
    expect(() => safeLogoutUrl(value, origin)).toThrow()
  })
})

describe('session response validation', () => {
  const mockFetch = vi.fn<typeof fetch>()
  const valid = { user_id: 'user-1', org_id: 'org-1', role: 'service', csrf_token: 'c'.repeat(64) }

  beforeEach(() => {
    mockFetch.mockReset()
    vi.stubGlobal('fetch', mockFetch)
  })

  it.each([
    { mode: 'fake' }, { mode: 'cognito', access_token: 'secret' }, { mode: ['cognito'] }, [], null,
  ])('rejects unexpected configuration payload %s', async (body) => {
    mockFetch.mockResolvedValueOnce(Response.json(body))
    await expect(fetchSession(new AbortController().signal)).rejects.toThrow()
    expect(mockFetch).toHaveBeenCalledOnce()
  })

  it.each([
    { ...valid, role: 'superuser' },
    { ...valid, role: ['service'] },
    { ...valid, user_id: '' },
    { ...valid, org_id: '<script>alert(1)</script>' },
    { ...valid, csrf_token: 'short' },
    { ...valid, access_token: 'secret' },
    { ...valid, org_id: undefined },
    null,
  ])('rejects invalid or token-bearing identity payload %s', async (body) => {
    mockFetch.mockResolvedValueOnce(Response.json({ mode: 'cognito' }))
    mockFetch.mockResolvedValueOnce(Response.json(body))
    await expect(fetchSession(new AbortController().signal)).rejects.toThrow()
  })

  it('rejects invalid JSON without forwarding its raw parsing failure', async () => {
    mockFetch.mockResolvedValueOnce(new Response('not json', { status: 200 }))
    await expect(fetchSession(new AbortController().signal)).rejects.toThrow()
  })
})

describe('explicit synthetic rehearsal mode', () => {
  it('reports the local mode only when the status route names it explicitly', async () => {
    const identity = { user_id: 'user-1', org_id: 'org-1', role: 'service', csrf_token: 'c'.repeat(64) }
    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockResolvedValueOnce(Response.json({ mode: 'local_rehearsal' })).mockResolvedValueOnce(Response.json(identity)))
    await expect(fetchSession(new AbortController().signal)).resolves.toEqual({ state: 'signedin', identity, mode: 'local_rehearsal' })
  })
  it('preserves the local mode when sign-in is needed', async () => {
    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockResolvedValueOnce(Response.json({ mode: 'local_rehearsal' })).mockResolvedValueOnce(Response.json({}, { status: 401 })))
    await expect(fetchSession(new AbortController().signal)).resolves.toEqual({ state: 'signedout', mode: 'local_rehearsal' })
  })
  it('allows only the exact same-origin auth page for known local-mode sign-out', () => {
    expect(safeLogoutUrl(`${origin}/auth`, origin, 'local_rehearsal')).toBe(`${origin}/auth`)
    expect(() => safeLogoutUrl(`${origin}/auth`, origin)).toThrow()
  })
  it.each(['/auth', `${origin}/auth?token=x`, `${origin}/auth#x`, `${origin}/auth/`, 'https://attacker.invalid/auth', 'javascript:alert(1)', `${base}/logout${query}`])('rejects an unexpected local-mode logout target %s', (target) => {
    expect(() => safeLogoutUrl(target, origin, 'local_rehearsal')).toThrow()
  })
})
