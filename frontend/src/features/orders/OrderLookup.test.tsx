import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { OrderLookup } from './OrderLookup'
import { sampleOrderResponse } from '../../test-fixtures/orders'

describe('order lookup journey', () => {
  const mockFetch = vi.fn<typeof fetch>()

  beforeEach(() => {
    mockFetch.mockReset()
    vi.stubGlobal('fetch', mockFetch)
  })

  afterEach(() => vi.useRealTimers())

  function search(id?: string) {
    if (id !== undefined) fireEvent.change(screen.getByRole('textbox', { name: 'Order ID' }), { target: { value: id } })
    fireEvent.click(screen.getByRole('button', { name: /Look up order|Search again/ }))
  }

  it('waits for submission and shows verified facts, evidence and a fake-model answer', async () => {
    mockFetch.mockResolvedValue(Response.json(sampleOrderResponse()))
    render(<OrderLookup />)
    expect(mockFetch).not.toHaveBeenCalled()
    expect(screen.getByRole('textbox', { name: 'Order ID' })).toHaveValue('syn-order-000035')
    search()
    expect(await screen.findByRole('heading', { name: 'Fake-model answer' })).toBeInTheDocument()
    expect(screen.getByText('MYR 1303.07')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Order evidence' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Based on the order evidence/ })).toHaveAttribute('href', '#order-evidence')
    expect(screen.getByText('Source and request details').closest('details')).not.toHaveAttribute('open')
  })

  it.each(['syn-order-999999', 'syn-order-000001', 'syn-order-000002'])('clears old results and gives the same unavailable state for %s', async (id) => {
    mockFetch.mockResolvedValueOnce(Response.json(sampleOrderResponse()))
    let rejectLookup: ((response: Response) => void) | undefined
    mockFetch.mockImplementationOnce(() => new Promise((resolve) => { rejectLookup = resolve }))
    render(<OrderLookup />)
    search()
    await screen.findByRole('heading', { name: 'Fake-model answer' })
    search(id)
    expect(screen.queryByText('MYR 1303.07')).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Order evidence' })).not.toBeInTheDocument()
    await act(async () => { rejectLookup?.(Response.json({ message: 'do not expose reason' }, { status: 404 })) })
    expect(await screen.findByRole('alert')).toHaveTextContent('Order unavailable')
    expect(screen.queryByText('do not expose reason')).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Fake-model answer' })).not.toBeInTheDocument()
  })

  it('rejects invalid input without making a request and can recover', async () => {
    mockFetch.mockResolvedValue(Response.json(sampleOrderResponse()))
    render(<OrderLookup />)
    search('')
    expect(screen.getByRole('textbox', { name: 'Order ID' })).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByRole('alert')).toHaveTextContent('Check the order ID')
    expect(mockFetch).not.toHaveBeenCalled()
    search('  syn-order-000035  ')
    expect(await screen.findByRole('heading', { name: 'Fake-model answer' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('does not display facts from a malformed successful response', async () => {
    const response = sampleOrderResponse()
    response.evidence[0].facts.amount = '0.00'
    mockFetch.mockResolvedValue(Response.json(response))
    render(<OrderLookup />)
    search()
    expect(await screen.findByRole('alert')).toHaveTextContent('Response could not be verified')
    expect(screen.queryByText('MYR 1303.07')).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Order evidence' })).not.toBeInTheDocument()
  })

  it('aborts the old request and ignores a late successful response after a newer failure', async () => {
    let oldResolve: ((response: Response) => void) | undefined
    let oldSignal: AbortSignal | null | undefined
    mockFetch.mockImplementationOnce((_url, options) => {
      oldSignal = options?.signal
      return new Promise((resolve) => { oldResolve = resolve })
    })
    mockFetch.mockResolvedValueOnce(Response.json({}, { status: 404 }))
    render(<OrderLookup />)
    search()
    search('syn-order-999999')
    expect(oldSignal?.aborted).toBe(true)
    expect(await screen.findByRole('alert')).toHaveTextContent('Order unavailable')
    await act(async () => { oldResolve?.(Response.json(sampleOrderResponse())) })
    expect(screen.getByRole('alert')).toHaveTextContent('Order unavailable')
    expect(screen.queryByRole('heading', { name: 'Fake-model answer' })).not.toBeInTheDocument()
  })

  it('times out after five seconds and permits retry without exposing a late result', async () => {
    vi.useFakeTimers()
    let resolveLate: ((response: Response) => void) | undefined
    let signal: AbortSignal | null | undefined
    mockFetch.mockImplementationOnce((_url, options) => {
      signal = options?.signal
      return new Promise((resolve) => { resolveLate = resolve })
    })
    mockFetch.mockResolvedValueOnce(Response.json(sampleOrderResponse()))
    render(<OrderLookup />)
    search()
    await act(() => vi.advanceTimersByTimeAsync(5000))
    expect(signal?.aborted).toBe(true)
    expect(screen.getByRole('alert')).toHaveTextContent('Lookup could not finish')
    await act(async () => { resolveLate?.(Response.json(sampleOrderResponse())) })
    expect(screen.queryByRole('heading', { name: 'Fake-model answer' })).not.toBeInTheDocument()
    search()
    await act(() => vi.advanceTimersByTimeAsync(0))
    expect(screen.getByRole('heading', { name: 'Fake-model answer' })).toBeInTheDocument()
  })

  it('aborts an active lookup on unmount', async () => {
    let signal: AbortSignal | null | undefined
    mockFetch.mockImplementation((_url, options) => {
      signal = options?.signal
      return new Promise(() => {})
    })
    const page = render(<OrderLookup />)
    search()
    await waitFor(() => expect(mockFetch).toHaveBeenCalledOnce())
    page.unmount()
    expect(signal?.aborted).toBe(true)
  })

  it('shows safe network failure and permits retry', async () => {
    mockFetch.mockRejectedValueOnce(new Error('sensitive network details'))
    mockFetch.mockResolvedValueOnce(Response.json(sampleOrderResponse()))
    render(<OrderLookup />)
    search()
    expect(await screen.findByRole('alert')).toHaveTextContent('Lookup could not finish')
    expect(screen.queryByText('sensitive network details')).not.toBeInTheDocument()
    search()
    expect(await screen.findByRole('heading', { name: 'Fake-model answer' })).toBeInTheDocument()
  })

  it('renders answer content as text, never as markup', async () => {
    const response = sampleOrderResponse()
    response.answer.text = '<img src=x onerror=alert(1)> Synthetic fake-model answer.'
    mockFetch.mockResolvedValue(Response.json(response))
    render(<OrderLookup />)
    search()
    expect(await screen.findByText(response.answer.text)).toBeInTheDocument()
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
  })
})
