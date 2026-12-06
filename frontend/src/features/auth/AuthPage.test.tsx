import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AuthPage } from './AuthPage'
import { navigateToLogout } from './navigation'

vi.mock('./navigation', () => ({ navigateToLogout: vi.fn() }))

const session = { user_id: 'user-1', org_id: 'org-1', role: 'service', csrf_token: 'c'.repeat(64) }
const logoutUrl = `https://opspilot.auth.ap-southeast-1.amazoncognito.com/logout?client_id=client123&logout_uri=${encodeURIComponent(`${window.location.origin}/auth`)}`

describe('account session page', () => {
  const mockFetch = vi.fn<typeof fetch>()

  beforeEach(() => {
    mockFetch.mockReset()
    vi.mocked(navigateToLogout).mockReset()
    vi.stubGlobal('fetch', mockFetch)
  })

  afterEach(() => vi.useRealTimers())

  function configured() {
    mockFetch.mockResolvedValueOnce(Response.json({ mode: 'cognito' }))
  }

  function signedIn() {
    configured()
    mockFetch.mockResolvedValueOnce(Response.json(session))
  }

  it('shows configuration status without simulating a successful sign-in', async () => {
    mockFetch.mockResolvedValueOnce(Response.json({ mode: 'unconfigured' }))
    render(<AuthPage />)
    expect(screen.getByRole('status')).toHaveTextContent('Checking your session')
    expect(await screen.findByRole('heading', { name: 'Sign-in is not configured' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Sign in' })).not.toBeInTheDocument()
    expect(mockFetch).toHaveBeenCalledOnce()
    expect(screen.getByRole('link', { name: 'Return to home' })).toHaveAttribute('href', '/')
    expect(screen.getByText(/The synthetic demo runs on a separate local development server/)).toBeInTheDocument()
  })

  it('starts sign-in only through a fixed same-origin browser route', async () => {
    configured()
    mockFetch.mockResolvedValueOnce(Response.json({ error: 'internal detail' }, { status: 401 }))
    render(<AuthPage />)
    const signIn = await screen.findByRole('link', { name: 'Sign in' })
    expect(signIn).toHaveAttribute('href', '/api/auth/login')
    expect(screen.getByRole('status')).toHaveTextContent('You are signed out')
    expect(screen.queryByText('internal detail')).not.toBeInTheDocument()
    expect(mockFetch.mock.calls.map(([url]) => url)).toEqual(['/api/auth/status', '/api/me'])
    for (const [, options] of mockFetch.mock.calls) {
      expect(options).toMatchObject({ credentials: 'same-origin', cache: 'no-store', redirect: 'error' })
    }
  })

  function observeSignInNavigation() {
    const cancelled: boolean[] = []
    const observer = (event: MouseEvent) => {
      if (!(event.target instanceof Element) || !event.target.closest('a[href="/api/auth/login"]')) return
      cancelled.push(event.defaultPrevented)
      event.preventDefault()
    }
    document.addEventListener('click', observer)
    return { cancelled, stop: () => document.removeEventListener('click', observer) }
  }

  it('acknowledges one sign-in click immediately and blocks a duplicate activation', async () => {
    configured()
    mockFetch.mockResolvedValueOnce(Response.json({}, { status: 401 }))
    render(<AuthPage />)
    const link = await screen.findByRole('link', { name: /^Sign in$/ })
    const navigation = observeSignInNavigation()
    try {
      fireEvent.click(link)
      expect(screen.getByText('Opening the sign-in page. Please wait.')).toBeInTheDocument()
      expect(link).toHaveAttribute('aria-disabled', 'true')
      fireEvent.click(link)
      expect(navigation.cancelled).toEqual([false, true])
      expect(mockFetch).toHaveBeenCalledTimes(2)
    } finally {
      navigation.stop()
    }
  })

  it('bounds a sign-in that never leaves the page and rechecks the server before retrying', async () => {
    configured()
    mockFetch.mockResolvedValueOnce(Response.json({}, { status: 401 }))
    render(<AuthPage />)
    const link = await screen.findByRole('link', { name: /^Sign in$/ })
    const navigation = observeSignInNavigation()
    vi.useFakeTimers()
    try {
      fireEvent.click(link)
      await act(() => vi.advanceTimersByTimeAsync(7999))
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
      await act(() => vi.advanceTimersByTimeAsync(1))
      expect(screen.getByRole('alert')).toHaveTextContent('Sign-in did not open')
      expect(screen.queryByRole('link', { name: /^Sign in$/ })).not.toBeInTheDocument()
      expect(screen.queryByRole('heading', { name: 'You are signed in' })).not.toBeInTheDocument()
      signedIn()
      await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Check session' })) })
      expect(screen.getByRole('heading', { name: 'You are signed in' })).toBeInTheDocument()
      expect(navigation.cancelled).toEqual([false])
    } finally {
      navigation.stop()
    }
  })

  it.each(['metaKey', 'ctrlKey', 'shiftKey', 'altKey'])('preserves %s link behavior without blocking the current account page', async (modifier) => {
    configured()
    mockFetch.mockResolvedValueOnce(Response.json({}, { status: 401 }))
    render(<AuthPage />)
    const link = await screen.findByRole('link', { name: /^Sign in$/ })
    const navigation = observeSignInNavigation()
    try {
      fireEvent.click(link, { [modifier]: true })
      expect(link).not.toHaveAttribute('aria-disabled', 'true')
      expect(screen.queryByText('Opening the sign-in page. Please wait.')).not.toBeInTheDocument()
      expect(navigation.cancelled).toEqual([false])
    } finally {
      navigation.stop()
    }
  })

  it('rechecks a restored back-forward page instead of leaving sign-in disabled', async () => {
    configured()
    mockFetch.mockResolvedValueOnce(Response.json({}, { status: 401 }))
    render(<AuthPage />)
    const link = await screen.findByRole('link', { name: /^Sign in$/ })
    const navigation = observeSignInNavigation()
    try {
      fireEvent.click(link)
      signedIn()
      const restored = new Event('pageshow')
      Object.defineProperty(restored, 'persisted', { value: true })
      await act(async () => { fireEvent(window, restored) })
      expect(screen.getByRole('heading', { name: 'You are signed in' })).toBeInTheDocument()
      expect(screen.queryByText('Opening the sign-in page. Please wait.')).not.toBeInTheDocument()
    } finally {
      navigation.stop()
    }
  })

  it('clears a pending sign-in deadline when the account page unmounts', async () => {
    configured()
    mockFetch.mockResolvedValueOnce(Response.json({}, { status: 401 }))
    const page = render(<AuthPage />)
    const link = await screen.findByRole('link', { name: /^Sign in$/ })
    const navigation = observeSignInNavigation()
    vi.useFakeTimers()
    try {
      fireEvent.click(link)
      page.unmount()
      expect(vi.getTimerCount()).toBe(0)
    } finally {
      navigation.stop()
    }
  })

  it('shows only verified session fields and never puts CSRF material in the DOM or browser storage', async () => {
    const storage = vi.spyOn(Storage.prototype, 'setItem')
    signedIn()
    render(<AuthPage />)
    expect(await screen.findByRole('heading', { name: 'You are signed in' })).toBeInTheDocument()
    expect(screen.getByText('user-1')).toBeInTheDocument()
    expect(screen.getByText('org-1')).toBeInTheDocument()
    expect(screen.getByText('service')).toBeInTheDocument()
    expect(document.body).not.toHaveTextContent(session.csrf_token)
    expect(storage).not.toHaveBeenCalled()
    expect(screen.queryByText(/The synthetic demo runs/)).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Return to home' })).toHaveAttribute('href', '/')
  })

  it.each([403, 503])('does not treat HTTP %s as signed out or expose backend errors', async (status) => {
    configured()
    mockFetch.mockResolvedValueOnce(Response.json({ message: 'private backend data' }, { status }))
    render(<AuthPage />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Session unavailable')
    expect(screen.queryByRole('link', { name: 'Sign in' })).not.toBeInTheDocument()
    expect(screen.queryByText('private backend data')).not.toBeInTheDocument()
  })

  it('recovers after a failed check without showing stale session data', async () => {
    mockFetch.mockRejectedValueOnce(new Error('private data'))
    signedIn()
    render(<AuthPage />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Session unavailable')
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }))
    expect(await screen.findByRole('heading', { name: 'You are signed in' })).toBeInTheDocument()
  })

  it('signs out using the in-memory CSRF value and follows only a validated Cognito logout URL', async () => {
    const storage = vi.spyOn(Storage.prototype, 'setItem')
    signedIn()
    mockFetch.mockResolvedValueOnce(Response.json({ logout_url: logoutUrl }))
    render(<AuthPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Sign out' }))
    expect(screen.queryByText('user-1')).not.toBeInTheDocument()
    await vi.waitFor(() => expect(navigateToLogout).toHaveBeenCalledWith(logoutUrl))
    expect(mockFetch).toHaveBeenLastCalledWith('/api/auth/logout', expect.objectContaining({
      method: 'POST', credentials: 'same-origin', redirect: 'error',
      headers: { Accept: 'application/json', 'X-CSRF-Token': session.csrf_token },
    }))
    expect(storage).not.toHaveBeenCalled()
  })

  it.each([403, 503])('treats failed logout HTTP %s as uncertain and rechecks before another attempt', async (status) => {
    signedIn()
    mockFetch.mockResolvedValueOnce(Response.json({ detail: 'private logout data' }, { status }))
    configured()
    mockFetch.mockResolvedValueOnce(Response.json({}, { status: 401 }))
    render(<AuthPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Sign out' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Sign-out could not be confirmed')
    expect(screen.queryByText('private logout data')).not.toBeInTheDocument()
    expect(navigateToLogout).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Check session' }))
    expect(await screen.findByRole('heading', { name: 'You are signed out' })).toBeInTheDocument()
  })

  it('does not navigate to an unsafe logout URL', async () => {
    signedIn()
    mockFetch.mockResolvedValueOnce(Response.json({ logout_url: 'https://attacker.invalid/logout' }))
    render(<AuthPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Sign out' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Sign-out could not be confirmed')
    expect(navigateToLogout).not.toHaveBeenCalled()
  })

  it('bounds a stalled check to five seconds even when fetch ignores cancellation, and discards late data', async () => {
    vi.useFakeTimers()
    let resolveLate: ((response: Response) => void) | undefined
    let requestSignal: AbortSignal | null | undefined
    mockFetch.mockImplementationOnce((_url, options) => {
      requestSignal = options?.signal
      return new Promise((resolve) => { resolveLate = resolve })
    })
    render(<AuthPage />)
    await act(() => vi.advanceTimersByTimeAsync(5000))
    expect(requestSignal?.aborted).toBe(true)
    expect(screen.getByRole('alert')).toHaveTextContent('Session unavailable')
    await act(async () => { resolveLate?.(Response.json({ mode: 'unconfigured' })) })
    expect(screen.getByRole('alert')).toHaveTextContent('Session unavailable')
    expect(screen.queryByText('Sign-in is not configured')).not.toBeInTheDocument()
  })

  it('bounds logout and refuses a late redirect after the timeout', async () => {
    signedIn()
    let resolveLate: ((response: Response) => void) | undefined
    mockFetch.mockImplementationOnce(() => new Promise((resolve) => { resolveLate = resolve }))
    render(<AuthPage />)
    const signOut = await screen.findByRole('button', { name: 'Sign out' })
    vi.useFakeTimers()
    fireEvent.click(signOut)
    await act(() => vi.advanceTimersByTimeAsync(5000))
    expect(screen.getByRole('alert')).toHaveTextContent('Sign-out could not be confirmed')
    await act(async () => { resolveLate?.(Response.json({ logout_url: logoutUrl })) })
    expect(navigateToLogout).not.toHaveBeenCalled()
  })

  it('aborts its check on unmount', () => {
    let signal: AbortSignal | null | undefined
    mockFetch.mockImplementation((_url, options) => {
      signal = options?.signal
      return new Promise(() => {})
    })
    const page = render(<AuthPage />)
    page.unmount()
    expect(signal?.aborted).toBe(true)
  })

  it('aborts logout on unmount and ignores its late redirect', async () => {
    signedIn()
    let signal: AbortSignal | null | undefined
    let resolveLate: ((response: Response) => void) | undefined
    mockFetch.mockImplementationOnce((_url, options) => {
      signal = options?.signal
      return new Promise((resolve) => { resolveLate = resolve })
    })
    const page = render(<AuthPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Sign out' }))
    page.unmount()
    expect(signal?.aborted).toBe(true)
    await act(async () => { resolveLate?.(Response.json({ logout_url: logoutUrl })) })
    expect(navigateToLogout).not.toHaveBeenCalled()
  })
})

describe('synthetic local rehearsal account', () => {
  it('labels the synthetic session, links the workbench and uses a bounded local sign-out route', async () => {
    const mockFetch = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(Response.json({ mode: 'local_rehearsal' }))
      .mockResolvedValueOnce(Response.json(session))
      .mockResolvedValueOnce(Response.json({ logout_url: `${window.location.origin}/auth` }))
    vi.stubGlobal('fetch', mockFetch)
    vi.mocked(navigateToLogout).mockReset()
    render(<AuthPage />)
    expect(await screen.findByText(/Your synthetic local rehearsal session is active/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open order workbench' })).toHaveAttribute('href', '/workbench')
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }))
    await vi.waitFor(() => expect(navigateToLogout).toHaveBeenCalledWith(`${window.location.origin}/auth`))
  })
  it('labels local sign-in before the user leaves for the server-owned login route', async () => {
    vi.stubGlobal('fetch', vi.fn<typeof fetch>()
      .mockResolvedValueOnce(Response.json({ mode: 'local_rehearsal' }))
      .mockResolvedValueOnce(Response.json({}, { status: 401 })))
    render(<AuthPage />)
    expect(await screen.findByText(/Continue to the synthetic local rehearsal sign-in/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/api/auth/login')
  })
})
