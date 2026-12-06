import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AnalyticsError, DEFAULT_REQUEST, fetchAnalytics, ratePercent, validAnalyticsRequest } from './api'
import type { AnalyticsRequest, AnalyticsResponse } from './api'
import { analyticsIdentity, sampleAnalytics, samplePeriod } from './test-fixtures'

describe('authorized analytics wire contract', () => {
  const mockFetch = vi.fn<typeof fetch>()
  const read = () => fetchAnalytics(DEFAULT_REQUEST, analyticsIdentity, new AbortController().signal)
  beforeEach(() => { mockFetch.mockReset(); vi.stubGlobal('fetch', mockFetch) })
  it('sends one bounded same-origin GET without client identity, raw-order fields or a request body', async () => {
    const body = sampleAnalytics(); mockFetch.mockResolvedValue(Response.json(body))
    expect(await read()).toEqual(body)
    expect(mockFetch).toHaveBeenCalledOnce()
    const [url, options] = mockFetch.mock.calls[0]!
    expect(Object.fromEntries(new URL(String(url), 'https://127.0.0.1').searchParams)).toEqual({ metric: 'delayed_order_rate', group_by: 'day', ...DEFAULT_REQUEST })
    expect(options).toMatchObject({ method: 'GET', credentials: 'same-origin', cache: 'no-store', redirect: 'error', headers: { Accept: 'application/json' } })
    expect(options).not.toHaveProperty('body')
  })
  it.each(['analyst', 'admin'] as const)('accepts %s organization aggregates without individual order access', async (role) => {
    const identity = { ...analyticsIdentity, role }; const body = sampleAnalytics(identity)
    mockFetch.mockResolvedValue(Response.json(body))
    expect((await fetchAnalytics(DEFAULT_REQUEST, identity, new AbortController().signal)).scope).toBe('organization_aggregate')
  })
  it('checks the percentage-point difference using exact fractions rather than rounded displayed rates', async () => {
    const body = sampleAnalytics(); body.baseline = samplePeriod('2026-09-01', 3, 1); body.current = samplePeriod('2026-09-08', 3, 2); body.change_percentage_points = '33.333333'; body.comparison_status = 'small_cohort'
    mockFetch.mockResolvedValue(Response.json(body)); expect((await read()).change_percentage_points).toBe('33.333333')
    body.change_percentage_points = '33.333400'; mockFetch.mockResolvedValue(Response.json(body)); await expect(read()).rejects.toMatchObject({ kind: 'malformed' })
  })
  it('keeps zero denominator distinct from zero percent and permits an explicit evidence gap', async () => {
    const body = sampleAnalytics(); body.baseline = samplePeriod('2026-09-01', 0, 0); body.change_percentage_points = null; body.comparison_status = 'no_data'; body.guidance = { status: 'evidence_gap', suggestions: [], evidence: [], message: 'No permitted supporting source was found.' }
    mockFetch.mockResolvedValue(Response.json(body)); expect((await read()).baseline.delay_rate).toBeNull()
    expect(ratePercent(null)).toBe('Unknown — no eligible orders'); expect(ratePercent('0.000000')).toBe('0.0000%'); expect(ratePercent('0.333333')).toBe('33.3333%'); expect(ratePercent('1.000000')).toBe('100.0000%')
  })
  it('accepts negative differences without converting them into a relative percent', async () => {
    const body = sampleAnalytics(); body.baseline = samplePeriod('2026-09-01', 28, 14); body.current = samplePeriod('2026-09-08', 28, 7); body.change_percentage_points = '-25.000000'
    mockFetch.mockResolvedValue(Response.json(body)); expect((await read()).change_percentage_points).toBe('-25.000000')
  })
  it.each<[string, (body: AnalyticsResponse) => void]>([
    ['unexpected raw order data', (body) => Object.assign(body, { orders: [{ order_id: 'private-order' }] })],
    ['wrong schema', (body) => Object.assign(body, { schema_version: 'v2' })],
    ['wrong metric', (body) => Object.assign(body, { metric: 'revenue' })],
    ['wrong group', (body) => Object.assign(body, { group_by: 'customer' })],
    ['wrong cutoff', (body) => Object.assign(body, { cutoff: '2026-10-02T00:00:00Z' })],
    ['wrong region', (body) => { body.region = 'MY' }],
    ['wrong currency', (body) => { body.currency = 'MYR' }],
    ['model-generated numbers', (body) => Object.assign(body, { model_status: 'used' })],
    ['wrong data version', (body) => Object.assign(body.data, { dataset_version: 'new' })],
    ['invalid digest', (body) => { body.data.snapshot_sha256 = 'bad' }],
    ['unverified import basis', (body) => Object.assign(body.data, { basis: 'unchanged_import' })],
    ['different period', (body) => { body.baseline.start = '2026-09-02' }],
    ['missing day', (body) => { body.current.daily.pop() }],
    ['duplicate day', (body) => { body.current.daily[1]!.day = body.current.daily[0]!.day }],
    ['unordered day', (body) => { body.current.daily.reverse() }],
    ['negative count', (body) => { body.baseline.eligible_orders = -1 }],
    ['fractional count', (body) => { body.baseline.eligible_orders = 28.5 }],
    ['count exceeds the bounded cohort', (body) => { body.baseline = samplePeriod('2026-09-01', 10001, 10001) }],
    ['combined periods exceed the bounded cohort', (body) => { body.baseline = samplePeriod('2026-09-01', 6000, 1500); body.current = samplePeriod('2026-09-08', 6000, 3000) }],
    ['unsafe integer', (body) => { body.baseline.eligible_orders = Number.MAX_SAFE_INTEGER + 1 }],
    ['numerator exceeds denominator', (body) => { body.baseline.delayed_orders = 29 }],
    ['daily total mismatch', (body) => { body.baseline.daily[0]!.eligible_orders = 32; body.baseline.daily[0]!.delay_rate = '0.218750' }],
    ['incorrect daily rate', (body) => { body.baseline.daily[0]!.delay_rate = '0.260000' }],
    ['non-null empty daily rate', (body) => { body.baseline.daily[1]!.delay_rate = '0.000000' }],
    ['incorrect period rate', (body) => { body.baseline.delay_rate = '0.260000' }],
    ['number rate', (body) => Object.assign(body.baseline, { delay_rate: 0.25 })],
    ['unrounded rate', (body) => { body.baseline.delay_rate = '0.25' }],
    ['false no-data', (body) => { body.baseline.delay_rate = null }],
    ['false small cohort', (body) => { body.baseline.status = 'small_cohort' }],
    ['false comparison status', (body) => { body.comparison_status = 'no_data' }],
    ['wrong percentage points', (body) => { body.change_percentage_points = '100.000000' }],
    ['missing limits', (body) => { body.limitations = [] }],
    ['unbounded limits', (body) => { body.limitations = Array(9).fill('limit') }],
    ['oversized guidance', (body) => { body.guidance.message = 'x'.repeat(501) }],
    ['duplicate evidence', (body) => { body.guidance.evidence.push({ ...body.guidance.evidence[0]! }) }],
    ['unbound suggestion', (body) => { body.guidance.suggestions[0]!.citation_ids = ['policy:unknown:1:P01'] }],
    ['duplicate citation', (body) => { body.guidance.suggestions[0]!.citation_ids.push(body.guidance.suggestions[0]!.citation_ids[0]!) }],
    ['uncited suggestion', (body) => { body.guidance.suggestions[0]!.citation_ids = [] }],
    ['unversioned citation', (body) => { body.guidance.evidence[0]!.version = 2 }],
    ['invalid source span', (body) => { body.guidance.evidence[0]!.source_end_line = 1 }],
    ['missing source checksum', (body) => { body.guidance.evidence[0]!.source_sha256 = '' }],
    ['oversized source', (body) => { body.guidance.evidence[0]!.content = 'x'.repeat(2001) }],
    ['fake gap with evidence', (body) => { body.guidance.status = 'evidence_gap' }],
    ['guidance without evidence', (body) => { body.guidance.evidence = []; body.guidance.suggestions = [] }],
  ])('rejects %s without displaying a partial result', async (_label, change) => {
    const body = sampleAnalytics(); change(body); mockFetch.mockResolvedValue(Response.json(body)); await expect(read()).rejects.toMatchObject({ kind: 'malformed' })
  })
  it.each(['user_id', 'org_id', 'role', 'scope'])('rejects a response with changed %s', async (key) => {
    const body = sampleAnalytics(); if (key === 'scope') body.scope = 'organization_aggregate'; else Object.assign(body.identity, { [key]: 'other' })
    mockFetch.mockResolvedValue(Response.json(body)); await expect(read()).rejects.toMatchObject({ kind: 'identity' })
  })
  it.each([[401, 'signedout'], [403, 'forbidden'], [422, 'invalid'], [503, 'unavailable'], [500, 'unavailable']])('classifies HTTP %i without parsing private error details', async (status, kind) => {
    mockFetch.mockResolvedValue(new Response('private trace', { status: Number(status) })); await expect(read()).rejects.toMatchObject({ kind, message: 'The analytical response could not be verified.' })
  })
  it.each([['invalid JSON', '<html>error</html>'], ['oversize body', 'x'.repeat(131073)]])('rejects %s', async (_label, raw) => { mockFetch.mockResolvedValue(new Response(raw)); await expect(read()).rejects.toBeInstanceOf(AnalyticsError) })
  it('discards a valid payload received after cancellation', async () => {
    const controller = new AbortController(); mockFetch.mockImplementation(async () => { controller.abort(); return Response.json(sampleAnalytics()) })
    await expect(fetchAnalytics(DEFAULT_REQUEST, analyticsIdentity, controller.signal)).rejects.toMatchObject({ kind: 'network' })
  })
})

describe('comparable query boundaries', () => {
  it('allows equal contiguous periods and their reverse ordering', () => {
    expect(validAnalyticsRequest(DEFAULT_REQUEST)).toBe(true)
    expect(validAnalyticsRequest({ region: 'MY', baseline_start: '2026-09-16', baseline_end: '2026-10-01', current_start: '2026-09-01', current_end: '2026-09-16' })).toBe(true)
  })
  it.each<Partial<AnalyticsRequest>>([
    { baseline_start: '2026-08-31' }, { current_end: '2026-10-02' }, { baseline_start: '2026-09-31' }, { baseline_start: '' }, { baseline_start: '2026-09-01T00:00:00Z' }, { baseline_start: "2026-09-01' OR 1=1" }, { baseline_end: '2026-09-01' }, { baseline_end: '2026-09-09' }, { current_start: '2026-09-07', current_end: '2026-09-14' }, { current_start: '2026-09-09', current_end: '2026-09-08' },
  ])('rejects invalid periods %# before any network request', async (partial) => {
    const mock = vi.fn(); vi.stubGlobal('fetch', mock)
    await expect(fetchAnalytics({ ...DEFAULT_REQUEST, ...partial }, analyticsIdentity, new AbortController().signal)).rejects.toMatchObject({ kind: 'invalid' }); expect(mock).not.toHaveBeenCalled()
  })
})
