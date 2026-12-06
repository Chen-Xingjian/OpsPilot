import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AnalyticsPage } from './AnalyticsPage'
import { analyticsIdentity, sampleAnalytics, samplePeriod } from './test-fixtures'

describe('authorized operational analytics page', () => {
  const mockFetch = vi.fn<typeof fetch>()
  let mode: string, sessionStatus: number
  let session = { ...analyticsIdentity }
  let analytics: () => Promise<Response>
  beforeEach(() => {
    mode = 'cognito'; sessionStatus = 200; session = { ...analyticsIdentity }
    analytics = () => Promise.resolve(Response.json(sampleAnalytics(session)))
    mockFetch.mockReset()
    mockFetch.mockImplementation((input) => {
      if (input === '/api/auth/status') return Promise.resolve(Response.json({ mode }))
      if (input === '/api/me') return Promise.resolve(Response.json(sessionStatus === 200 ? session : { private: 'secret' }, { status: sessionStatus }))
      if (String(input).startsWith('/api/analytics/service-metrics?')) return analytics()
      return Promise.reject(new Error('Unexpected request'))
    })
    vi.stubGlobal('fetch', mockFetch)
  })
  afterEach(() => vi.useRealTimers())
  async function start() { const page = render(<AnalyticsPage />); await screen.findByText('Your session is active'); return page }
  function submit() { fireEvent.click(screen.getByRole('button', { name: 'Compare periods' })) }
  const calls = () => mockFetch.mock.calls.filter(([url]) => String(url).includes('/analytics/service-metrics?'))
  async function ready() { await start(); submit(); return screen.findByRole('heading', { name: 'Comparison ready' }) }
  it('does not expose a query form when identity is unconfigured', async () => {
    mode = 'unconfigured'; render(<AnalyticsPage />)
    expect(await screen.findByRole('heading', { name: 'Sign-in is not configured' })).toBeInTheDocument()
    expect(screen.queryByLabelText('Region')).not.toBeInTheDocument(); expect(calls()).toHaveLength(0)
  })
  it('requires a server session and gives a concrete account-page entry', async () => {
    sessionStatus = 401; render(<AnalyticsPage />)
    expect(await screen.findByRole('link', { name: 'Open sign-in page' })).toHaveAttribute('href', '/auth')
    expect(screen.queryByLabelText('Region')).not.toBeInTheDocument(); expect(document.body).not.toHaveTextContent('secret')
  })
  it('labels synthetic sessions and exposes no authentication tokens', async () => {
    mode = 'local_rehearsal'; await start()
    expect(screen.getByText(/Synthetic local rehearsal session/)).toBeInTheDocument()
    expect(document.body).not.toHaveTextContent(analyticsIdentity.csrf_token)
  })
  it('presents complete period definitions, accessible counts and absolute percentage-point difference', async () => {
    expect(await ready()).toHaveFocus()
    const baseline = screen.getByRole('region', { name: 'Baseline period' })
    const current = screen.getByRole('region', { name: 'Current period' })
    expect(within(baseline).getByText('Delayed orders (numerator)')).toBeInTheDocument()
    expect(within(baseline).getByText('Eligible orders (denominator)')).toBeInTheDocument()
    expect(within(baseline).getByText('7', { selector: 'dd' })).toBeInTheDocument()
    expect(within(current).getByText('14', { selector: 'dd' })).toBeInTheDocument()
    expect(screen.getByText('25.000000 percentage points')).toBeInTheDocument()
    expect(screen.getByText('This is an absolute rate difference, not a relative percentage change.')).toBeInTheDocument()
    expect(within(baseline).getByText('2026-09-01 inclusive → 2026-09-08 exclusive, UTC')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Baseline period daily metrics' })).toHaveAttribute('tabindex', '0')
    expect(screen.getByRole('table', { name: 'Baseline period: promised UTC day' })).toBeInTheDocument()
    expect(screen.getByText('Only orders owned by your service account')).toBeInTheDocument()
    expect(screen.getByText('Singapore / SGD', { selector: 'dd' })).toBeInTheDocument()
    expect(screen.getByText('1 October 2026, 00:00 UTC')).toBeInTheDocument()
    expect(screen.getByText(/do not establish causes/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /export|create|approve/i })).not.toBeInTheDocument()
    expect(mockFetch.mock.calls.filter(([url]) => url === '/api/me')).toHaveLength(3)
  })
  it.each(['analyst', 'admin'] as const)('shows only aggregate capability for the %s role', async (role) => {
    session = { ...session, role }; await ready()
    expect(screen.getByText('Organization aggregate — no individual order details')).toBeInTheDocument()
    expect(screen.queryByLabelText('Order ID')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /raw|export/i })).not.toBeInTheDocument()
  })
  it('preserves a focused citation and return path with exact source provenance', async () => {
    await ready(); fireEvent.click(screen.getByRole('link', { name: 'Read guidance passage 1' }))
    expect(document.getElementById('analytics-passage-1')).toHaveFocus()
    expect(screen.getByText('Version 1 · P01 · Lines 9–11')).toBeInTheDocument()
    expect(screen.getByText(sampleAnalytics().guidance.evidence[0]!.source_path)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('link', { name: 'Back to permitted guidance' }))
    expect(document.getElementById('guidance-title')).toHaveFocus()
  })
  it('renders source markup and links as inert text', async () => {
    const body = sampleAnalytics(); body.guidance.evidence[0]!.content = '<script>alert(1)</script> <img src=x onerror=alert(1)> [source](javascript:alert(1)) https://attacker.invalid'
    analytics = () => Promise.resolve(Response.json(body)); await ready()
    expect(screen.getByText(body.guidance.evidence[0]!.content)).toBeInTheDocument()
    expect(document.querySelector('.analytics-passage script, .analytics-passage img, a[href^="javascript:"], a[href^="https://attacker"]')).toBeNull()
  })
  it('does not turn empty cohorts into zero-percent rates or fabricate guidance', async () => {
    const body = sampleAnalytics(); body.baseline = samplePeriod('2026-09-01', 0, 0); body.comparison_status = 'no_data'; body.change_percentage_points = null; body.guidance = { status: 'evidence_gap', suggestions: [], evidence: [], message: 'No permitted source is available.' }
    analytics = () => Promise.resolve(Response.json(body)); await ready()
    expect(screen.getByText('Unknown — no eligible orders')).toBeInTheDocument()
    expect(screen.getByText('Difference unavailable')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Investigation evidence is unavailable' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Read guidance passage 1' })).not.toBeInTheDocument()
  })
  it('marks small cohorts and does not infer a trend', async () => {
    const body = sampleAnalytics(); body.baseline = samplePeriod('2026-09-01', 4, 1); body.current = samplePeriod('2026-09-08', 4, 2); body.comparison_status = 'small_cohort'
    analytics = () => Promise.resolve(Response.json(body)); await ready()
    expect(screen.getAllByText('Small cohort: fewer than 20 eligible orders. Treat this rate cautiously.')).toHaveLength(2)
    expect(screen.getByText(/This comparison does not establish an operational trend/)).toBeInTheDocument()
  })
  it.each([[403, 'Analysis is not permitted'], [422, 'Check the comparison periods'], [503, 'Analysis service unavailable']])('handles HTTP %i safely and can retry', async (status, title) => {
    analytics = () => Promise.resolve(Response.json({ message: 'private database trace' }, { status: Number(status) }))
    await start(); submit(); expect(await screen.findByRole('heading', { name: String(title) })).toHaveFocus()
    expect(document.body).not.toHaveTextContent('private database trace')
    analytics = () => Promise.resolve(Response.json(sampleAnalytics())); submit(); expect(await screen.findByRole('heading', { name: 'Comparison ready' })).toHaveFocus()
  })
  it('discards malformed partial results instead of rendering plausible numbers', async () => {
    const body = sampleAnalytics(); body.current.delay_rate = '0.750000'; analytics = () => Promise.resolve(Response.json(body))
    await start(); submit(); expect(await screen.findByRole('heading', { name: 'Comparison could not be verified' })).toHaveFocus()
    expect(screen.queryByText('25.000000 percentage points')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Read guidance passage 1' })).not.toBeInTheDocument()
  })
  it('clears identity and form when the metrics request reports session expiry', async () => {
    analytics = () => Promise.resolve(Response.json({}, { status: 401 })); await start(); submit()
    expect(await screen.findByRole('heading', { name: 'Sign in to continue' })).toBeInTheDocument()
    expect(screen.queryByText(/syn-actor-a-01/)).not.toBeInTheDocument(); expect(screen.queryByLabelText('Region')).not.toBeInTheDocument()
  })
  it.each(['user_id', 'org_id', 'role', 'csrf_token'] as const)('detects a changed %s before issuing the analytical request', async (field) => {
    await start(); session = { ...session, [field]: field === 'role' ? 'analyst' : 'b'.repeat(64) }; submit()
    expect(await screen.findByRole('heading', { name: 'Session unavailable' })).toBeInTheDocument(); expect(calls()).toHaveLength(0)
  })
  it('rejects a body bound to another identity', async () => {
    const body = sampleAnalytics(); body.identity.org_id = 'other-org'; analytics = () => Promise.resolve(Response.json(body))
    await start(); submit(); expect(await screen.findByRole('heading', { name: 'Session unavailable' })).toBeInTheDocument()
    expect(screen.queryByText('25.000000 percentage points')).not.toBeInTheDocument()
  })
  it('checks identity again after calculation and discards old-account results', async () => {
    analytics = async () => { session = { ...session, user_id: 'syn-actor-a-02' }; return Response.json(sampleAnalytics()) }
    await start(); submit(); expect(await screen.findByRole('heading', { name: 'Session unavailable' })).toBeInTheDocument()
    expect(screen.queryByText('25.000000 percentage points')).not.toBeInTheDocument()
  })
  it('does not present results if the post-calculation session has expired', async () => {
    analytics = async () => { sessionStatus = 401; return Response.json(sampleAnalytics()) }
    await start(); submit(); expect(await screen.findByRole('heading', { name: 'Sign in to continue' })).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })
  it.each(['Region', 'Baseline start', 'Baseline end (exclusive)', 'Current start', 'Current end (exclusive)'])('clears all previous evidence immediately when %s changes', async (label) => {
    await ready(); fireEvent.change(screen.getByLabelText(label), { target: { value: label === 'Region' ? 'MY' : '2026-09-03' } })
    expect(screen.queryByText('25.000000 percentage points')).not.toBeInTheDocument(); expect(screen.queryByRole('link', { name: 'Read guidance passage 1' })).not.toBeInTheDocument()
  })
  it('rejects overlapping or uneven periods without a metrics call', async () => {
    await start(); fireEvent.change(screen.getByLabelText('Current start'), { target: { value: '2026-09-07' } }); submit()
    expect(await screen.findByRole('heading', { name: 'Check the comparison periods' })).toHaveFocus(); expect(calls()).toHaveLength(0)
  })
  it('suppresses duplicate submissions and ignores a late result after cancel', async () => {
    let resolveLate: ((response: Response) => void) | undefined
    analytics = () => new Promise((resolve) => { resolveLate = resolve })
    await start(); submit(); await vi.waitFor(() => expect(calls()).toHaveLength(1))
    fireEvent.submit(screen.getByLabelText('Region').closest('form')!); expect(calls()).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Comparing periods…' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel comparison' })); expect(screen.getByRole('heading', { name: 'Comparison cancelled' })).toHaveFocus()
    expect(calls()[0]![1]!.signal?.aborted).toBe(true)
    await act(async () => { resolveLate?.(Response.json(sampleAnalytics())) })
    expect(screen.queryByText('25.000000 percentage points')).not.toBeInTheDocument()
  })
  it('cancels an in-flight comparison on input edit and refuses its later response', async () => {
    let resolveLate: ((response: Response) => void) | undefined
    analytics = () => new Promise((resolve) => { resolveLate = resolve })
    await start(); submit(); await vi.waitFor(() => expect(calls()).toHaveLength(1))
    fireEvent.change(screen.getByLabelText('Region'), { target: { value: 'MY' } }); expect(calls()[0]![1]!.signal?.aborted).toBe(true)
    await act(async () => { resolveLate?.(Response.json(sampleAnalytics())) }); expect(screen.queryByRole('heading', { name: 'Comparison ready' })).not.toBeInTheDocument()
  })
  it('clears data synchronously on window focus before checking the current identity', async () => {
    await ready(); sessionStatus = 401; fireEvent.focus(window)
    expect(screen.queryByRole('table')).not.toBeInTheDocument(); expect(screen.queryByText(/syn-actor-a-01/)).not.toBeInTheDocument()
    expect(await screen.findByRole('heading', { name: 'Sign in to continue' })).toBeInTheDocument()
  })
  it('clears results while hidden and restores only session state when visible', async () => {
    await ready(); const visibility = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
    fireEvent(document, new Event('visibilitychange')); expect(screen.queryByRole('table')).not.toBeInTheDocument()
    visibility.mockReturnValue(false); fireEvent(document, new Event('visibilitychange')); await screen.findByText('Your session is active')
    expect(screen.queryByRole('table')).not.toBeInTheDocument(); visibility.mockRestore()
  })
  it('clears results on manual session recheck without automatic re-query', async () => {
    await ready(); fireEvent.click(screen.getByRole('button', { name: 'Check session' }))
    expect(screen.queryByRole('table')).not.toBeInTheDocument(); await screen.findByText('Your session is active'); expect(calls()).toHaveLength(1)
  })
  it('times out at 30 seconds even when the transport ignores cancellation', async () => {
    await start(); vi.useFakeTimers(); analytics = () => new Promise(() => {})
    submit(); await act(() => vi.advanceTimersByTimeAsync(0)); expect(calls()).toHaveLength(1)
    await act(() => vi.advanceTimersByTimeAsync(30000)); expect(screen.getByRole('heading', { name: 'Comparison timed out' })).toHaveFocus()
    expect(calls()[0]![1]!.signal?.aborted).toBe(true); expect(screen.getByRole('button', { name: 'Compare periods' })).toBeEnabled()
  })
  it('aborts pending analytics on unmount', async () => {
    analytics = () => new Promise(() => {}); const page = await start(); submit(); await vi.waitFor(() => expect(calls()).toHaveLength(1)); page.unmount(); expect(calls()[0]![1]!.signal?.aborted).toBe(true)
  })
  it('stores neither session identity nor result in browser storage', async () => {
    const write = vi.spyOn(Storage.prototype, 'setItem'); await ready(); expect(write).not.toHaveBeenCalled(); expect(localStorage.length).toBe(0); expect(sessionStorage.length).toBe(0); write.mockRestore()
  })
})
