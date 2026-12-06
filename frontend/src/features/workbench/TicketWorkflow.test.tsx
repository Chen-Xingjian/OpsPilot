import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Workbench } from './Workbench'
import { sessionIdentity } from './test-fixtures'
import { defaultSummary, orderId, runId, sampleOutcome, sampleProposal } from './ticket-test-fixtures'

describe('explicit simulated ticket workflow', () => {
  const mockFetch = vi.fn<typeof fetch>()
  let identity = sessionIdentity
  let sessionStatus = 200
  let outcome = sampleOutcome()
  let draft: (url: string) => Promise<Response>
  let confirm: () => Promise<Response>
  beforeEach(() => {
    identity = sessionIdentity; sessionStatus = 200; outcome = sampleOutcome()
    draft = (url) => Promise.resolve(Response.json(sampleProposal(new URL(url, 'https://local.test').searchParams.get('summary') ?? '')))
    confirm = () => { outcome = sampleOutcome('committed'); return Promise.resolve(Response.json(sampleOutcome('queued', 'draft-test-001'), { status: 202 })) }
    mockFetch.mockReset()
    mockFetch.mockImplementation((input) => {
      const url = String(input)
      if (url === '/api/auth/status') return Promise.resolve(Response.json({ mode: 'local_rehearsal' }))
      if (url === '/api/me') return Promise.resolve(Response.json(identity, { status: sessionStatus }))
      if (url.startsWith('/api/agent/runs?')) return Promise.resolve(Response.json({ run_id: runId, status: 'queued' }, { status: 202 }))
      if (url.includes('/draft?')) return draft(url)
      if (url.includes('/confirm?')) return confirm()
      if (url.endsWith('/action')) return Promise.resolve(Response.json(outcome))
      if (url.endsWith('/cancel')) return Promise.resolve(Response.json({ run_id: runId, status: outcome.status === 'committed' ? 'completed' : 'cancelled' }, { status: 202 }))
      throw new Error('Unexpected test request')
    })
    vi.stubGlobal('fetch', mockFetch)
  })
  afterEach(() => vi.useRealTimers())
  const calls = (part: string) => mockFetch.mock.calls.filter(([url]) => String(url).includes(part))
  async function start(expectedTitle = 'Prepare the simulated ticket draft') {
    render(<Workbench />)
    await screen.findByText('Your session is active')
    fireEvent.change(screen.getByLabelText('Order ID'), { target: { value: orderId } })
    fireEvent.change(screen.getByLabelText('Policy question'), { target: { value: 'Why is my delivery delayed?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Prepare simulated follow-up' }))
    await screen.findByRole('heading', { name: expectedTitle })
  }
  async function preview() {
    fireEvent.click(screen.getByRole('button', { name: 'Preview exact ticket' }))
    await screen.findByRole('heading', { name: 'Review the exact simulated ticket' })
  }
  function approve() { fireEvent.click(screen.getByRole('button', { name: 'Confirm simulated ticket' })) }
  it('requires a separate exact preview and explicit confirmation before showing the committed database identifier', async () => {
    await start()
    expect(calls('/confirm?')).toHaveLength(0)
    expect(calls('/draft?')).toHaveLength(0)
    await preview()
    expect(screen.getByText(defaultSummary)).toBeInTheDocument()
    expect(screen.getByText('SIMULATION — no customer action')).toBeInTheDocument()
    expect(screen.getByText('policy:syn-policy-a-01:2:P01')).toBeInTheDocument()
    expect(screen.getByText('synthetic-delay-v1')).toBeInTheDocument()
    expect(calls('/confirm?')).toHaveLength(0)
    expect(document.body).not.toHaveTextContent('t'.repeat(43))
    expect(localStorage.length).toBe(0); expect(sessionStorage.length).toBe(0)
    approve()
    expect(await screen.findByRole('heading', { name: 'Simulated ticket committed' })).toHaveFocus()
    expect(screen.getByText('ticket-test-001')).toBeInTheDocument()
    expect(calls('/confirm?')).toHaveLength(1)
    expect(screen.queryByRole('button', { name: 'Confirm simulated ticket' })).not.toBeInTheDocument()
  })
  it('invalidates the preview when the exact summary changes and requires a new preview', async () => {
    await start(); await preview()
    fireEvent.change(screen.getByLabelText('Ticket summary'), { target: { value: 'Please review this updated delay request.' } })
    expect(screen.queryByRole('button', { name: 'Confirm simulated ticket' })).not.toBeInTheDocument()
    expect(screen.queryByText(defaultSummary)).not.toBeInTheDocument()
    expect(calls('/confirm?')).toHaveLength(0)
    await preview()
    expect(screen.getByText('Please review this updated delay request.')).toBeInTheDocument()
    expect(calls('/draft?')).toHaveLength(2)
  })
  it('uses the same confirmation key after a lost response', async () => {
    let attempts = 0
    confirm = async () => { attempts += 1; if (attempts === 1) throw new Error('Connection lost after commit'); return Response.json(sampleOutcome('committed')) }
    await start(); await preview(); approve()
    await screen.findByRole('alert')
    expect(screen.queryByText('ticket-test-001')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry same confirmation' }))
    await screen.findByRole('heading', { name: 'Simulated ticket committed' })
    const attemptsMade = calls('/confirm?')
    expect(attemptsMade).toHaveLength(2)
    expect(attemptsMade[0]?.[0]).toBe(attemptsMade[1]?.[0])
    expect(attemptsMade[0]?.[1]?.headers).toEqual(attemptsMade[1]?.[1]?.headers)
  })
  it('recovers the committed result after response loss without resubmitting confirmation', async () => {
    confirm = async () => { outcome = sampleOutcome('committed'); throw new Error('Connection lost') }
    await start(); await preview(); approve(); await screen.findByRole('alert')
    fireEvent.click(screen.getByRole('button', { name: 'Check saved outcome' }))
    await screen.findByRole('heading', { name: 'Simulated ticket committed' })
    expect(calls('/confirm?')).toHaveLength(1)
    expect(screen.getByText('ticket-test-001')).toBeInTheDocument()
  })
  it('reads a saved committed outcome after remount without any confirmation credential', async () => {
    outcome = sampleOutcome('committed')
    render(<Workbench />); await screen.findByText('Your session is active')
    fireEvent.change(screen.getByLabelText('Saved run ID'), { target: { value: runId } })
    fireEvent.click(screen.getByRole('button', { name: 'Check saved outcome' }))
    await screen.findByRole('heading', { name: 'Simulated ticket committed' })
    expect(calls('/confirm?')).toHaveLength(0); expect(calls('/draft?')).toHaveLength(0); expect(calls('/api/agent/runs?')).toHaveLength(0)
  })
  it('requires the original request fields before previewing a recovered proposal', async () => {
    render(<Workbench />); await screen.findByText('Your session is active')
    fireEvent.change(screen.getByLabelText('Saved run ID'), { target: { value: runId } })
    fireEvent.click(screen.getByRole('button', { name: 'Check saved outcome' }))
    await screen.findByRole('heading', { name: 'Prepare the simulated ticket draft' })
    expect(screen.getByText(/first fill in its original Order ID and Policy question/)).toBeInTheDocument()
    expect(screen.queryByLabelText('Ticket summary')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Preview exact ticket' })).not.toBeInTheDocument()
    expect(calls('/draft?')).toHaveLength(0)
    expect(calls('/confirm?')).toHaveLength(0)
  })
  it('does not show a malformed success or server trace as a committed ticket', async () => {
    confirm = async () => Response.json({ ...sampleOutcome('committed'), ticket_id: null, message: 'private trace' })
    await start(); await preview(); approve()
    expect(await screen.findByRole('alert')).toHaveTextContent('response could not be verified')
    expect(screen.queryByRole('heading', { name: 'Simulated ticket committed' })).not.toBeInTheDocument()
    expect(document.body).not.toHaveTextContent('private trace')
  })
  it('does not accept a mismatched preview as user-approved content', async () => {
    draft = async () => Response.json({ ...sampleProposal(), payload: { ...sampleProposal().payload, summary: 'Changed by server' } })
    await start(); fireEvent.click(screen.getByRole('button', { name: 'Preview exact ticket' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('response could not be verified')
    expect(screen.queryByRole('button', { name: 'Confirm simulated ticket' })).not.toBeInTheDocument()
    expect(document.body).not.toHaveTextContent('Changed by server')
  })
  it('blocks duplicate clicks while confirmation is unresolved', async () => {
    let resolve: ((response: Response) => void) | undefined
    confirm = () => new Promise((done) => { resolve = done })
    await start(); await preview(); approve()
    await vi.waitFor(() => expect(calls('/confirm?')).toHaveLength(1))
    fireEvent.click(screen.getByRole('button', { name: 'Retry same confirmation' }))
    expect(calls('/confirm?')).toHaveLength(1)
    await act(async () => { resolve?.(Response.json(sampleOutcome('committed'))) })
    await screen.findByRole('heading', { name: 'Simulated ticket committed' })
  })
  it('clears the confirmation and prevents submission after an account changes', async () => {
    await start(); await preview(); identity = { ...sessionIdentity, user_id: 'other-user' }; approve()
    await screen.findByRole('heading', { name: 'Session unavailable' })
    expect(calls('/confirm?')).toHaveLength(0)
    expect(screen.queryByText(defaultSummary)).not.toBeInTheDocument()
    expect(screen.queryByText(runId)).not.toBeInTheDocument()
  })
  it('discards even a committed response if the session expires during the operation', async () => {
    confirm = async () => { sessionStatus = 401; return Response.json(sampleOutcome('committed')) }
    await start(); await preview(); approve()
    await screen.findByRole('heading', { name: 'Sign in to continue' })
    expect(screen.queryByText('ticket-test-001')).not.toBeInTheDocument()
    expect(screen.queryByText(defaultSummary)).not.toBeInTheDocument()
  })
  it.each(['order', 'focus'])('clears preview details when %s changes', async (change) => {
    await start(); await preview()
    if (change === 'order') fireEvent.change(screen.getByLabelText('Order ID'), { target: { value: 'other-order' } })
    else fireEvent(window, new Event('focus'))
    expect(screen.queryByRole('button', { name: 'Confirm simulated ticket' })).not.toBeInTheDocument()
    expect(screen.queryByText(defaultSummary)).not.toBeInTheDocument()
    expect(calls('/confirm?')).toHaveLength(0)
  })
  it('disables first confirmation when the preview expires', async () => {
    await start(); await preview(); vi.useFakeTimers()
    vi.setSystemTime(Date.now() + 301000)
    approve()
    expect(screen.getByRole('button', { name: 'Confirm simulated ticket' })).toBeDisabled()
    expect(calls('/confirm?')).toHaveLength(0)
    expect(screen.getByRole('alert')).toHaveTextContent('confirmation expired')
  })
  it('keeps a queued confirmation distinct from ticket creation and bounds polling', async () => {
    confirm = async () => { outcome = sampleOutcome('queued', 'draft-test-001'); return Response.json(outcome, { status: 202 }) }
    await start(); await preview(); vi.useFakeTimers(); approve()
    await act(async () => { await vi.advanceTimersByTimeAsync(15000) })
    expect(screen.getByRole('heading', { name: 'Confirmed request is processing' })).toBeInTheDocument()
    expect(screen.getByText(/Confirmation is saved; ticket creation is not yet confirmed/)).toBeInTheDocument()
    expect(calls('/action')).toHaveLength(16)
    expect(screen.queryByText('ticket-test-001')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Check saved outcome' })).toBeEnabled()
  })
  it('shows a committed outcome when cancellation loses the race to a commit', async () => {
    await start(); outcome = sampleOutcome('committed')
    fireEvent.click(screen.getByRole('button', { name: 'Cancel this run' }))
    await screen.findByRole('heading', { name: 'Simulated ticket committed' })
    expect(screen.queryByRole('heading', { name: 'Run cancelled' })).not.toBeInTheDocument()
  })
  it('stops waiting without issuing cancellation and suppresses a late response', async () => {
    let resolve: ((response: Response) => void) | undefined
    confirm = () => new Promise((done) => { resolve = done })
    await start(); await preview(); approve()
    await vi.waitFor(() => expect(calls('/confirm?')).toHaveLength(1))
    fireEvent.click(screen.getByRole('button', { name: 'Stop waiting' }))
    expect(calls('/cancel')).toHaveLength(0)
    await act(async () => { resolve?.(Response.json(sampleOutcome('committed'))) })
    expect(screen.queryByText('ticket-test-001')).not.toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Server processing may continue')
  })
  it('renders a literal summary without turning markup into HTML or links', async () => {
    await start()
    const value = '<img src=x onerror=alert(1)> [link](javascript:alert(1))'
    fireEvent.change(screen.getByLabelText('Ticket summary'), { target: { value } })
    await preview()
    expect(screen.getByText(value)).toBeInTheDocument()
    expect(document.querySelector('.ticket-preview img, .ticket-preview script, .ticket-preview a')).toBeNull()
  })
  it('clears an expired grant and allows a fresh preview after a server rejection', async () => {
    confirm = async () => Response.json({ message: 'private trace' }, { status: 410 })
    await start(); await preview(); approve()
    await screen.findByRole('alert')
    expect(screen.queryByRole('button', { name: 'Retry same confirmation' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Preview exact ticket' })).toBeEnabled()
    expect(document.body).not.toHaveTextContent('private trace')
  })
  it('explains the per-run preview limit with a concrete recovery step', async () => {
    draft = async () => Response.json({ code: 'DRAFT_LIMIT', message: 'private server detail', request_id: 'request-001' }, { status: 429 })
    await start(); fireEvent.click(screen.getByRole('button', { name: 'Preview exact ticket' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('eight-preview limit')
    expect(screen.getByRole('alert')).toHaveTextContent('Keep its run ID')
    expect(document.body).not.toHaveTextContent('private server detail')
  })
  it('clears the old committed ticket before checking a different run', async () => {
    await start(); await preview(); approve(); await screen.findByRole('heading', { name: 'Simulated ticket committed' })
    mockFetch.mockImplementation((input) => {
      if (input === '/api/auth/status') return Promise.resolve(Response.json({ mode: 'local_rehearsal' }))
      if (input === '/api/me') return Promise.resolve(Response.json(identity))
      return Promise.resolve(Response.json({}, { status: 404 }))
    })
    fireEvent.change(screen.getByLabelText('Saved run ID'), { target: { value: 'other-run' } })
    fireEvent.click(screen.getByRole('button', { name: 'Check saved outcome' }))
    expect(screen.queryByText('ticket-test-001')).not.toBeInTheDocument()
    await screen.findByRole('alert')
    expect(screen.queryByRole('heading', { name: 'Simulated ticket committed' })).not.toBeInTheDocument()
  })
  it('does not keep checking once a workflow returns a terminal state', async () => {
    outcome = sampleOutcome('failed')
    await start('Run stopped without a committed ticket result')
    expect(screen.getByRole('heading', { name: 'Run stopped without a committed ticket result' })).toBeInTheDocument()
    expect(calls('/action')).toHaveLength(1)
    expect(screen.queryByRole('button', { name: 'Preview exact ticket' })).not.toBeInTheDocument()
  })
})
