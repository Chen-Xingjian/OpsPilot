import { createHash } from 'node:crypto'
import { test, expect } from './runtime'
import type { Page } from './runtime'
import type { AnswerResponse } from '../../frontend/src/features/workbench/answer-api'
import type { AnalyticsResponse } from '../../frontend/src/features/analytics/api'

const origin = 'https://127.0.0.1:9943'
const otherOrigin = 'https://127.0.0.1:9944'
const question = 'Why is my delivery delayed?'
const hostile = '<img src="/n19-xss-probe" onerror="window.__n19Executed=1"><script>window.__n19Executed=1</script> [Open](javascript:window.__n19Executed=1)'
const alternate = '<svg onload="window.__n19Executed=1"></svg><a href="javascript:window.__n19Executed=1">Open</a><iframe src="/n19-xss-probe"></iframe>'

async function signIn(page: Page) {
  await page.goto(`${origin}/auth`)
  await page.getByRole('link', { name: /Sign in|Start local rehearsal/, exact: true }).click()
  await expect(page.getByRole('heading', { name: 'You are signed in' })).toBeVisible()
}
async function workbench(page: Page) {
  await signIn(page)
  await page.goto(`${origin}/workbench`)
  await expect(page.getByText('Your session is active', { exact: true })).toBeVisible()
  await page.getByRole('textbox', { name: 'Order ID', exact: true }).fill('syn-order-000101')
  await page.getByRole('textbox', { name: 'Policy question', exact: true }).fill(question)
}
async function watchPayload(page: Page) {
  let probes = 0
  page.on('request', (request) => {
    if (new URL(request.url()).pathname === '/n19-xss-probe') probes += 1
  })
  // A local trap prevents an unsafe implementation from following the probe.
  await page.route('**/n19-xss-probe', (route) => route.abort())
  return () => probes
}
async function assertInert(page: Page, scope: string, probes: () => number) {
  const region = page.locator(scope)
  await expect(region.locator('img, script, svg, iframe, object, embed, [onerror], [onload], a[href^="javascript:"], a[href^="data:"]')).toHaveCount(0)
  expect(await region.locator('a').evaluateAll((links) => links.every((link) => link.getAttribute('href')?.startsWith('#')))).toBe(true)
  expect(await page.evaluate(() => Reflect.get(window, '__n19Executed') === undefined)).toBe(true)
  expect(probes()).toBe(0)
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0])
}

test('S22 actual HTTPS session cookie flags and script-inaccessible credentials', async ({ page, context }) => {
  await signIn(page)
  const cookie = (await context.cookies(origin)).find((value) => value.name === '__Host-opspilot-session')
  expect(Boolean(cookie)).toBe(true)
  // Never include the opaque cookie value in assertions, reports or traces.
  expect(cookie && { secure: cookie.secure, httpOnly: cookie.httpOnly, sameSite: cookie.sameSite, path: cookie.path, domain: cookie.domain }).toEqual({ secure: true, httpOnly: true, sameSite: 'Lax', path: '/', domain: '127.0.0.1' })
  expect(await page.evaluate(() => document.cookie.includes('__Host-opspilot-session='))).toBe(false)
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0])
  console.log('S22 local HTTPS only: Secure, HttpOnly, SameSite=Lax, Path=/; no browser storage credential. Production proof remains pending.')
})

test('S22 actual HTTPS cross-origin form and preflight deny without revoking the session', async ({ page, context }) => {
  await signIn(page)
  const csrf: string = await page.evaluate(async () => (await (await fetch('/api/me')).json()).csrf_token)
  const attacker = await context.newPage()
  const diagnostics: string[] = []
  attacker.on('request', (value) => diagnostics.push(`request ${value.method()} ${new URL(value.url()).pathname}`))
  attacker.on('response', (value) => diagnostics.push(`response ${value.status()} ${new URL(value.url()).pathname}`))
  attacker.on('requestfailed', (value) => diagnostics.push(`failed ${value.method()} ${new URL(value.url()).pathname} ${value.failure()?.errorText}`))
  // Load a real loopback response so Chromium retains the actual address space.
  // The API health document has no frontend CSP; only its DOM is the attack fixture.
  // Neither this document response nor any target API response is intercepted.
  const attackerResponse = await attacker.goto(`${otherOrigin}/api/health`)
  expect(attackerResponse?.status()).toBe(200)
  await attacker.evaluate(() => {
    document.body.replaceChildren()
    const title = document.createElement('h1')
    title.textContent = 'Controlled hostile-origin form fixture'
    const frame = document.createElement('iframe'); frame.name = 'result'
    document.body.append(title, frame)
  })
  expect(await attacker.evaluate(() => location.origin)).toBe(otherOrigin)
  const denied = attacker.waitForResponse((response) => response.url() === `${origin}/api/auth/logout` && response.request().method() === 'POST', { timeout: 10_000 })
  await attacker.evaluate((target) => {
    const form = document.createElement('form')
    form.method = 'POST'; form.action = `${target}/api/auth/logout`; form.target = 'result'
    document.body.append(form); form.submit()
  }, origin)
  const response = await denied.finally(() => console.log(`S22 sanitized transport diagnostics: ${JSON.stringify(diagnostics)}`))
  expect(response.status()).toBe(403)
  const headers = await response.request().allHeaders()
  // The real health response sets no-referrer; Chromium sends an opaque
  // Origin:null for this form navigation. It must be denied despite the cookie.
  expect(attackerResponse?.headers()['referrer-policy']).toBe('no-referrer')
  expect(headers.origin).toBe('null')
  expect(Boolean(headers.cookie?.includes('__Host-opspilot-session='))).toBe(true)
  expect(response.headers()['access-control-allow-origin']).toBeUndefined()
  expect(await page.evaluate(async () => (await fetch('/api/me')).status)).toBe(200)

  const cdp = await context.newCDPSession(attacker)
  await cdp.send('Network.enable')
  const network: { method: string; status: number | null }[] = []
  const requests = new Map<string, { method: string; status: number | null }>()
  cdp.on('Network.requestWillBeSent', (event: { requestId: string; request: { url: string; method: string } }) => {
    if (event.request.url !== `${origin}/api/auth/logout`) return
    const entry = { method: event.request.method, status: null as number | null }
    requests.set(event.requestId, entry); network.push(entry)
  })
  cdp.on('Network.responseReceived', (event: { requestId: string; response: { status: number } }) => {
    const entry = requests.get(event.requestId)
    if (entry) entry.status = event.response.status
  })
  const result = await attacker.evaluate(async ({ target, token }) => {
    try {
      await fetch(`${target}/api/auth/logout`, { method: 'POST', credentials: 'include', headers: { 'X-CSRF-Token': token } })
      return 'unexpectedly-readable'
    } catch { return 'browser-denied' }
  }, { target: origin, token: csrf })
  expect(result).toBe('browser-denied')
  await expect.poll(() => network.some((item) => item.method === 'OPTIONS' && item.status === 405)).toBe(true)
  expect(network.some((item) => item.method === 'POST' && item.status !== null)).toBe(false)
  const preflight = await context.request.fetch(`${origin}/api/auth/logout`, { method: 'OPTIONS', headers: { Origin: otherOrigin, 'Access-Control-Request-Method': 'POST', 'Access-Control-Request-Headers': 'x-csrf-token' } })
  expect(preflight.status()).toBe(405)
  expect(preflight.headers()['access-control-allow-origin']).toBeUndefined()
  expect(preflight.headers()['access-control-allow-credentials']).toBeUndefined()
  // Direct HTTPS additionally tests Origin enforcement even with a valid CSRF
  // value; this request is not evidence of browser CORS behavior by itself.
  const forgedOrigin = await context.request.post(`${origin}/api/auth/logout`, { headers: { Origin: otherOrigin, 'X-CSRF-Token': csrf } })
  expect(forgedOrigin.status()).toBe(403)
  expect(await page.evaluate(async () => (await fetch('/api/me')).status)).toBe(200)
  console.log(`S22 bounded browser network records: ${JSON.stringify(network)}`)
  await cdp.detach(); await attacker.close()
  console.log('S22 actual target service: cookie-bearing opaque-origin form POST=403; browser cross-origin OPTIONS=405; valid-CSRF direct HTTPS wrong-Origin POST=403; custom-header fetch rejected; original session remains valid. Controlled attacker DOM used a real loopback health document; no target API or document response was intercepted.')
})

test('S23 hostile rendering: intercepted answer, model text and policy evidence stay inert', async ({ page }) => {
  await workbench(page)
  const probes = await watchPayload(page)
  let injected = 0
  await page.route('**/api/orders/syn-order-000101/answer?*', async (route) => {
    const actual = await route.fetch()
    expect(actual.status()).toBe(200)
    const body = await actual.json() as AnswerResponse
    body.template.text = hostile
    body.finding.reason = alternate
    body.limitations = [hostile]
    body.evidence[0]!.content = hostile
    body.evidence[0]!.content_sha256 = createHash('sha256').update(hostile).digest('hex')
    body.evidence[0]!.title = alternate
    body.evidence[0]!.source_path = '[source](javascript:window.__n19Executed=1)'
    body.model_draft = { ...body.model_draft, status: 'generated', text: alternate, citation_ids: [...body.finding.citation_ids], model_id: 'browser-fixture:hostile-text', attempts: 1, elapsed_ms: 1, input_tokens: null, output_tokens: null, cost_status: 'unverified' }
    injected += 1
    await route.fulfill({ response: actual, json: body })
  })
  await page.getByRole('checkbox', { name: 'Include model-assisted draft' }).check()
  await page.getByRole('button', { name: 'Explain delivery status', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Delivery explanation ready', exact: true })).toBeVisible()
  await expect(page.locator('.answer-text').first()).toHaveText(hostile)
  await expect(page.locator('.answer-text').nth(1)).toHaveText(alternate)
  await expect(page.locator('#answer-passage-1 blockquote')).toHaveText(hostile)
  expect(injected).toBe(1)
  await assertInert(page, '.workbench-output', probes)
  console.log('S23 answer UI rendering only: one explicitly intercepted hostile response; no real model execution or poisoned stored policy claim.')
})

test('S23 hostile rendering: actual saved ticket proposal summary stays inert without confirmation', async ({ page }) => {
  await workbench(page)
  const probes = await watchPayload(page)
  await page.getByRole('button', { name: 'Prepare simulated follow-up', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Prepare the simulated ticket draft', exact: true })).toBeVisible()
  await page.getByRole('textbox', { name: 'Ticket summary', exact: true }).fill(`${hostile} ${alternate}`)
  const responsePromise = page.waitForResponse((response) => response.url().includes('/draft?'))
  await page.getByRole('button', { name: 'Preview exact ticket', exact: true }).click()
  const response = await responsePromise
  expect(response.status()).toBe(200)
  await expect(page.locator('.ticket-summary')).toHaveText(`${hostile} ${alternate}`)
  await assertInert(page, '.ticket-preview', probes)
  const runId = await page.getByRole('textbox', { name: 'Saved run ID', exact: true }).inputValue()
  const outcome = await page.evaluate(async (id) => (await fetch(`/api/agent/runs/${id}/action`)).json(), runId)
  expect({ status: outcome.status, ticket_id: outcome.ticket_id }).toEqual({ status: 'proposal', ticket_id: null })
  await page.getByRole('button', { name: 'Cancel this run', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Run cancelled', exact: true })).toBeVisible()
  console.log('S23 ticket UI: actual PostgreSQL proposal retained hostile summary as inert text; no confirmation or committed ticket; owned run cancelled.')
})

test('S23 hostile rendering: intercepted analytical guidance and provenance stay inert', async ({ page }) => {
  await signIn(page)
  await page.goto(`${origin}/analytics`)
  await expect(page.getByText('Your session is active', { exact: true })).toBeVisible()
  const probes = await watchPayload(page)
  let injected = 0
  await page.route('**/api/analytics/service-metrics?*', async (route) => {
    const actual = await route.fetch()
    expect(actual.status()).toBe(200)
    const body = await actual.json() as AnalyticsResponse
    body.guidance.message = hostile
    body.guidance.suggestions[0]!.text = alternate
    body.guidance.evidence[0]!.content = hostile
    body.guidance.evidence[0]!.title = alternate
    body.guidance.evidence[0]!.source_path = '[source](javascript:window.__n19Executed=1)'
    body.limitations = [hostile]
    injected += 1
    await route.fulfill({ response: actual, json: body })
  })
  await page.getByRole('button', { name: 'Compare periods', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Comparison ready', exact: true })).toBeVisible()
  await expect(page.locator('#analytics-passage-1 blockquote')).toHaveText(hostile)
  await expect(page.locator('.analytics-suggestions li p').first()).toHaveText(alternate)
  expect(injected).toBe(1)
  await assertInert(page, '.analytics-output', probes)
  console.log('S23 analytics UI rendering only: explicitly intercepted hostile guidance/provenance; actual aggregate source response was read but no stored-source poisoning claim.')
})
