import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { App } from './App'

const healthy = { status: 'ok', service: 'opspilot-api', version: '0.1.0', scope: 'skeleton' }

describe('workspace connection status', () => {
  const mockFetch = vi.fn<typeof fetch>()

  beforeEach(() => {
    mockFetch.mockReset()
    vi.stubGlobal('fetch', mockFetch)
  })

  afterEach(() => vi.useRealTimers())

  it('shows a reachable service only after a valid response', async () => {
    mockFetch.mockResolvedValue(Response.json(healthy))
    render(<App />)
    expect(screen.getByRole('heading', { name: 'Checking the connection' })).toBeInTheDocument()
    expect(await screen.findByRole('heading', { name: 'Your API is reachable' })).toBeInTheDocument()
    expect(screen.getByText('0.1.0')).toBeInTheDocument()
    expect(screen.getByText('Not implemented')).toBeInTheDocument()
  })

  it('shows failure and can recover after the user retries', async () => {
    mockFetch.mockRejectedValueOnce(new TypeError('Network unavailable'))
    mockFetch.mockResolvedValueOnce(Response.json(healthy))
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'Your API is unavailable' })).toBeInTheDocument()
    expect(screen.queryByText('0.1.0')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }))
    expect(await screen.findByRole('heading', { name: 'Your API is reachable' })).toBeInTheDocument()
    expect(mockFetch).toHaveBeenCalledTimes(2)
  })

  it('does not show success for a malformed API response', async () => {
    mockFetch.mockResolvedValue(Response.json({ status: 'ok' }))
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'Your API is unavailable' })).toBeInTheDocument()
    expect(screen.queryByText('Your API is reachable')).not.toBeInTheDocument()
  })

  it('aborts a stalled request after five seconds and leaves the retry available', async () => {
    vi.useFakeTimers()
    mockFetch.mockImplementation((_url, options) => new Promise((_resolve, reject) => {
      options?.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
    }))
    render(<App />)
    expect(screen.getByRole('button', { name: 'Checking…' })).toBeDisabled()
    await act(() => vi.advanceTimersByTimeAsync(5000))
    expect(screen.getByRole('heading', { name: 'Your API is unavailable' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Check again' })).toBeEnabled()
  })

  it('aborts the request when the page is unmounted', async () => {
    let requestSignal: AbortSignal | null | undefined
    mockFetch.mockImplementation((_url, options) => {
      requestSignal = options?.signal
      return new Promise(() => {})
    })
    const page = render(<App />)
    await waitFor(() => expect(mockFetch).toHaveBeenCalledTimes(1))
    page.unmount()
    expect(requestSignal?.aborted).toBe(true)
  })
})

describe('account route', () => {
  it('loads the account screen at /auth without fetching the demo health endpoint', async () => {
    const mockFetch = vi.fn<typeof fetch>().mockResolvedValue(Response.json({ mode: 'unconfigured' }))
    vi.stubGlobal('fetch', mockFetch)
    window.history.replaceState({}, '', '/auth')
    try {
      render(<App />)
      expect(await screen.findByRole('heading', { name: 'Sign-in is not configured' })).toBeInTheDocument()
      expect(mockFetch).toHaveBeenCalledOnce()
      expect(mockFetch).toHaveBeenCalledWith('/api/auth/status', expect.any(Object))
      expect(screen.queryByRole('heading', { name: 'Answers with a source.' })).not.toBeInTheDocument()
    } finally {
      window.history.replaceState({}, '', '/')
    }
  })
})

describe('authorized workbench route', () => {
  it('checks real session configuration at /workbench without calling the synthetic demo', async () => {
    const mockFetch = vi.fn<typeof fetch>().mockResolvedValue(Response.json({ mode: 'unconfigured' }))
    vi.stubGlobal('fetch', mockFetch)
    window.history.replaceState({}, '', '/workbench')
    try {
      render(<App />)
      expect(await screen.findByRole('heading', { name: 'Sign-in is not configured' })).toBeInTheDocument()
      expect(mockFetch).toHaveBeenCalledExactlyOnceWith('/api/auth/status', expect.any(Object))
      expect(screen.queryByRole('heading', { name: 'Answers with a source.' })).not.toBeInTheDocument()
    } finally { window.history.replaceState({}, '', '/') }
  })
})


describe('authorized analytics route', () => {
  it('checks the actual session at /analytics without fetching the demo health endpoint', async () => {
    const mockFetch = vi.fn<typeof fetch>().mockResolvedValue(Response.json({ mode: 'unconfigured' }))
    vi.stubGlobal('fetch', mockFetch)
    window.history.replaceState({}, '', '/analytics')
    try {
      render(<App />)
      expect(await screen.findByRole('heading', { name: 'Sign-in is not configured' })).toBeInTheDocument()
      expect(screen.getByRole('heading', { name: 'Operational analysis.' })).toBeInTheDocument()
      expect(mockFetch).toHaveBeenCalledExactlyOnceWith('/api/auth/status', expect.any(Object))
      expect(screen.queryByRole('button', { name: 'Compare periods' })).not.toBeInTheDocument()
    } finally { window.history.replaceState({}, '', '/') }
  })
})
