import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Workbench } from './Workbench'
import { sampleEvidence, sessionIdentity } from './test-fixtures'
import { sampleAnswer } from './answer-test-fixtures'

describe('authorized workbench', () => {
  const mockFetch = vi.fn<typeof fetch>()
  let mode: string
  let sessionStatus: number
  let session = sessionIdentity
  let evidence: () => Promise<Response>
  let answer: () => Promise<Response>
  beforeEach(() => {
    mode = 'cognito'; sessionStatus = 200; session = sessionIdentity
    evidence = () => Promise.resolve(Response.json(sampleEvidence()))
    answer = () => Promise.resolve(Response.json(sampleAnswer()))
    mockFetch.mockReset()
    mockFetch.mockImplementation((input) => {
      if (input === '/api/auth/status') return Promise.resolve(Response.json({ mode }))
      if (input === '/api/me') return Promise.resolve(Response.json(sessionStatus === 200 ? session : { private: 'secret' }, { status: sessionStatus }))
      return String(input).includes('/answer?') ? answer() : evidence()
    })
    vi.stubGlobal('fetch', mockFetch)
  })
  afterEach(() => vi.useRealTimers())
  async function start() {
    render(<Workbench />)
    await screen.findByText('Your session is active')
    fireEvent.change(screen.getByLabelText('Order ID'), { target: { value: 'syn-order-000035' } })
    fireEvent.change(screen.getByLabelText('Policy question'), { target: { value: 'delivery delay' } })
  }
  function submit() { fireEvent.click(screen.getByRole('button', { name: 'Find evidence' })) }
  const evidenceCalls = () => mockFetch.mock.calls.filter(([url]) => String(url).includes('/evidence?'))

  it('never shows an account fallback when sign-in is unconfigured', async () => {
    mode = 'unconfigured'; render(<Workbench />)
    expect(await screen.findByRole('heading', { name: 'Sign-in is not configured' })).toBeInTheDocument()
    expect(screen.queryByLabelText('Order ID')).not.toBeInTheDocument()
    expect(evidenceCalls()).toHaveLength(0)
  })
  it('requires sign-in on a missing server session', async () => {
    sessionStatus = 401; render(<Workbench />)
    expect(await screen.findByRole('link', { name: 'Open sign-in page' })).toHaveAttribute('href', '/auth')
    expect(screen.queryByText('secret')).not.toBeInTheDocument()
  })
  it('labels local sessions without claiming real identity-provider proof', async () => {
    mode = 'local_rehearsal'; await start()
    expect(screen.getByText(/Synthetic local rehearsal session/)).toBeInTheDocument()
  })
  it('shows matching order facts, exact citation versions and focusable source passages', async () => {
    await start(); submit()
    const heading = await screen.findByRole('heading', { name: 'Order evidence ready' })
    await waitFor(() => expect(heading).toHaveFocus())
    expect(screen.getByText('SGD 123.45')).toBeInTheDocument()
    expect(screen.getByText('Version 2 · P01 · Lines 9–11')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('link', { name: 'Read passage 1' }))
    expect(document.getElementById('policy-passage-1')).toHaveFocus()
    expect(document.querySelector('.policy-passage blockquote')?.textContent).toBe(sampleEvidence().passages[0]!.content)
    expect(screen.getByText(/Find evidence returns policy passages/)).toBeInTheDocument()
    expect(document.body).not.toHaveTextContent(sessionIdentity.csrf_token)
    fireEvent.click(screen.getByRole('link', { name: 'Back to policy citations' }))
    expect(document.getElementById('sources-title')).toHaveFocus()
  })
  it('renders malicious HTML, Markdown and links only as literal source text', async () => {
    const body = sampleEvidence()
    body.passages[0]!.content = '<img src=x onerror=alert(1)> <script>alert(1)</script> [click](javascript:alert(1)) https://attacker.invalid'
    evidence = () => Promise.resolve(Response.json(body))
    await start(); submit(); await screen.findByRole('heading', { name: 'Order evidence ready' })
    expect(screen.getByText(body.passages[0]!.content)).toBeInTheDocument()
    expect(document.querySelector('.policy-passage img, .policy-passage script, a[href^="javascript:"], a[href^="https://attacker"]')).toBeNull()
  })
  it('keeps an empty policy result distinct from an unavailable order', async () => {
    evidence = () => Promise.resolve(Response.json({ ...sampleEvidence(), passages: [] }))
    await start(); submit()
    expect(await screen.findByRole('heading', { name: 'No policy passages found' })).toBeInTheDocument()
    expect(screen.getByText('SGD 123.45')).toBeInTheDocument()
  })
  it.each([[403, 'Access not permitted'], [404, 'Order unavailable'], [503, 'Evidence service unavailable']])('shows safe HTTP %i failure and permits retry', async (status, title) => {
    evidence = () => Promise.resolve(Response.json({ message: 'private database trace' }, { status: Number(status) }))
    await start(); submit()
    const heading = await screen.findByRole('heading', { name: String(title) })
    await waitFor(() => expect(heading).toHaveFocus())
    expect(document.body).not.toHaveTextContent('private database trace')
    expect(screen.queryByText('SGD 123.45')).not.toBeInTheDocument()
    evidence = () => Promise.resolve(Response.json(sampleEvidence()))
    submit(); expect(await screen.findByRole('heading', { name: 'Order evidence ready' })).toBeInTheDocument()
  })
  it('clears the identity and result on an expired evidence request', async () => {
    evidence = () => Promise.resolve(Response.json({}, { status: 401 }))
    await start(); submit()
    expect(await screen.findByRole('heading', { name: 'Sign in to continue' })).toBeInTheDocument()
    expect(screen.queryByText(/syn-actor-a-01/)).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Order ID')).not.toBeInTheDocument()
  })
  it('detects an account switch before requesting evidence', async () => {
    await start(); session = { ...sessionIdentity, user_id: 'another-user' }; submit()
    expect(await screen.findByRole('heading', { name: 'Session unavailable' })).toBeInTheDocument()
    expect(evidenceCalls()).toHaveLength(0)
  })
  it('does not show evidence bound to another atomic-response identity', async () => {
    evidence = () => Promise.resolve(Response.json({ ...sampleEvidence(), identity: { ...sampleEvidence().identity, org_id: 'other-org' } }))
    await start(); submit()
    expect(await screen.findByRole('heading', { name: 'Session unavailable' })).toBeInTheDocument()
    expect(screen.queryByText('SGD 123.45')).not.toBeInTheDocument()
  })
  it('clears displayed evidence immediately when either input changes', async () => {
    await start(); submit(); await screen.findByRole('heading', { name: 'Order evidence ready' })
    fireEvent.change(screen.getByLabelText('Policy question'), { target: { value: 'new question' } })
    expect(screen.queryByText('SGD 123.45')).not.toBeInTheDocument()
    submit(); await screen.findByRole('heading', { name: 'Order evidence ready' })
    fireEvent.change(screen.getByLabelText('Order ID'), { target: { value: 'other-order' } })
    expect(screen.queryByRole('link', { name: 'Read passage 1' })).not.toBeInTheDocument()
  })
  it('rejects blank input without requesting evidence', async () => {
    await start(); fireEvent.change(screen.getByLabelText('Policy question'), { target: { value: ' ' } }); submit()
    expect(await screen.findByRole('heading', { name: 'Check the request' })).toBeInTheDocument()
    expect(evidenceCalls()).toHaveLength(0)
  })
  it('suppresses duplicate submissions and cancels without accepting a late result', async () => {
    let resolveLate: ((value: Response) => void) | undefined
    evidence = () => new Promise((resolve) => { resolveLate = resolve })
    await start(); submit()
    await vi.waitFor(() => expect(evidenceCalls()).toHaveLength(1))
    fireEvent.submit(screen.getByLabelText('Order ID').closest('form')!)
    expect(evidenceCalls()).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Finding evidence…' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel request' }))
    expect(screen.getByRole('heading', { name: 'Request cancelled' })).toHaveFocus()
    await act(async () => { resolveLate?.(Response.json(sampleEvidence())) })
    expect(screen.queryByText('SGD 123.45')).not.toBeInTheDocument()
  })
  it('times out even when transport ignores abort and discards late results', async () => {
    let resolveLate: ((value: Response) => void) | undefined
    evidence = () => new Promise((resolve) => { resolveLate = resolve })
    await start(); vi.useFakeTimers(); submit()
    await act(async () => { await vi.advanceTimersByTimeAsync(30000) })
    expect(screen.getByRole('heading', { name: 'Request timed out' })).toHaveFocus()
    await act(async () => { resolveLate?.(Response.json(sampleEvidence())) })
    expect(screen.queryByText('SGD 123.45')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Find evidence' })).toBeEnabled()
  })
  it('clears stale evidence before rechecking a session on window focus', async () => {
    await start(); submit(); await screen.findByRole('heading', { name: 'Order evidence ready' })
    sessionStatus = 401; fireEvent(window, new Event('focus'))
    expect(screen.queryByText('SGD 123.45')).not.toBeInTheDocument()
    expect(await screen.findByRole('heading', { name: 'Sign in to continue' })).toBeInTheDocument()
  })
  it('aborts pending evidence when the component unmounts', async () => {
    evidence = () => new Promise(() => {})
    const mounted = render(<Workbench />)
    await screen.findByText('Your session is active')
    fireEvent.change(screen.getByLabelText('Order ID'), { target: { value: 'syn-order-000035' } })
    fireEvent.change(screen.getByLabelText('Policy question'), { target: { value: 'delay' } }); submit()
    await vi.waitFor(() => expect(evidenceCalls()).toHaveLength(1))
    const signal = evidenceCalls()[0]?.[1]?.signal
    mounted.unmount(); expect(signal?.aborted).toBe(true)
  })
  const answerCalls = () => mockFetch.mock.calls.filter(([url]) => String(url).includes('/answer?'))
  function explain() { fireEvent.click(screen.getByRole('button', { name: 'Explain delivery status' })) }

  it('uses a freshly verified CSRF token and rechecks the session before showing the explanation', async () => {
    await start()
    expect(screen.getByRole('checkbox', { name: 'Include model-assisted draft' })).not.toBeChecked()
    session = { ...sessionIdentity, csrf_token: 'd'.repeat(64) }
    explain()
    const heading = await screen.findByRole('heading', { name: 'Delivery explanation ready' })
    await waitFor(() => expect(heading).toHaveFocus())
    expect(screen.getByRole('heading', { name: 'Server template' })).toBeInTheDocument()
    expect(answerCalls()).toHaveLength(1)
    expect(answerCalls()[0]?.[1]?.headers).toEqual({ Accept: 'application/json', 'X-CSRF-Token': 'd'.repeat(64) })
    const answerIndex = mockFetch.mock.calls.findIndex(([url]) => String(url).includes('/answer?'))
    expect(mockFetch.mock.calls.slice(answerIndex + 1).map(([url]) => url)).toEqual(['/api/auth/status', '/api/me'])
    expect(evidenceCalls()).toHaveLength(0)
    expect(document.body).not.toHaveTextContent('d'.repeat(64))
  })
  it('keeps an unavailable model explicit while retaining the verified template', async () => {
    const body = sampleAnswer(); body.model_draft.status = 'not_configured'
    answer = () => Promise.resolve(Response.json(body))
    await start(); fireEvent.click(screen.getByRole('checkbox', { name: 'Include model-assisted draft' })); explain()
    expect(await screen.findByRole('heading', { name: 'Model draft is not configured' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Server template' })).toBeInTheDocument()
    expect(answerCalls()[0]?.[0]).toContain('include_draft=true')
  })
  it.each(['expired', 'changed'] as const)('discards an answer when the session is %s during processing', async (change) => {
    answer = async () => {
      if (change === 'expired') sessionStatus = 401
      else session = { ...sessionIdentity, org_id: 'another-org' }
      return Response.json(sampleAnswer())
    }
    await start(); explain()
    expect(await screen.findByRole('heading', { name: change === 'expired' ? 'Sign in to continue' : 'Session unavailable' })).toBeInTheDocument()
    expect(screen.queryByText('SGD 123.45')).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Server template' })).not.toBeInTheDocument()
  })
  it('clears both result types on switching operation, editing inputs and changing the draft option', async () => {
    await start(); submit(); await screen.findByRole('heading', { name: 'Order evidence ready' })
    explain()
    expect(screen.queryByRole('heading', { name: 'Order evidence ready' })).not.toBeInTheDocument()
    await screen.findByRole('heading', { name: 'Delivery explanation ready' })
    fireEvent.change(screen.getByLabelText('Policy question'), { target: { value: 'delivery follow-up' } })
    expect(screen.queryByRole('heading', { name: 'Server template' })).not.toBeInTheDocument()
    explain(); await screen.findByRole('heading', { name: 'Delivery explanation ready' })
    fireEvent.click(screen.getByRole('checkbox', { name: 'Include model-assisted draft' }))
    expect(screen.queryByText('SGD 123.45')).not.toBeInTheDocument()
    submit(); await screen.findByRole('heading', { name: 'Order evidence ready' })
    expect(screen.queryByRole('heading', { name: 'Server template' })).not.toBeInTheDocument()
  })
  it('does not let a cancelled late answer replace a newer evidence result', async () => {
    let resolveLate: ((response: Response) => void) | undefined
    answer = () => new Promise((resolve) => { resolveLate = resolve })
    await start(); explain()
    await vi.waitFor(() => expect(answerCalls()).toHaveLength(1))
    expect(screen.getByRole('button', { name: 'Find evidence' })).toBeDisabled()
    fireEvent.submit(screen.getByLabelText('Order ID').closest('form')!)
    expect(answerCalls()).toHaveLength(1); expect(evidenceCalls()).toHaveLength(0)
    fireEvent.click(screen.getByRole('button', { name: 'Cancel request' }))
    expect(screen.getByText(/does not confirm provider cancellation/)).toBeInTheDocument()
    submit(); await screen.findByRole('heading', { name: 'Order evidence ready' })
    await act(async () => { resolveLate?.(Response.json(sampleAnswer())) })
    expect(screen.getByRole('heading', { name: 'Order evidence ready' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Delivery explanation ready' })).not.toBeInTheDocument()
  })
  it('discards a late answer after timeout without implying provider cancellation', async () => {
    let resolveLate: ((response: Response) => void) | undefined
    answer = () => new Promise((resolve) => { resolveLate = resolve })
    await start(); vi.useFakeTimers(); explain()
    await act(async () => { await vi.advanceTimersByTimeAsync(30000) })
    expect(screen.getByRole('heading', { name: 'Request timed out' })).toHaveFocus()
    await act(async () => { resolveLate?.(Response.json(sampleAnswer())) })
    expect(screen.queryByText('SGD 123.45')).not.toBeInTheDocument()
  })
  it('clears an answer immediately on window focus before rechecking authority', async () => {
    await start(); explain(); await screen.findByRole('heading', { name: 'Delivery explanation ready' })
    sessionStatus = 401; fireEvent(window, new Event('focus'))
    expect(screen.queryByRole('heading', { name: 'Server template' })).not.toBeInTheDocument()
    expect(await screen.findByRole('heading', { name: 'Sign in to continue' })).toBeInTheDocument()
  })
  it.each([[403, 'Access not permitted'], [404, 'Order unavailable'], [503, 'Explanation service unavailable']])('shows safe answer HTTP %i errors without stale facts', async (status, title) => {
    await start(); submit(); await screen.findByRole('heading', { name: 'Order evidence ready' })
    answer = () => Promise.resolve(Response.json({ message: 'private trace' }, { status: Number(status) }))
    explain()
    const failureHeading = await screen.findByRole('heading', { name: String(title) })
    await waitFor(() => expect(failureHeading).toHaveFocus())
    expect(screen.queryByText('SGD 123.45')).not.toBeInTheDocument()
    expect(document.body).not.toHaveTextContent('private trace')
  })
  it('rejects malformed answer data as a whole response without preserving the old result', async () => {
    await start(); submit(); await screen.findByRole('heading', { name: 'Order evidence ready' })
    answer = () => Promise.resolve(Response.json({ ...sampleAnswer(), effects_performed: true }))
    explain()
    expect(await screen.findByRole('heading', { name: 'Response could not be verified' })).toBeInTheDocument()
    expect(screen.queryByText('SGD 123.45')).not.toBeInTheDocument()
  })

})
